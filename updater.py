# -*- coding: utf-8 -*-
"""自动更新：检查 Gitee 上的新版本，后台下载暂存，下次启动时替换程序。

工作流程
--------
1. 程序启动后 ``start_background_check()`` 在后台线程读取 Gitee 仓库信息；
2. 发现更高版本时在后台下载，解压到 ``updates/staged/<版本>/``，并写入
   ``updates/pending.json``；
3. 下次启动时 ``apply_pending_update()`` 先把当前 exe 复制成临时更新进程，
   当前进程随即退出；临时进程等 exe 解锁后覆盖程序文件，再启动新版本。

发布新版本有两条途径（详见 UPDATES.md）：
- 推荐：在 Gitee 创建 Release，tag 形如 ``v1.1.0``，并上传
  ``shixi_python-1.1.0.zip``（里面是 ``shixi_python.exe``）；
- 备用：仓库根目录放 ``version.json``（含 ``version`` 与 ``file``），
  并把编译好的 exe 一起提交到仓库。

命令行自检（在 shixi_python 目录下执行）：

    python updater.py --version     # 当前版本
    python updater.py --check       # 立即检查 Gitee 上是否有新版本
    python updater.py --download    # 检查并下载暂存
    python updater.py --status      # 查看更新状态
"""

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile

import requests

from version import __version__ as CURRENT_VERSION

APP_NAME = "shixi_python"
EXE_NAME = APP_NAME + ".exe"
UPDATE_COMMAND = "--apply-update"

# 仓库信息：可用环境变量覆盖，方便本地联调与私有部署
GITEE_API = (os.environ.get("SHIXI_GITEE_API") or "https://gitee.com/api/v5").rstrip("/")
GITEE_OWNER = "xlinna"
GITEE_REPO = "shixi"
GITEE_BRANCH = os.environ.get("SHIXI_GITEE_BRANCH") or "master"
# 只读令牌：优先环境变量；没设时用构建时注入的 _build_secret.py（仓库里不存令牌）
def _builtin_token():
    """build_exe.py 会按 SHIXI_GITEE_TOKEN 生成 _build_secret.py 并打进 exe。

    源码仓库里没有这个文件，所以从仓库跑源码时这里必然拿不到值（也不该拿到）。
    """
    try:
        from _build_secret import GITEE_TOKEN as token  # noqa: F401  仅构建产物中存在
    except Exception:
        return ""
    return str(token or "").strip()


GITEE_TOKEN = (os.environ.get("SHIXI_GITEE_TOKEN") or _builtin_token()).strip()

REQUEST_TIMEOUT = 30
CHUNK = 256 * 1024
# 两次后台检查的最短间隔（秒），可用 SHIXI_UPDATE_INTERVAL 覆盖
CHECK_INTERVAL = int(os.environ.get("SHIXI_UPDATE_INTERVAL") or 6 * 3600)

_APP_DIR = None
_VERSION_RE = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?")


# ---------------------------------------------------------------- 基础工具
def log(message):
    """同时输出到控制台和 updates/update.log（更新进程没有控制台也不报错）。"""
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        os.makedirs(update_dir(), exist_ok=True)
        with open(os.path.join(update_dir(), "update.log"), "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def is_frozen():
    """是否由 PyInstaller 打包运行。"""
    return bool(getattr(sys, "frozen", False))


def app_dir():
    """程序目录：打包后是 exe 所在目录，源码运行时是 shixi_python 目录。"""
    if _APP_DIR:
        return _APP_DIR
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def update_dir():
    return os.path.join(app_dir(), "updates")


def _staged_root():
    return os.path.join(update_dir(), "staged")


def _pending_file():
    return os.path.join(update_dir(), "pending.json")


def _state_file():
    return os.path.join(update_dir(), "state.json")


def parse_version(text):
    """把 ``v1.2.3``、``1.2`` 之类的标签解析成可比较的元组。"""
    match = _VERSION_RE.search(str(text or ""))
    if not match:
        return ()
    return tuple(int(part or 0) for part in match.groups())


def is_newer(candidate, current=None):
    """candidate 是否比当前版本更新。"""
    return parse_version(candidate) > parse_version(current or CURRENT_VERSION)


def _normalise_version(text):
    parts = parse_version(text)
    if not parts:
        return ""
    return "%d.%d.%d" % parts[:3]


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _update_state(**fields):
    path = _state_file()
    state = _read_json(path, {}) or {}
    state.update(fields)
    try:
        _write_json(path, state)
    except OSError as exc:
        log("写入更新状态失败：%s" % exc)
    return state


def _remove_pending():
    try:
        os.remove(_pending_file())
    except OSError:
        pass


def _clean_dir(path):
    shutil.rmtree(path, ignore_errors=True)


def _detached_flags():
    if os.name != "nt":
        return 0
    return getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )


def _child_env():
    """给子进程准备干净的环境变量。

    PyInstaller 单文件程序会通过 _PYI_* 变量把临时解包目录传给子进程，
    如果直接继承，新启动的程序会复用即将被删除的目录而启动失败。
    """
    env = os.environ.copy()
    for key in list(env):
        if key.upper().startswith("_PYI") or key.upper() in ("_MEIPASS2", "PYTHONHOME", "PYTHONPATH"):
            env.pop(key, None)
    if is_frozen():
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


# ---------------------------------------------------------------- Gitee 接口
def _auth_url(url):
    """私有仓库下载地址补上访问令牌（gitee.com 域名才处理）。"""
    if not GITEE_TOKEN or "gitee.com" not in url or "access_token=" in url:
        return url
    separator = "&" if "?" in url else "?"
    return "%s%saccess_token=%s" % (url, separator, GITEE_TOKEN)


def _api_get(path, params=None):
    query = {"access_token": GITEE_TOKEN} if GITEE_TOKEN else {}
    query.update(params or {})
    response = requests.get(
        GITEE_API + path,
        params=query,
        timeout=REQUEST_TIMEOUT,
        headers={"User-Agent": "shixi-updater/%s" % CURRENT_VERSION},
    )
    response.raise_for_status()
    return response.json()


def _pick_asset(assets):
    """优先取 zip，其次取 exe。"""
    fallback = None
    for asset in assets or []:
        url = str(asset.get("browser_download_url") or "").strip()
        if not url:
            continue
        name = str(asset.get("name") or os.path.basename(url))
        item = {"url": url, "name": name}
        if name.lower().endswith(".zip"):
            return item
        if name.lower().endswith(".exe") and fallback is None:
            fallback = item
    return fallback


def _release_candidates():
    """读取 Release 与 version.json，返回版本号最高的候选（无更新返回 None）。"""
    candidates = []
    try:
        releases = _api_get("/repos/%s/%s/releases" % (GITEE_OWNER, GITEE_REPO)) or []
    except Exception as exc:
        log("读取 Release 列表失败：%s" % exc)
        releases = []

    for item in releases:
        if item.get("prerelease"):
            continue
        version = _normalise_version(item.get("tag_name") or item.get("name"))
        asset = _pick_asset(item.get("assets"))
        if not version or not asset:
            continue
        candidates.append(
            {
                "version": version,
                "source": "release",
                "tag": item.get("tag_name") or "",
                "url": _auth_url(asset["url"]),
                "file_name": asset["name"],
                "notes": str(item.get("body") or "").strip()[:500],
                "page": item.get("html_url") or "",
            }
        )

    manifest = _fetch_manifest()
    if manifest:
        candidates.append(manifest)
    if not candidates:
        return None
    candidates.sort(key=lambda item: parse_version(item["version"]), reverse=True)
    return candidates[0]


def _fetch_manifest():
    """仓库根目录 version.json 兜底：{"version": "1.1.0", "file": "dist/shixi_python.exe"}"""
    try:
        data = _api_get(
            "/repos/%s/%s/contents/version.json" % (GITEE_OWNER, GITEE_REPO),
            {"ref": GITEE_BRANCH},
        )
        raw = base64.b64decode(data.get("content") or "").decode("utf-8")
        manifest = json.loads(raw)
    except Exception:
        return None
    version = _normalise_version(manifest.get("version"))
    path = str(manifest.get("file") or ("dist/" + EXE_NAME)).replace("\\", "/").lstrip("/")
    if not version or not path:
        return None
    url = "https://gitee.com/%s/%s/raw/%s/%s" % (
        GITEE_OWNER,
        GITEE_REPO,
        GITEE_BRANCH,
        urllib.parse.quote(path),
    )
    return {
        "version": version,
        "source": "manifest",
        "tag": GITEE_BRANCH,
        "url": _auth_url(url),
        "file_name": os.path.basename(path),
        "notes": str(manifest.get("notes") or "").strip()[:500],
        "page": "",
    }


def check_for_update(force=False):
    """检查新版本；有更新返回信息字典，没有（或未到检查间隔）返回 None。"""
    state = _read_json(_state_file(), {}) or {}
    last = float(state.get("last_check") or 0)
    if not force and time.time() - last < CHECK_INTERVAL:
        log("距离上次检查不足 %d 分钟，跳过本次检查" % max(CHECK_INTERVAL // 60, 1))
        return None

    info = _release_candidates()
    if not info or not is_newer(info["version"]):
        _update_state(
            last_check=time.time(),
            status="latest",
            latest_version=CURRENT_VERSION,
            message="未发现新版本",
        )
        return None

    _update_state(
        last_check=time.time(),
        status="found",
        latest_version=info["version"],
        message=info.get("notes") or "",
        page=info.get("page") or "",
    )
    return info


def _download(url, path):
    headers = {"User-Agent": "shixi-updater/%s" % CURRENT_VERSION}
    with requests.get(url, stream=True, timeout=REQUEST_TIMEOUT, headers=headers) as response:
        response.raise_for_status()
        done = 0
        with open(path, "wb") as handle:
            for chunk in response.iter_content(CHUNK):
                if not chunk:
                    continue
                handle.write(chunk)
                done += len(chunk)
    if done <= 0:
        raise RuntimeError("下载内容为空")


def _find_exe(root):
    """在解压目录中定位主程序，返回相对路径。"""
    if os.path.isfile(os.path.join(root, EXE_NAME)):
        return EXE_NAME
    for base, _dirs, files in os.walk(root):
        for name in files:
            if name.lower() == EXE_NAME.lower():
                return os.path.relpath(os.path.join(base, name), root)
    return ""


def download_and_stage(info):
    """下载并解压新版本到暂存目录，返回 pending 信息。"""
    version = info["version"]
    download_dir = os.path.join(update_dir(), "download")
    _clean_dir(download_dir)
    _clean_dir(_staged_root())
    os.makedirs(download_dir, exist_ok=True)
    os.makedirs(_staged_root(), exist_ok=True)

    file_name = info.get("file_name") or "%s-%s.zip" % (APP_NAME, version)
    archive_path = os.path.join(download_dir, file_name)
    _download(info["url"], archive_path)

    staged = os.path.join(_staged_root(), version)
    if zipfile.is_zipfile(archive_path):
        with zipfile.ZipFile(archive_path) as archive:
            archive.extractall(staged)
    else:
        os.makedirs(staged, exist_ok=True)
        target = os.path.join(staged, EXE_NAME)
        shutil.copy2(archive_path, target)

    exe_rel = _find_exe(staged)
    if not exe_rel:
        _clean_dir(staged)
        raise RuntimeError("更新包中未找到主程序 %s" % EXE_NAME)

    pending = {
        "version": version,
        "staged_dir": staged,
        "exe": exe_rel,
        "file_name": file_name,
        "source": info.get("source") or "",
        "notes": info.get("notes") or "",
        "downloaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _write_json(_pending_file(), pending)
    _update_state(status="staged", latest_version=version, message="已下载，等待下次启动替换")
    return pending


# ---------------------------------------------------------------- 暂存与安装
def pending_update():
    """返回待安装的更新信息；没有或已失效返回 None。"""
    data = _read_json(_pending_file(), None)
    if not isinstance(data, dict):
        return None
    staged = str(data.get("staged_dir") or "")
    exe_rel = str(data.get("exe") or "")
    if not (staged and exe_rel and os.path.isfile(os.path.join(staged, exe_rel))):
        log("暂存的更新包不完整，已忽略")
        _remove_pending()
        return None
    if not is_newer(data.get("version")):
        log("暂存版本 %s 不高于当前版本 %s，已忽略" % (data.get("version"), CURRENT_VERSION))
        _remove_pending()
        _clean_dir(_staged_root())
        return None
    return data


def _acquire_apply_lock():
    path = os.path.join(update_dir(), "apply.lock")
    try:
        os.makedirs(update_dir(), exist_ok=True)
        if os.path.exists(path) and time.time() - os.path.getmtime(path) < 600:
            return False
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("%d %s" % (os.getpid(), time.strftime("%Y-%m-%d %H:%M:%S")))
    except OSError:
        return False
    return True


def _release_apply_lock():
    try:
        os.remove(os.path.join(update_dir(), "apply.lock"))
    except OSError:
        pass


def _cleanup_helpers():
    """清理以前留下的更新进程副本（%TEMP%/shixi_python_*.exe）。"""
    folder = tempfile.gettempdir()
    try:
        names = os.listdir(folder)
    except OSError:
        return
    now = time.time()
    for name in names:
        if not (name.startswith(APP_NAME + "_") and name.lower().endswith(".exe")):
            continue
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) > 3600:
                os.remove(path)
        except OSError:
            pass


def apply_pending_update():
    """启动时安装已下载的新版本；返回 True 表示当前进程应退出（更新进程接手）。"""
    if not is_frozen():
        return False
    pending = pending_update()
    if not pending:
        return False
    if not _acquire_apply_lock():
        log("已有更新进程在处理，跳过本次启动替换")
        return False

    _cleanup_helpers()
    helper = os.path.join(
        tempfile.gettempdir(),
        "%s_%s_%d.exe" % (APP_NAME, pending["version"].replace(".", "_"), os.getpid()),
    )
    try:
        shutil.copy2(sys.executable, helper)
    except OSError as exc:
        log("创建更新进程失败：%s" % exc)
        _release_apply_lock()
        return False

    args = [
        helper,
        UPDATE_COMMAND,
        pending["staged_dir"],
        pending["exe"],
        str(os.getpid()),
        os.path.abspath(sys.executable),
        pending["version"],
    ]
    try:
        subprocess.Popen(
            args, close_fds=True, cwd=app_dir(), env=_child_env(), creationflags=_detached_flags()
        )
    except OSError as exc:
        log("启动更新进程失败：%s" % exc)
        _release_apply_lock()
        return False

    log("新版本 %s 已就绪，正在重启完成替换…" % pending["version"])
    return True


def _wait_process_exit(pid, timeout=180):
    """等待指定进程退出（Windows 下用 OpenProcess + WaitForSingleObject）。"""
    if not pid:
        return True
    if os.name != "nt":
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except OSError:
                return True
            time.sleep(0.5)
        return False

    import ctypes

    synchronize = 0x00100000
    handle = ctypes.windll.kernel32.OpenProcess(synchronize, False, int(pid))
    if not handle:
        return True
    try:
        return ctypes.windll.kernel32.WaitForSingleObject(handle, int(timeout * 1000)) == 0
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def _replace_file(source, target):
    """先写临时文件再原子替换，避免程序文件被写坏。"""
    folder = os.path.dirname(target)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = target + ".new"
    last_error = None
    for _ in range(40):
        try:
            shutil.copy2(source, tmp)
            os.replace(tmp, target)
            return
        except (OSError, PermissionError) as exc:
            last_error = exc
            time.sleep(0.3)
    try:
        os.remove(tmp)
    except OSError:
        pass
    raise RuntimeError("替换 %s 失败：%s" % (target, last_error))


def _install_staged(staged, target_dir, exe_rel, version):
    """把暂存的程序文件覆盖到安装目录，覆盖前备份旧文件。"""
    backup_root = os.path.join(update_dir(), "backup", version)
    count = 0
    for base, _dirs, files in os.walk(staged):
        for name in files:
            source = os.path.join(base, name)
            relative = os.path.relpath(source, staged)
            target = os.path.join(target_dir, relative)
            if os.path.isfile(target):
                backup = os.path.join(backup_root, relative)
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                try:
                    shutil.copy2(target, backup)
                except OSError:
                    pass
            _replace_file(source, target)
            count += 1
    if not os.path.isfile(os.path.join(target_dir, exe_rel)):
        raise RuntimeError("安装后未找到主程序 %s" % exe_rel)
    return count


def _launch(exe_path):
    """启动新版本，并把启动日志留在 updates/launch.out 便于排查。"""
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0
    log("启动新版本：%s" % exe_path)
    out_handle = err_handle = None
    try:
        err_handle = open(os.path.join(update_dir(), "launch.err"), "ab")
    except OSError:
        err_handle = None
    try:
        process = subprocess.Popen(
            [exe_path],
            cwd=os.path.dirname(exe_path) or None,
            close_fds=True,
            env=_child_env(),
            creationflags=flags,
            stderr=err_handle,
        )
    except OSError as exc:
        log("启动新版本失败：%s" % exc)
        return
    finally:
        for handle in (out_handle, err_handle):
            if handle:
                handle.close()

    time.sleep(3)
    code = process.poll()
    if code is not None:
        log("新版本启动后立即退出，退出码 %s，详见 updates/launch.err" % code)
    else:
        log("新版本已启动（PID %s）" % process.pid)


def run_update_helper(argv):
    """更新进程入口：等主程序退出 → 覆盖文件 → 启动新版本。"""
    if len(argv) < 6 or argv[0] != UPDATE_COMMAND:
        log("更新进程参数不完整：%r" % (argv,))
        return 1

    global _APP_DIR
    _staged, exe_rel, parent_pid, target_exe, version = argv[1:6]
    target_exe = os.path.abspath(target_exe)
    _APP_DIR = os.path.dirname(target_exe)

    log("更新进程启动，等待主程序（PID %s）退出" % parent_pid)
    _wait_process_exit(int(parent_pid or 0))

    ok = False
    try:
        count = _install_staged(str(_staged), _APP_DIR, exe_rel, version)
        log("新版本 %s 安装完成，共替换 %d 个文件" % (version, count))
        ok = True
        _update_state(
            status="updated",
            installed_version=version,
            installed_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            message="已替换为新版本",
        )
    except Exception as exc:
        log("安装新版本失败，继续使用旧版本：%s" % exc)
        _update_state(status="error", message="安装失败：%s" % exc)
    finally:
        _remove_pending()
        _release_apply_lock()
        if ok:
            _clean_dir(_staged_root())
            _clean_dir(os.path.join(update_dir(), "download"))
            _cleanup_helpers()

    _launch(target_exe)
    return 0 if ok else 1


# ---------------------------------------------------------------- 对外入口
def start_background_check(force=False):
    """启动后台检查线程（不阻塞主程序）。"""
    pending = pending_update()
    if pending:
        log("已下载新版本 %s，将在下次启动时自动替换" % pending.get("version"))
        return None
    thread = threading.Thread(
        target=_check_worker, kwargs={"force": force}, name="update-check", daemon=True
    )
    thread.start()
    return thread


def _check_worker(force=False):
    try:
        info = check_for_update(force=force)
        if not info:
            log("当前版本 %s 已是最新" % CURRENT_VERSION)
            return
        log("发现新版本 %s（当前 %s），开始后台下载" % (info["version"], CURRENT_VERSION))
        download_and_stage(info)
        log("新版本 %s 下载完成，下次启动时自动替换" % info["version"])
    except Exception as exc:
        log("检查更新失败：%s" % exc)
        _update_state(status="error", message=str(exc))


# ---------------------------------------------------------------- 命令行
def _main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    command = argv[0]
    if command == "--version":
        print(CURRENT_VERSION)
        return 0
    if command == "--check":
        print("当前版本：%s" % CURRENT_VERSION)
        info = check_for_update(force=True)
        print("最新版本：%s" % (info["version"] if info else "无（已是最新）"))
        if info:
            print("下载地址：%s" % info["url"])
        return 0
    if command == "--download":
        info = check_for_update(force=True)
        if not info:
            print("已是最新版本 %s" % CURRENT_VERSION)
            return 0
        pending = download_and_stage(info)
        print("已暂存 %s：%s" % (pending["version"], pending["staged_dir"]))
        return 0
    if command == "--status":
        print(json.dumps(_read_json(_state_file(), {}) or {}, ensure_ascii=False, indent=2))
        return 0
    print("未知参数：%s（使用 --help 查看用法）" % command)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
