# -*- coding: utf-8 -*-
"""资源层：学生平台档案存 MySQL（密码密文）+ 按学号分目录的填写日志。"""

import datetime
import json
import os
import re
import shutil
import sys
import threading

from . import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    # PyInstaller 打包后 __file__ 位于临时解包目录，数据必须放到 exe 同级目录，否则退出即丢
    BASE_DIR = os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "resource")
DATA_DIR = os.path.join(BASE_DIR, "data")
STUDENTS_DIR = os.path.join(DATA_DIR, "students")

# 对外返回的学生字段（与旧 users.csv 保持一致，前端不用改）
FIELDS = [
    "account",
    "password",
    "student_id",
    "name",
    "college",
    "class_name",
    "practice_plan_student_id",
    "plan_name",
    "plan_id",
    "status",
]
USER_FIELDS = [key for key in FIELDS if key != "password"]

_SELECT_USER_COLS = (
    "account, student_id, name, college, class_name, "
    "practice_plan_student_id, plan_name, plan_id"
)
_SELECT_USER = "SELECT " + _SELECT_USER_COLS + " FROM accounts"
KINDS = ("monthly", "weekly", "daily")
KIND_NAMES = {"monthly": "月报", "weekly": "周报", "daily": "日报"}
_LOCK = threading.RLock()


def ensure_storage():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(STUDENTS_DIR, exist_ok=True)


def _row_to_user(row):
    user = {key: (row.get(key) or "") for key in USER_FIELDS}
    user["status"] = ""
    return user


def list_users():
    return [_row_to_user(row) for row in db._query(_SELECT_USER + " ORDER BY id")]


def get_user(account):
    """含解密后的平台密码，供登录实习平台使用。"""
    account = str(account or "").strip()
    if not account:
        return None
    rows = db._query(
        "SELECT " + _SELECT_USER_COLS + ", password_enc FROM accounts WHERE account = %s",
        (account,),
    )
    if not rows:
        return None
    user = _row_to_user(rows[0])
    user["password"] = db.decrypt(rows[0].get("password_enc"))
    return user


def _student_dir(student_id):
    safe = re.sub(r"[^0-9A-Za-z_-]", "_", str(student_id or "unknown")) or "unknown"
    return os.path.join(STUDENTS_DIR, safe)


def _log_file(student_id):
    return os.path.join(_student_dir(student_id), "activity.jsonl")


def _write_profile(row):
    folder = _student_dir(row.get("student_id") or row.get("account"))
    os.makedirs(folder, exist_ok=True)
    snapshot = {key: value for key, value in row.items() if key != "password"}
    snapshot["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(os.path.join(folder, "profile.json"), "w", encoding="utf-8") as handle:
        json.dump(snapshot, handle, ensure_ascii=False, indent=2)


def upsert_user(profile):
    """按账号新增或覆盖一条学生档案（密码加密入库），返回写入后的行。"""
    row = {key: "" if profile.get(key) is None else str(profile.get(key)) for key in FIELDS}
    row["account"] = row["account"].strip()
    if not row["account"]:
        raise ValueError("账号不能为空")
    if not row["student_id"]:
        row["student_id"] = row["account"]

    password = str(profile.get("password") or "")
    existing = db._query(
        "SELECT password_enc FROM accounts WHERE account = %s", (row["account"],)
    )
    if password:
        password_enc = db.encrypt(password)
    elif existing:
        password_enc = existing[0].get("password_enc") or ""
    else:
        raise ValueError("请填写平台登录密码")

    now = datetime.datetime.now()
    db._execute(
        "INSERT INTO accounts (account, password_enc, student_id, name, college, class_name, "
        "practice_plan_student_id, plan_name, plan_id, min_words, start_time, end_time, enabled) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 400, %s, %s, 1) "
        "ON DUPLICATE KEY UPDATE password_enc = VALUES(password_enc), "
        "student_id = VALUES(student_id), name = VALUES(name), college = VALUES(college), "
        "class_name = VALUES(class_name), "
        "practice_plan_student_id = VALUES(practice_plan_student_id), "
        "plan_name = VALUES(plan_name), plan_id = VALUES(plan_id)",
        (
            row["account"],
            password_enc,
            row["student_id"],
            row["name"],
            row["college"],
            row["class_name"],
            row["practice_plan_student_id"],
            row["plan_name"],
            row["plan_id"],
            now,
            now + datetime.timedelta(days=30),
        ),
    )
    _write_profile(row)
    return get_user(row["account"]) or row


def delete_user(account):
    """按账号删除学生档案及其日志目录，返回被删除的行。"""
    account = str(account or "").strip()
    if not account:
        raise ValueError("账号不能为空")
    with _LOCK:
        target = get_user(account)
        if target is None:
            return None
        db._execute("DELETE FROM accounts WHERE account = %s", (account,))
    folder = _student_dir(target.get("student_id") or account)
    if os.path.isdir(folder):
        shutil.rmtree(folder, ignore_errors=True)
    return target


def append_log(student_id, level, action, kind, result, title="", words=0, message=""):
    """写入一条日志，一行一条 JSON，便于后续解析与统计。"""
    entry = {
        "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "level": str(level or "INFO"),
        "action": str(action or "-"),
        "kind": str(kind or "-"),
        "result": str(result or "-"),
        "title": str(title or ""),
        "words": int(words or 0),
        "message": str(message or ""),
    }
    folder = _student_dir(student_id)
    with _LOCK:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "activity.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_logs(student_id):
    path = _log_file(student_id)
    if not os.path.exists(path):
        return []
    entries = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return entries


def counts(student_id):
    result = {kind: 0 for kind in KINDS}
    for entry in read_logs(student_id):
        kind = entry.get("kind")
        if kind in result and entry.get("result") == "成功":
            result[kind] += 1
    return result


def log_text(student_id):
    """给管理员复制的纯文本日志。"""
    user = get_user(student_id) or {}
    lines = [
        "姓名：%s  学号：%s  班级：%s" % (
            user.get("name") or "-",
            user.get("student_id") or student_id,
            user.get("class_name") or "-",
        ),
        "",
    ]
    entries = read_logs(student_id)
    for entry in entries:
        lines.append(
            "%s %-5s %s type=%s result=%s words=%d title=%s msg=%s" % (
                entry.get("time", "-"),
                entry.get("level", "INFO"),
                entry.get("action") or "-",
                KIND_NAMES.get(entry.get("kind"), entry.get("kind", "-")),
                entry.get("result", "-"),
                int(entry.get("words") or 0),
                entry.get("title") or "-",
                entry.get("message") or "-",
            )
        )
    if not entries:
        lines.append("暂无填写记录")
    return "\n".join(lines)
