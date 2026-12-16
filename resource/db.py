# -*- coding: utf-8 -*-
"""数据库层：管理员账号、模型配置、学生平台账号。

明文资产（管理员密码、模型 API Key、学生平台密码）全部收拢到 MySQL，
本模块负责连接、读写，以及和 Rust 后端一致的 AES-256-GCM 加解密。

连接信息优先级：环境变量 > 程序目录的 .env > 本文末尾的内置默认值。
    DATABASE_URL=mysql://用户:密码@127.0.0.1:3306/shixi
    APP_SECRET=与后端 shixi_rust 相同的密钥

打包后 .env 放在 exe 同级目录即可，不再需要每个用户去设系统环境变量。
"""

import base64
import hashlib
import os
import sys
import threading
import urllib.parse
from contextlib import contextmanager

import pymysql
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENC_PREFIX = "enc:v1:"
NONCE_LEN = 12
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ---------------------------------------------------------------- 内置配置
# 分发用的默认连接串：用户拿到 exe 后无需再配环境变量。
# 优先级：环境变量 > 程序目录 .env > 下面的默认值。
# 先试本机 3306（SSH 隧道 / 本机 MySQL），不通再退回公网地址。
DEFAULT_DATABASE_URL = "mysql://shixi:openxlin@127.0.0.1:3306/shixi"
FALLBACK_DATABASE_URL = "mysql://shixi:openxlin@193.112.23.199:54/shixi"

# 必须与云服务器 shixi_rust/.env 里的 APP_SECRET 完全一致。
# 不一致会导致「解密失败」；留空则加解密直接报错。
# 该值即 /home/ubuntu/shixi/server_03/.../.env 中 APP_SECRET（AES-256 密钥）。
DEFAULT_APP_SECRET = "2fa8b59d2d9ee113fad7e575e4abefe5ad94202905f34f25916f5516f8926e6a"

_ENV_LOCK = threading.Lock()
_ENV_LOADED = False


class DBError(Exception):
    """连接或配置异常。"""


def _app_dir():
    """程序目录：打包后是 exe 所在目录，源码运行时是 shixi_python 目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return PROJECT_DIR


# ---------------------------------------------------------------- 配置
def _load_dotenv():
    """加载项目根目录的 .env，已存在的环境变量优先。"""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    with _ENV_LOCK:
        if _ENV_LOADED:
            return
        # 打包后 .env 在 exe 旁边（PyInstaller 的 __file__ 指向临时解包目录，不能拿来找）；
        # 源码运行时在 shixi_python 目录。两处都尝试，先出现的生效。
        seen = set()
        for folder in (_app_dir(), PROJECT_DIR):
            path = os.path.join(folder, ".env")
            if path in seen or not os.path.isfile(path):
                continue
            seen.add(path)
            with open(path, "r", encoding="utf-8-sig") as handle:
                for line in handle:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, _, value = line.partition("=")
                    key = key.strip()
                    value = value.strip().strip('"').strip("'")
                    if key and key not in os.environ:
                        os.environ[key] = value
        _ENV_LOADED = True


def _parse_url(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("mysql", "mysql+pymysql"):
        raise DBError("DATABASE_URL 必须是 mysql:// 开头")
    return {
        "host": parsed.hostname or "127.0.0.1",
        "port": parsed.port or 3306,
        "user": urllib.parse.unquote(parsed.username or ""),
        "password": urllib.parse.unquote(parsed.password or ""),
        "database": (parsed.path or "/").lstrip("/") or "shixi",
    }


# 记住上一次连通的配置，避免每次都先等本地超时
_CONN_CACHE = {"cfg": None}


def _mysql_configs():
    """按优先级返回可尝试的连接配置列表。"""
    _load_dotenv()
    url = os.environ.get("DATABASE_URL") or os.environ.get("MYSQL_URL")
    if url:
        return [_parse_url(url)]
    if os.environ.get("MYSQL_HOST") and os.environ.get("MYSQL_USER"):
        return [{
            "host": os.environ["MYSQL_HOST"],
            "port": int(os.environ.get("MYSQL_PORT") or 3306),
            "user": os.environ["MYSQL_USER"],
            "password": os.environ.get("MYSQL_PASSWORD") or "",
            "database": os.environ.get("MYSQL_DATABASE") or "shixi",
        }]
    configs = []
    for default in (DEFAULT_DATABASE_URL, FALLBACK_DATABASE_URL):
        if not default:
            continue
        cfg = _parse_url(default)
        if cfg not in configs:
            configs.append(cfg)
    return configs


def _mysql_config():
    """返回首选配置（不真正连库，供 configured() 判断）。"""
    configs = _mysql_configs()
    if not configs:
        raise DBError("未配置数据库：请设置 DATABASE_URL=mysql://用户:密码@主机:3306/shixi")
    return _CONN_CACHE["cfg"] or configs[0]


def configured():
    """数据库是否已配置（未配置时前端应给出明确提示而不是静默失败）。"""
    try:
        _mysql_config()
        return True
    except DBError:
        return False


@contextmanager
def connect():
    configs = _mysql_configs()
    if not configs:
        raise DBError("未配置数据库：请设置 DATABASE_URL=mysql://用户:密码@主机:3306/shixi")
    cached = _CONN_CACHE["cfg"]
    ordered = ([cached] if cached in configs else []) + [
        cfg for cfg in configs if cfg != cached
    ]
    conn = None
    last_exc = None
    for cfg in ordered:
        try:
            conn = pymysql.connect(
                charset="utf8mb4",
                cursorclass=pymysql.cursors.DictCursor,
                autocommit=True,
                connect_timeout=3,
                **cfg
            )
        except pymysql.MySQLError as exc:
            last_exc = exc
            continue
        _CONN_CACHE["cfg"] = cfg
        break
    if conn is None:
        tried = ", ".join("%s:%s" % (cfg["host"], cfg["port"]) for cfg in ordered)
        raise DBError("连接 MySQL 失败：%s（已尝试：%s）" % (last_exc, tried))
    try:
        yield conn
    finally:
        conn.close()


def _query(sql, args=None):
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return cur.fetchall()


def _execute(sql, args=None):
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, args or ())
            return cur.rowcount


# ---------------------------------------------------------------- 加解密
def _cipher():
    _load_dotenv()
    secret = os.environ.get("APP_SECRET") or DEFAULT_APP_SECRET
    if not secret:
        raise DBError(
            "缺少 APP_SECRET：请把云服务器 shixi_rust/.env 里的 APP_SECRET "
            "填到本文件 DEFAULT_APP_SECRET（或设置同名环境变量）"
        )
    key = hashlib.sha256(secret.encode("utf-8")).digest()
    return AESGCM(key)


def encrypt(plaintext):
    """与 shixi_rust 的 Cipher::encrypt 一致：enc:v1:base64(nonce||密文)。"""
    if plaintext is None:
        return ""
    nonce = os.urandom(NONCE_LEN)
    sealed = _cipher().encrypt(nonce, str(plaintext).encode("utf-8"), None)
    return ENC_PREFIX + base64.b64encode(nonce + sealed).decode("ascii")


def decrypt(stored):
    """兼容历史明文：没有 enc:v1: 前缀的值原样返回。"""
    if not stored:
        return ""
    if not stored.startswith(ENC_PREFIX):
        return stored
    try:
        payload = base64.b64decode(stored[len(ENC_PREFIX):])
    except ValueError as exc:
        raise DBError("密文格式错误：%s" % exc)
    if len(payload) <= NONCE_LEN:
        raise DBError("密文长度不足")
    nonce, ciphertext = payload[:NONCE_LEN], payload[NONCE_LEN:]
    try:
        return _cipher().decrypt(nonce, ciphertext, None).decode("utf-8")
    except Exception as exc:
        raise DBError("解密失败，请确认 APP_SECRET 与后端一致：%s" % exc)


# ---------------------------------------------------------------- 管理员
def verify_admin(account, password):
    """账号密码正确且未停用才返回 True。"""
    account = str(account or "").strip()
    password = str(password or "")
    if not account or not password:
        return False
    rows = _query(
        "SELECT password FROM admins WHERE account = %s AND disabled_at IS NULL",
        (account,),
    )
    if not rows:
        return False
    stored = rows[0].get("password") or ""
    return stored == password


def list_admins():
    return _query(
        "SELECT id, name, account, created_at, disabled_at "
        "FROM admins ORDER BY id"
    )


# ---------------------------------------------------------------- 模型配置
def agent_config():
    """取启用的模型配置，api_key 已解密；没有可用配置返回 None。"""
    rows = _query(
        "SELECT model_id, url, api_key, temperature, system_prompt, "
        "max_tokens, timeout_secs FROM agent_configs WHERE enabled = 1 "
        "ORDER BY id DESC LIMIT 1"
    )
    if not rows:
        return None
    row = dict(rows[0])
    row["api_key"] = decrypt(row.get("api_key"))
    return row


def upsert_agent_config(model_id, url, api_key, temperature=0.7, system_prompt="",
                        max_tokens=1600, timeout_secs=180):
    """没有记录就新增，有就把第一行更新（迁移脚本用）。"""
    rows = _query("SELECT id FROM agent_configs ORDER BY id LIMIT 1")
    if rows:
        _execute(
            "UPDATE agent_configs SET model_id=%s, url=%s, api_key=%s, temperature=%s, "
            "system_prompt=%s, max_tokens=%s, timeout_secs=%s, enabled=1 WHERE id=%s",
            (
                model_id,
                url,
                encrypt(api_key),
                temperature,
                system_prompt,
                max_tokens,
                timeout_secs,
                rows[0]["id"],
            ),
        )
        return rows[0]["id"]
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO agent_configs (model_id, url, api_key, temperature, "
                "system_prompt, max_tokens, timeout_secs, enabled) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 1)",
                (
                    model_id,
                    url,
                    encrypt(api_key),
                    temperature,
                    system_prompt,
                    max_tokens,
                    timeout_secs,
                ),
            )
            return cur.lastrowid
