# -*- coding: utf-8 -*-
"""调用 Sage-S2.1-Flash 生成日报 / 周报 / 月报正文（OpenAI 协议、流式、不思考）。

模型地址、API Key、温度、系统提示词全部从 MySQL 的 agent_configs 读取（Key 为密文），
本文件不再保存任何密钥。
"""

import json
import re
import time

import requests

from resource import db

CHAT_PATH = "/chat/completions"
DEFAULT_BASE_URL = "https://discovery-api.intern-ai.org.cn/v1"
DEFAULT_MODEL = "Sage-S2.1-Flash"
CACHE_TTL = 60
_CONFIG_CACHE = {"at": 0.0, "value": None}

KIND_NAMES = {"daily": "日报", "weekly": "周报", "monthly": "月报"}

SYSTEM_PROMPT = (
    "你是一名在企业参加岗位实习的高职学生，正在按学校要求撰写实习日志。"
    "写作要求：使用第一人称，语言朴实自然，像学生本人书写，不要空话套话；"
    "写清具体做了什么、怎么做的、遇到什么问题、如何解决、有什么收获和下一步打算；"
    "只输出正文，不要标题、序号、小标题、Markdown 符号和表情符号；"
    "不要编造具体企业名称、人名以及涉密信息。"
)

KIND_GUIDE = {
    "daily": "这是当天的实习日报，聚焦一天内完成的具体任务与现场感受，不要写成跨多天的总结。",
    "weekly": "这是本周的实习周报，覆盖本周主要任务、推进情况、出现的问题与解决办法，体现一周的阶段性进展。",
    "monthly": "这是本月的实习月报，覆盖本月整体工作情况、能力提升、认识收获以及下月计划，层次更完整。",
}

_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]")
_MARKUP = re.compile(r"^\s*(?:#{1,6}\s*|[*\-]{1,2}\s+)", re.MULTILINE)


class AgentError(Exception):
    """模型接口异常或生成内容不达标。"""


def _config():
    """取当前生效的模型配置（60 秒内复用，避免每次生成都查库）。"""
    now = time.time()
    cached = _CONFIG_CACHE["value"]
    if cached and now - _CONFIG_CACHE["at"] < CACHE_TTL:
        return cached
    try:
        row = db.agent_config()
    except db.DBError as exc:
        raise AgentError("读取模型配置失败：%s" % exc)
    if not row or not row.get("api_key"):
        raise AgentError("数据库没有可用的模型配置（agent_configs 需至少一条启用记录）")
    cfg = {
        "base_url": (row.get("url") or DEFAULT_BASE_URL).rstrip("/"),
        "model": row.get("model_id") or DEFAULT_MODEL,
        "api_key": row["api_key"],
        "temperature": float(row.get("temperature") or 0.7),
        "max_tokens": int(row.get("max_tokens") or 1600),
        "timeout": int(row.get("timeout_secs") or 180),
        "system_prompt": (row.get("system_prompt") or "").strip() or SYSTEM_PROMPT,
    }
    _CONFIG_CACHE["at"] = now
    _CONFIG_CACHE["value"] = cfg
    return cfg


def build_messages(kind, profile, period, min_words, system_prompt=SYSTEM_PROMPT):
    target = max(int(min_words) + 200, 600)
    user_prompt = (
        "写作对象信息：\n"
        "- 姓名：{name}\n- 学院：{college}\n- 班级：{class_name}\n"
        "- 实习计划：{plan_name}\n- 日志类型：{kind_name}\n- 时间范围：{period}\n\n"
        "{guide}\n\n"
        "请输出 {target} 字左右的正文，分为 3 到 5 个自然段，段落之间空一行。"
    ).format(
        name=profile.get("name") or "该同学",
        college=profile.get("college") or "所在学院",
        class_name=profile.get("class_name") or "所在班级",
        plan_name=profile.get("plan_name") or "岗位实习",
        kind_name=KIND_NAMES.get(kind, "日志"),
        period=period,
        guide=KIND_GUIDE.get(kind, KIND_GUIDE["daily"]),
        target=target,
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def _stream(messages, cfg=None):
    """逐段产出模型返回的正文文本。"""
    cfg = cfg or _config()
    body = {
        "model": cfg["model"],
        "messages": messages,
        "stream": True,
        "temperature": cfg["temperature"],
        "max_tokens": cfg["max_tokens"],
        # 关闭思考模式，模型直接输出正文
        "chat_template_kwargs": {"enable_thinking": False},
    }
    headers = {
        "Authorization": "Bearer %s" % cfg["api_key"],
        "Content-Type": "application/json",
    }
    try:
        response = requests.post(
            cfg["base_url"] + CHAT_PATH,
            headers=headers,
            json=body,
            stream=True,
            timeout=cfg["timeout"],
        )
    except requests.RequestException as exc:
        raise AgentError("模型接口连接失败：%s" % exc)

    with response:
        if response.status_code != 200:
            raise AgentError("模型接口返回 HTTP %s：%s" % (response.status_code, response.text[:200]))
        for raw in response.iter_lines():
            if not raw:
                continue
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            chunk = line[5:].strip()
            if chunk == "[DONE]":
                break
            try:
                payload = json.loads(chunk)
            except json.JSONDecodeError:
                continue
            delta = (payload.get("choices") or [{}])[0].get("delta") or {}
            text = delta.get("content")
            if text:
                yield text


def clean_text(text):
    text = _EMOJI.sub("", text or "")
    text = text.replace("**", "").replace("`", "")
    text = _MARKUP.sub("", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extend(messages, written, min_words, cfg=None):
    follow = list(messages) + [
        {"role": "assistant", "content": written},
        {
            "role": "user",
            "content": (
                "请从上面正文的结尾继续往下写，补足到全文不少于 %d 字，"
                "只输出续写部分，不要重复已写内容，不要另起标题。"
                % max(int(min_words) + 100, 500)
            ),
        },
    ]
    return "".join(_stream(follow, cfg))


def generate(kind, profile, period, min_words=400, on_delta=None):
    """生成一篇日志正文；短于最少字数时自动续写一次。"""
    cfg = _config()
    messages = build_messages(kind, profile, period, min_words, cfg["system_prompt"])
    pieces = []
    for chunk in _stream(messages, cfg):
        pieces.append(chunk)
        if on_delta:
            on_delta(chunk)

    text = clean_text("".join(pieces))
    if len(text) < min_words:
        extra = clean_text(_extend(messages, text, min_words, cfg))
        if extra:
            text = (text + "\n\n" + extra).strip()
    if len(text) < min_words:
        raise AgentError("生成内容不足 %d 字（实际 %d 字），请重试" % (min_words, len(text)))
    return text
