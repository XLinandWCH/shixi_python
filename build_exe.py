# -*- coding: utf-8 -*-
"""把 shixi_python 打包成单文件 exe，并生成可上传到 Gitee Release 的 zip。

用法（在 shixi_python 目录下执行）：

    .venv\\Scripts\\python.exe build_exe.py                 # 使用 version.py 里的版本号
    .venv\\Scripts\\python.exe build_exe.py --version 1.0.1 # 指定版本号并写回 version.py

产物：
    dist\\shixi_python.exe                单文件程序
    dist\\shixi_python-<版本>.zip         上传到 Gitee Release 的更新包（内含 exe）
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
APP_NAME = "shixi_python"
DIST_DIR = os.path.join(ROOT, "dist")
BUILD_DIR = os.path.join(ROOT, "build")
VERSION_FILE = os.path.join(ROOT, "version.py")
SECRET_FILE = os.path.join(ROOT, "_build_secret.py")


def ensure_utf8_stdout():
    """Windows 控制台默认是 cp1252，打印中文会直接 UnicodeEncodeError（CI 上必现）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def write_build_secret():
    """把构建机上的 Gitee 只读令牌写成模块，随 exe 一起打包。

    令牌只存在于构建产物里，源码仓库（含 GitHub）永远不会提交这个文件。
    """
    token = (os.environ.get("SHIXI_GITEE_TOKEN") or "").strip()
    with open(SECRET_FILE, "w", encoding="utf-8") as handle:
        handle.write("# -*- coding: utf-8 -*-\n")
        handle.write('"""构建时自动生成，请勿提交、勿手工编辑。"""\n\n')
        handle.write("GITEE_TOKEN = %r\n" % token)
    if not token:
        print("提示：未设置 SHIXI_GITEE_TOKEN，打出的 exe 将无法访问私有 Gitee 仓库")
    return bool(token)


def read_version():
    with open(VERSION_FILE, "r", encoding="utf-8") as handle:
        match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', handle.read())
    if not match:
        raise SystemExit("version.py 中未找到 __version__")
    return match.group(1)


def write_version(version):
    with open(VERSION_FILE, "w", encoding="utf-8") as handle:
        handle.write(
            '# -*- coding: utf-8 -*-\n"""程序版本号：发布新版本时修改这里（build_exe.py --version 也会写入）。"""\n\n'
            '__version__ = "%s"\n' % version
        )


def run_pyinstaller():
    static_src = os.path.join(ROOT, "ui", "static")
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name",
        APP_NAME,
        "--distpath",
        DIST_DIR,
        "--workpath",
        BUILD_DIR,
        "--specpath",
        BUILD_DIR,
        "--add-data",
        "%s%sui/static" % (static_src, os.pathsep),
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "numpy",
        "--exclude-module",
        "PIL",
        # work/client.py 用到 Cryptodome（pycryptodomex），显式声明避免漏包
        "--hidden-import",
        "Cryptodome.Cipher.AES",
        "--hidden-import",
        "Cryptodome.Util.Padding",
        os.path.join(ROOT, "main.py"),
    ]
    print("执行：%s" % " ".join(command))
    subprocess.run(command, cwd=ROOT, check=True)


def make_zip(version):
    exe_path = os.path.join(DIST_DIR, APP_NAME + ".exe")
    if not os.path.isfile(exe_path):
        raise SystemExit("未生成 %s" % exe_path)
    zip_path = os.path.join(DIST_DIR, "%s-%s.zip" % (APP_NAME, version))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.write(exe_path, APP_NAME + ".exe")
    return exe_path, zip_path


def main():
    ensure_utf8_stdout()
    parser = argparse.ArgumentParser(description="打包 shixi_python 为 exe")
    parser.add_argument("--version", help="指定版本号，例如 1.0.1")
    parser.add_argument("--keep-build", action="store_true", help="保留 build 中间目录")
    args = parser.parse_args()

    if args.version:
        write_version(args.version.strip())
    version = read_version()

    for folder in (DIST_DIR, BUILD_DIR):
        shutil.rmtree(folder, ignore_errors=True)

    write_build_secret()
    run_pyinstaller()
    exe_path, zip_path = make_zip(version)
    if not args.keep_build:
        shutil.rmtree(BUILD_DIR, ignore_errors=True)

    print("")
    print("版本：%s" % version)
    print("程序：%s（%.1f MB）" % (exe_path, os.path.getsize(exe_path) / 1024 / 1024))
    print("更新包：%s（%.1f MB）" % (zip_path, os.path.getsize(zip_path) / 1024 / 1024))
    print("下一步：把更新包上传到 Gitee Release（tag 用 v%s）" % version)


if __name__ == "__main__":
    main()
