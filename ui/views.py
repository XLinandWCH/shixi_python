# -*- coding: utf-8 -*-
"""页面模板：管理员登录、学生表格、填写日志。"""

import html

from resource import store

KIND_NAMES = {"monthly": "月报", "weekly": "周报", "daily": "日报"}
KIND_ORDER = ("monthly", "weekly", "daily")

_HEAD = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="/static/app.css">
</head>
"""


def login_page():
    return _HEAD.format(title="管理员登录") + """
<body class="login-body">
<form class="login-card" id="login-form" method="post" action="/api/login">
  <h1>实习日志填写系统</h1>
  <p class="muted">管理员登录</p>
  <label class="block">账号
    <input name="account" autocomplete="username" required>
  </label>
  <label class="block">密码
    <input name="password" type="password" autocomplete="current-password" required>
  </label>
  <button class="primary wide" type="submit">登录</button>
  <p class="error" id="login-error"></p>
</form>
<script src="/static/app.js"></script>
</body>
</html>
"""


def _modals():
    return """
<div class="modal" id="modal" hidden>
  <div class="modal-card">
    <h2>手动填写内容</h2>
    <p class="muted">每个类型不少于 400 字，确认后提交给所选学生。</p>
    <div id="modal-body"></div>
    <p class="error" id="modal-hint"></p>
    <div class="modal-actions">
      <button class="ghost" id="modal-cancel" type="button">取消</button>
      <button class="primary" id="modal-ok" type="button">确定并提交</button>
    </div>
  </div>
</div>
<div class="modal" id="add-modal" hidden>
  <div class="modal-card narrow">
    <h2>添加学生</h2>
    <p class="muted">输入学生的平台账号与密码，系统会登录并读取学籍、实习计划信息。</p>
    <label class="block"><span>账号（学号）</span>
      <input id="add-account" placeholder="例如 240504043" autocomplete="off">
    </label>
    <label class="block"><span>密码</span>
      <input id="add-password" placeholder="与平台登录密码一致" autocomplete="off">
    </label>
    <p class="error" id="add-msg"></p>
    <div class="modal-actions">
      <button class="ghost" id="add-cancel" type="button">取消</button>
      <button class="primary" id="add-ok" type="button">保存</button>
    </div>
  </div>
</div>
<div class="modal" id="delete-modal" hidden>
  <div class="modal-card narrow">
    <h2>删除学生</h2>
    <p class="muted">删除后该学生的本地档案与填写日志会一并清除，平台上的数据不受影响。</p>
    <label class="block"><span>选择学生</span>
      <select id="delete-select"></select>
    </label>
    <p class="error" id="delete-msg"></p>
    <div class="modal-actions">
      <button class="ghost" id="delete-cancel" type="button">取消</button>
      <button class="ghost danger" id="delete-ok" type="button">删除</button>
    </div>
  </div>
</div>
"""


def main_page(account):
    body = _HEAD.format(title="实习日志填写系统") + """
<body>
<header class="topbar">
  <div class="brand">实习日志填写系统</div>
  <div class="topbar-right">
    <span class="muted">管理员 {account}</span>
    <form method="post" action="/api/logout"><button class="link-btn" type="submit">退出</button></form>
  </div>
</header>
<main class="page">
  <section class="card">
    <div class="toolbar">
      <div class="field">
        <label for="mode">填写方式</label>
        <select id="mode">
          <option value="auto">自动填写</option>
          <option value="manual">手动填写</option>
        </select>
      </div>
      <div class="field">
        <label>学生</label>
        <div class="picker" id="student-picker">
          <button type="button" class="picker-btn" id="student-btn">请选择学生</button>
          <div class="picker-panel" id="student-panel"></div>
        </div>
      </div>
      <div class="field">
        <label>日志类型</label>
        <div class="picker" id="kind-picker">
          <button type="button" class="picker-btn" id="kind-btn">月报 / 周报 / 日报</button>
          <div class="picker-panel" id="kind-panel">
            <label class="check"><input type="checkbox" value="monthly" checked>月报</label>
            <label class="check"><input type="checkbox" value="weekly" checked>周报</label>
            <label class="check"><input type="checkbox" value="daily" checked>日报</label>
          </div>
        </div>
      </div>
      <button class="primary" id="start-btn" type="button">开始填写</button>
      <button class="ghost" id="refresh-btn" type="button">刷新</button>
      <div class="toolbar-gap"></div>
      <button class="ghost" id="add-open" type="button">添加学生</button>
      <button class="ghost danger" id="delete-open" type="button">删除学生</button>
    </div>
  </section>

  <section class="card">
    <div class="card-head"><h2>学生列表</h2><span class="muted" id="summary"></span></div>
    <div class="table-wrap">
    <table class="grid">
      <thead>
        <tr>
          <th>id</th><th>姓名</th><th>学号</th><th>班级</th>
          <th>月报</th><th>周报</th><th>日报</th><th>日志</th>
        </tr>
      </thead>
      <tbody id="rows"><tr><td colspan="8" class="empty">加载中</td></tr></tbody>
    </table>
    </div>
  </section>
</main>
""" + _modals() + """
<div class="toast" id="toast" hidden></div>
<script src="/static/app.js"></script>
<script src="/static/fill.js"></script>
</body>
</html>
"""
    return body.replace("{account}", html.escape(str(account or "")))


def _cells(logs):
    if not logs:
        return '<tr><td colspan="7" class="empty">暂无填写记录</td></tr>'
    rows = []
    for entry in reversed(logs):
        result = entry.get("result", "-")
        cls = "ok" if result == "成功" else "fail"
        rows.append(
            "<tr><td>{time}</td><td>{kind}</td><td>{level}</td>"
            '<td class="{cls}">{result}</td><td>{title}</td><td>{words}</td><td>{msg}</td></tr>'.format(
                time=html.escape(str(entry.get("time") or "-")),
                kind=html.escape(KIND_NAMES.get(entry.get("kind"), entry.get("action") or "-")),
                level=html.escape(str(entry.get("level") or "-")),
                cls=cls,
                result=html.escape(str(result)),
                title=html.escape(str(entry.get("title") or "-")),
                words=int(entry.get("words") or 0),
                msg=html.escape(str(entry.get("message") or "-")),
            )
        )
    return "".join(rows)


def logs_page(student_id):
    student_id = str(student_id or "").strip()
    user = store.get_user(student_id) or {}
    counts = store.counts(student_id)
    logs = store.read_logs(student_id)

    profile = "".join(
        "<span>%s: %s</span>" % (label, html.escape(str(value or "-")))
        for label, value in (
            ("姓名", user.get("name")),
            ("学号", user.get("student_id") or student_id),
            ("学院", user.get("college")),
            ("班级", user.get("class_name")),
        )
    )
    summary = "  ".join("%s %d 条" % (KIND_NAMES[kind], counts.get(kind, 0)) for kind in KIND_ORDER)
    return _HEAD.format(title="填写日志") + """
<body>
<header class="topbar">
  <div class="brand">填写日志</div>
  <div class="topbar-right"><a class="link" href="/">返回列表</a></div>
</header>
<main class="page">
  <section class="card">
    <div class="profile">{profile}</div>
    <div class="muted">{summary}</div>
  </section>
  <section class="card" id="progress-card" data-student="{student}" hidden>
    <div class="card-head"><h2>当前进度</h2><span class="muted" id="progress-stage"></span></div>
    <pre class="stream" id="progress-text"></pre>
  </section>
  <section class="card">
    <div class="card-head">
      <h2>日志信息</h2>
      <button class="ghost" id="copy-log" type="button" data-student="{student}">复制日志</button>
    </div>
    <table class="grid small wrap">
      <thead>
        <tr>
          <th>时间</th><th>类型</th><th>级别</th><th>结果</th>
          <th>标题</th><th>字数</th><th>说明</th>
        </tr>
      </thead>
      <tbody>{rows}</tbody>
    </table>
  </section>
</main>
<div class="toast" id="toast" hidden></div>
<script src="/static/app.js"></script>
</body>
</html>
""".format(profile=profile, summary=html.escape(summary), student=html.escape(student_id), rows=_cells(logs))
