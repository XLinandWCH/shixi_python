# -*- coding: utf-8 -*-
"""
实习日志填写系统入口。

启动顺序：
1. 若当前是更新进程（--apply-update），替换程序文件后启动新版本并退出；
2. 若上次已下载好新版本，重启完成替换；
3. 正常启动服务，同时在后台检查 Gitee 上是否有新版本。
"""

import os
import sys
import threading
import webbrowser

import updater
from resource import store
from ui import server
from version import __version__


def main():
    # 更新进程：替换文件 → 启动新版本，本进程不再提供服务
    if len(sys.argv) > 1 and sys.argv[1] == updater.UPDATE_COMMAND:
        sys.exit(updater.run_update_helper(sys.argv[1:]))

    # 上次已下载好新版本，先完成替换再启动，避免带着旧代码继续跑
    if updater.apply_pending_update():
        print("正在完成更新，请稍候…")
        return

    store.ensure_storage()
    url = "http://%s:%d/" % (server.HOST, server.PORT)
    if not os.environ.get("SHIXI_NO_BROWSER"):
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    print("实习日志填写系统 v%s" % __version__)
    print("浏览器访问：%s" % url)
    print("按 Ctrl+C 停止服务")

    # 后台检查更新：发现新版本自动下载，下次启动时替换
    updater.start_background_check()

    server.serve()


if __name__ == "__main__":
    main()
