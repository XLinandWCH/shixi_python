# -*- coding: utf-8 -*-
"""一次性迁移：把 shixi_python 里散落的明文资产收进 MySQL。

迁移内容：
1. 管理员账号 → admins（xlinnna / wjs2026）
2. 模型 API Key → agent_configs（AES-256-GCM 密文，与 shixi_rust 同格式）
3. resource/data/users.csv 的学生平台密码 → accounts（密文）

用法（在 shixi_python 目录下）：
    .venv\\Scripts\\python.exe scripts\\migrate_to_db.py --api-key sk-xxx

需要环境变量（可写在 shixi_python/.env）：
    DATABASE_URL=mysql://用户:密码@127.0.0.1:3306/shixi
    APP_SECRET=与 shixi_rust 相同的密钥
"""

import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from resource import db  # noqa: E402

ADMINS = [("管理员", "xlinnna", "123456"), ("管理员", "wjs2026", "123456")]
DEFAULT_API_URL = "https://discovery-api.intern-ai.org.cn/v1"
DEFAULT_MODEL = "Sage-S2.1-Flash"
SYSTEM_PROMPT = (
    "你是一名在企业参加岗位实习的高职学生，正在按学校要求撰写实习日志。"
    "写作要求：使用第一人称，语言朴实自然，像学生本人书写，不要空话套话；"
    "写清具体做了什么、怎么做的、遇到什么问题、如何解决、有什么收获和下一步打算；"
    "只输出正文，不要标题、序号、小标题、Markdown 符号和表情符号；"
    "不要编造具体企业名称、人名以及涉密信息。"
)
USERS_CSV = os.path.join(db.PROJECT_DIR, "resource", "data", "users.csv")

ADMINS_DDL = """
CREATE TABLE IF NOT EXISTS admins (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    name VARCHAR(64) NOT NULL DEFAULT '' COMMENT '姓名',
    account VARCHAR(64) NOT NULL COMMENT '登录账号',
    password VARCHAR(128) NOT NULL COMMENT '登录密码（明文，业务约定）',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
    disabled_at DATETIME DEFAULT NULL COMMENT '停用时间，NULL 表示正常',
    PRIMARY KEY (id),
    UNIQUE KEY uk_admins_account (account)
) ENGINE = InnoDB
  DEFAULT CHARSET = utf8mb4
  COLLATE = utf8mb4_general_ci COMMENT = '管理员登录账号'
"""


def migrate_admins():
    with db.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(ADMINS_DDL)
    for name, account, password in ADMINS:
        db._execute(
            "INSERT INTO admins (name, account, password) VALUES (%s, %s, %s) "
            "ON DUPLICATE KEY UPDATE name = VALUES(name)",
            (name, account, password),
        )
    print("管理员已就绪：%s" % "、".join(item[1] for item in ADMINS))


def migrate_agent(api_key, url, model):
    db.upsert_agent_config(
        model_id=model,
        url=url,
        api_key=api_key,
        temperature=0.7,
        system_prompt=SYSTEM_PROMPT,
        max_tokens=1600,
        timeout_secs=180,
    )
    print("模型配置已写入 agent_configs（api_key 已加密）")


def migrate_students():
    if not os.path.isfile(USERS_CSV):
        print("未发现 users.csv，跳过学生迁移")
        return 0
    with open(USERS_CSV, "r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    migrated = 0
    for row in rows:
        account = (row.get("account") or "").strip()
        password = row.get("password") or ""
        if not account:
            continue
        if not password:
            print("  跳过 %s：没有密码" % account)
            continue
        existing = db._query("SELECT password_enc FROM accounts WHERE account = %s", (account,))
        password_enc = db.encrypt(password)
        if existing:
            db._execute(
                "UPDATE accounts SET password_enc = %s WHERE account = %s",
                (password_enc, account),
            )
        else:
            db._execute(
                "INSERT INTO accounts (account, password_enc, student_id, name, college, "
                "class_name, practice_plan_student_id, plan_name, plan_id, min_words, "
                "start_time, end_time, enabled) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 400, NOW(), "
                "DATE_ADD(NOW(), INTERVAL 30 DAY), 1)",
                (
                    account,
                    password_enc,
                    (row.get("student_id") or account).strip(),
                    (row.get("name") or "").strip(),
                    (row.get("college") or "").strip(),
                    (row.get("class_name") or "").strip(),
                    (row.get("practice_plan_student_id") or "").strip(),
                    (row.get("plan_name") or "").strip(),
                    (row.get("plan_id") or "").strip(),
                ),
            )
        migrated += 1
        print("  已迁移 %s（密码已加密）" % account)
    backup = USERS_CSV + ".migrated"
    os.replace(USERS_CSV, backup)
    print("学生档案迁移完成 %d 条，原文件已改名为 %s" % (migrated, os.path.basename(backup)))
    return migrated


def main():
    parser = argparse.ArgumentParser(description="把 shixi_python 的明文资产迁移到 MySQL")
    parser.add_argument("--api-key", default=os.environ.get("SHIXI_LEGACY_API_KEY", ""))
    parser.add_argument("--api-url", default=DEFAULT_API_URL)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--skip-students", action="store_true")
    args = parser.parse_args()

    if not db.configured():
        raise SystemExit("未配置数据库：请先设置 DATABASE_URL（可写在 shixi_python/.env）")
    if not args.api_key:
        raise SystemExit("请用 --api-key 传入要迁移的模型 Key（或设置 SHIXI_LEGACY_API_KEY）")

    migrate_admins()
    migrate_agent(args.api_key.strip(), args.api_url.strip(), args.model.strip())
    if args.skip_students:
        print("按参数跳过学生迁移")
    else:
        migrate_students()
    print("迁移完成，可以启动服务验证登录")


if __name__ == "__main__":
    main()
