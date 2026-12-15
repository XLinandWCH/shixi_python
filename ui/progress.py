# -*- coding: utf-8 -*-
"""填写进度：进程内的实时状态，供表格与日志页轮询。"""

import datetime

_PROGRESS = {}


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def start(account, kind):
    _PROGRESS[account] = {
        "active": True,
        "kind": kind,
        "stage": "正在生成内容",
        "text": "",
        "updated": _now(),
    }


def chunk(account, text):
    item = _PROGRESS.setdefault(account, {"active": True, "kind": "", "stage": "", "text": ""})
    item["active"] = True
    item["text"] = (item.get("text") or "") + text
    if len(item["text"]) > 3000:
        item["text"] = item["text"][-3000:]
    item["updated"] = _now()


def stage(account, text):
    item = _PROGRESS.setdefault(account, {"active": True, "kind": "", "stage": "", "text": ""})
    item["active"] = True
    item["stage"] = text
    item["updated"] = _now()


def finish(account, text="已完成"):
    item = _PROGRESS.get(account) or {"active": False, "kind": "", "stage": "", "text": ""}
    item["active"] = False
    item["stage"] = text
    item["updated"] = _now()
    _PROGRESS[account] = item


def get(account):
    item = _PROGRESS.get(account)
    if not item:
        return {"active": False, "kind": "", "stage": "", "text": "", "updated": ""}
    return dict(item)


def active_kinds(account):
    item = _PROGRESS.get(account) or {}
    if item.get("active") and item.get("kind"):
        return [item["kind"]]
    return []


def forget(account):
    _PROGRESS.pop(account, None)
