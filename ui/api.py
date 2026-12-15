# -*- coding: utf-8 -*-
"""浏览器端接口：登录、学生档案、日志文本与填写任务（SSE 流式）。"""

from agent import writer
from resource import store
from work import PlanError, report as report_mod
from work.client import SiteClient, SiteError
from work.plan import fetch_profile

from . import progress
from .auth import SESSION_COOKIE, verify

KINDS = ("monthly", "weekly", "daily")
KIND_NAMES = report_mod.REPORT_NAMES


def login(request):
    body = request.body or {}
    account = str(body.get("account") or "").strip()
    password = str(body.get("password") or "")
    if not verify(account, password):
        return request.reply_json({"ok": False, "error": "账号或密码错误"}, 401)
    sid = request.start_session(account)
    cookie = "%s=%s; Path=/; HttpOnly; SameSite=Lax" % (SESSION_COOKIE, sid)
    return request.reply_json({"ok": True, "redirect": "/"}, extra={"Set-Cookie": cookie})


def logout(request):
    request.drop_session()
    cookie = "%s=; Path=/; Max-Age=0" % SESSION_COOKIE
    return request.reply_json({"ok": True, "redirect": "/login"}, extra={"Set-Cookie": cookie})


def students_list(request):
    students = []
    for user in store.list_users():
        account = user.get("account")
        student_id = user.get("student_id") or account
        students.append(
            {
                "account": account,
                "name": user.get("name"),
                "student_id": student_id,
                "class_name": user.get("class_name"),
                "college": user.get("college"),
                "plan_id": user.get("plan_id"),
                "plan_name": user.get("plan_name"),
                "counts": store.counts(student_id),
                "active": bool(progress.get(account).get("active")),
                "active_kinds": progress.active_kinds(account),
            }
        )
    return request.reply_json({"ok": True, "students": students})


def students_add(request):
    body = request.body or {}
    account = str(body.get("account") or "").strip()
    password = str(body.get("password") or "")
    if not account:
        return request.reply_json({"ok": False, "error": "请填写账号（学号）"}, 400)
    if not password:
        return request.reply_json({"ok": False, "error": "请填写平台登录密码"}, 400)

    try:
        profile = fetch_profile(account, password)
    except (SiteError, PlanError) as exc:
        return request.reply_json({"ok": False, "error": str(exc)}, 400)
    except Exception as exc:
        return request.reply_json({"ok": False, "error": "获取学生信息失败：%s" % exc}, 400)

    saved = store.upsert_user(profile)
    store.append_log(
        saved["student_id"], "INFO", "绑定学生", "-", "成功",
        title=saved.get("plan_name"), message="已同步学籍与实习计划",
    )
    return request.reply_json(
        {
            "ok": True,
            "student": {
                "account": saved["account"],
                "name": saved["name"],
                "plan_name": saved["plan_name"],
            },
        }
    )


def students_delete(request):
    account = str((request.body or {}).get("account") or "").strip()
    if not account:
        return request.reply_json({"ok": False, "error": "请选择要删除的学生"}, 400)
    if progress.get(account).get("active"):
        return request.reply_json({"ok": False, "error": "该学生正在填写中，请等待本次填写结束"}, 400)
    removed = store.delete_user(account)
    if not removed:
        return request.reply_json({"ok": False, "error": "未找到该学生，可能已被删除"}, 404)
    progress.forget(account)
    return request.reply_json(
        {"ok": True, "student": {"account": account, "name": removed.get("name")}}
    )


def progress_info(request):
    account = str(request.query.get("student") or "").strip()
    item = progress.get(account)
    item["kind_name"] = KIND_NAMES.get(item.get("kind"), "")
    return request.reply_json({"ok": True, "progress": item})


def logs_text(request):
    student = str(request.query.get("student") or "").strip()
    if not student:
        return request.reply_text("缺少学号参数")
    return request.reply_text(store.log_text(student))


def fill(request):
    body = request.body or {}
    mode = "manual" if body.get("mode") == "manual" else "auto"
    accounts = [str(item) for item in (body.get("students") or []) if str(item).strip()]
    kinds = [kind for kind in KINDS if kind in (body.get("kinds") or [])]
    contents = body.get("contents") or {}

    if not accounts:
        return request.reply_json({"ok": False, "error": "请选择需要填写的学生"}, 400)
    if not kinds:
        return request.reply_json({"ok": False, "error": "请选择月报、周报、日报中的至少一项"}, 400)
    if mode == "manual":
        short = [
            KIND_NAMES[kind]
            for kind in kinds
            if len(str(contents.get(kind) or "").strip()) < report_mod.MIN_WORDS
        ]
        if short:
            return request.reply_json(
                {"ok": False, "error": "、".join(short) + "内容不足 %d 字" % report_mod.MIN_WORDS},
                400,
            )

    request.start_sse()
    try:
        for account in accounts:
            _fill_student(request, account, kinds, mode, contents)
    except Exception as exc:
        request.emit({"type": "error", "message": "填写中断：%s" % exc})
    request.emit({"type": "done"})
    request.finish_sse()


def _content_for(request, account, kind, mode, contents, user):
    if mode == "manual":
        content = str(contents.get(kind) or "").strip()
        if len(content) < report_mod.MIN_WORDS:
            raise ValueError(
                "内容不足 %d 字（当前 %d 字）" % (report_mod.MIN_WORDS, len(content))
            )
        return content

    def on_delta(text):
        progress.chunk(account, text)
        request.emit({"type": "delta", "account": account, "kind": kind, "text": text})

    return writer.generate(
        kind, user, report_mod.period_label(kind), report_mod.MIN_WORDS, on_delta
    )


def _fill_student(request, account, kinds, mode, contents):
    user = store.get_user(account)
    if not user:
        request.emit({"type": "error", "message": "未找到学生 %s，请先添加" % account})
        return

    student_id = user.get("student_id") or account
    display = user.get("name") or account
    client = None

    for kind in kinds:
        kind_name = KIND_NAMES[kind]
        progress.start(account, kind)
        request.emit(
            {
                "type": "start",
                "account": account,
                "kind": kind,
                "label": "%s %s" % (display, kind_name),
            }
        )
        words = 0
        title = ""
        try:
            content = _content_for(request, account, kind, mode, contents, user)
            words = len(content)
            request.emit(
                {
                    "type": "content",
                    "account": account,
                    "kind": kind,
                    "text": content,
                    "words": words,
                }
            )
            if client is None:
                client = SiteClient(account, user.get("password") or "")
                client.login()
            progress.stage(account, "正在提交到平台")
            title = report_mod.submit(client, user.get("plan_id"), kind, content)
            store.append_log(
                student_id, "INFO", "填写" + kind_name, kind, "成功",
                title=title, words=words, message="已提交至实习平台",
            )
            progress.finish(account, "已提交")
            request.emit(
                {
                    "type": "saved",
                    "ok": True,
                    "account": account,
                    "kind": kind,
                    "title": title,
                    "words": words,
                    "counts": store.counts(student_id),
                }
            )
        except Exception as exc:
            store.append_log(
                student_id, "ERROR", "填写" + kind_name, kind, "失败",
                title=title, words=words, message=str(exc),
            )
            progress.finish(account, "提交失败")
            request.emit(
                {
                    "type": "saved",
                    "ok": False,
                    "account": account,
                    "kind": kind,
                    "error": str(exc),
                    "counts": store.counts(student_id),
                }
            )
