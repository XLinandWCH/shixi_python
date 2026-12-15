# -*- coding: utf-8 -*-
"""本地模拟 Gitee 开放接口，用来验证自动更新流程（仅测试用，不参与打包）。

用法（在 shixi_python 目录下）：

    .venv\\Scripts\\python.exe tests\\fake_gitee.py dist\\shixi_python-1.0.1.zip 1.0.1 18000

然后用环境变量把程序的更新地址指过来：

    $env:SHIXI_GITEE_API = "http://127.0.0.1:18000"
    .\\dist\\shixi_python.exe
"""

import http.server
import json
import os
import sys
import urllib.parse


class Handler(http.server.BaseHTTPRequestHandler):
    archive = ""
    version = "0.0.0"

    def _json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/repos/xlinna/shixi/releases":
            name = os.path.basename(self.archive)
            return self._json(
                [
                    {
                        "tag_name": "v" + self.version,
                        "name": "v" + self.version,
                        "prerelease": False,
                        "body": "测试更新：%s" % self.version,
                        "html_url": "http://127.0.0.1/release",
                        "assets": [
                            {
                                "name": name,
                                "size": os.path.getsize(self.archive),
                                "browser_download_url": "http://%s/download/%s"
                                % (self.headers.get("Host"), name),
                            }
                        ],
                    }
                ]
            )
        if path.startswith("/download/"):
            file_path = os.path.join(os.path.dirname(self.archive), os.path.basename(path))
            if not os.path.isfile(file_path):
                return self._json({"error": "not found"}, 404)
            data = open(file_path, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if path.endswith("/contents/version.json"):
            return self._json({"error": "not found"}, 404)
        self._json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        print("[fake-gitee] " + (fmt % args), flush=True)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    Handler.archive = os.path.abspath(argv[0])
    Handler.version = argv[1]
    port = int(argv[2])
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("模拟 Gitee 接口：http://127.0.0.1:%d （版本 %s）" % (port, Handler.version), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
