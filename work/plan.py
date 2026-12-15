# -*- coding: utf-8 -*-
"""登录后读取学籍信息与实习计划，组装 resource 需要的档案。"""

from .client import SiteClient

DEFAULT_MIN_WORDS = 400
PLAN_FIELDS = ("daily_report", "weekly_report", "monthly_report")


class PlanError(Exception):
    """账号可用但缺少实习计划等业务性错误。"""


def parse_limits(plan):
    """计划里的报表配置形如 "1,1,400,6,1"，第三位为最少字数。"""
    limits = {}
    mapping = {"daily": "daily_report", "weekly": "weekly_report", "monthly": "monthly_report"}
    for kind, key in mapping.items():
        parts = str(plan.get(key) or "").split(",")
        if len(parts) > 2 and parts[2].strip().isdigit():
            limits[kind] = max(DEFAULT_MIN_WORDS, int(parts[2]))
    return limits


def fetch_profile(account, password):
    """登录并返回可直接写入 users.csv 的学生档案。"""
    client = SiteClient(account, password)
    client.login()

    info = client.user_info()
    plans = client.plans()
    if not plans:
        raise PlanError("该账号没有可用的实习计划，请联系指导老师")

    plan = plans[0]
    limits = parse_limits(plan)
    min_words = max(limits.values()) if limits else DEFAULT_MIN_WORDS

    return {
        "account": str(account).strip(),
        "password": str(password),
        "student_id": str(info.get("user_sn") or account).strip(),
        "name": info.get("name") or "",
        "college": info.get("college_name") or "",
        "class_name": info.get("class_name") or "",
        "practice_plan_student_id": plan.get("practice_plan_student_id") or "",
        "plan_name": plan.get("plan_name") or "",
        "plan_id": plan.get("plan_id") or "",
        "status": plan.get("status"),
        "min_words": min_words,
    }
