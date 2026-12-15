# -*- coding: utf-8 -*-
"""管理员校验：账号密码存在 MySQL 的 admins 表，代码里不再保留明文。

停用（disabled_at 非空）的账号直接登录失败。
"""

from resource import db

SESSION_COOKIE = "scnet_sid"


def verify(account, password):
    return db.verify_admin(account, password)
