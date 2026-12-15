# -*- coding: utf-8 -*-
"""日报 / 周报 / 月报：类型编号、日期范围、标题与提交。"""

import datetime

from .client import ADD_REPORT_PATH

# 平台类型编号（0 日报、1 周报、2 月报），已与平台前端源码核对
REPORT_TYPES = {"daily": 0, "weekly": 1, "monthly": 2}
REPORT_NAMES = {"daily": "日报", "weekly": "周报", "monthly": "月报"}
MIN_WORDS = 400


def date_range(kind, today=None):
    """返回该类型日志应覆盖的起止日期。"""
    today = today or datetime.date.today()
    if kind == "daily":
        return today, today
    if kind == "weekly":
        start = today - datetime.timedelta(days=today.weekday())
        return start, start + datetime.timedelta(days=6)
    start = today.replace(day=1)
    nxt = (start + datetime.timedelta(days=32)).replace(day=1)
    return start, nxt - datetime.timedelta(days=1)


def _timestamp(day):
    """平台按 UTC 零点存储日期，这里是当天零点的秒级时间戳。"""
    moment = datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc)
    return int(moment.timestamp())


def period_label(kind, today=None):
    """给写作用的自然语言时间范围。"""
    start, end = date_range(kind, today)
    if kind == "monthly":
        return "%d年%d月" % (start.year, start.month)
    if kind == "weekly":
        return "%d月%d日至%d月%d日" % (start.month, start.day, end.month, end.day)
    weekday = "一二三四五六日"[start.weekday()]
    return "%d年%d月%d日（星期%s）" % (start.year, start.month, start.day, weekday)


def title_for(kind, start):
    if kind == "monthly":
        return "%d月实习月报" % start.month
    return "%d月%d日实习%s" % (start.month, start.day, REPORT_NAMES[kind])


def submit(client, plan_id, kind, content, today=None):
    """提交一条日志，成功返回标题；失败抛 SiteError。"""
    if kind not in REPORT_TYPES:
        raise ValueError("未知的日志类型：%s" % kind)
    if not str(plan_id or "").strip():
        raise ValueError("缺少实习计划 ID，请重新添加该学生")

    start, end = date_range(kind, today)
    payload = {
        "title": title_for(kind, start),
        "start_date": _timestamp(start),
        "end_date": _timestamp(end),
        "content": content,
        "practice_plan_id": int(plan_id),
        "type": REPORT_TYPES[kind],
        "file": None,
    }
    client.post_json(ADD_REPORT_PATH, payload)
    return payload["title"]
