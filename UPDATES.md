# 自动更新说明

本目录的程序（`shixi_python`）带自动更新：启动时在后台检查 Gitee 上的新版本，
有更新就自动下载；**下次启动时**自动替换程序文件并启动新版本。

当前版本号在 `version.py` 里，打出来的 exe 会打印
`实习日志填写系统 v1.0.0`。

## 工作流程

1. `main.py` 启动 → `updater.start_background_check()` 在后台线程调用 Gitee 接口；
2. 发现更高版本 → 下载 `shixi_python-<版本>.zip`，解压到
   `updates/staged/<版本>/`，写入 `updates/pending.json`（不阻塞使用）；
3. 下次启动 → `updater.apply_pending_update()` 把当前 exe 复制成临时更新进程，
   当前进程立即退出；临时进程等 exe 解锁后覆盖 `shixi_python.exe`（旧文件备份到
   `updates/backup/<版本>/`），再启动新版本。

用户侧只有一次“闪一下重启”，数据目录 `resource/data` 不受影响。

```
程序目录/
├── shixi_python.exe
├── resource/data/            # 用户数据：users.csv、students/（更新不会覆盖）
└── updates/                  # 更新工作目录（可随时删除）
    ├── update.log            # 更新日志，出问题先看这里
    ├── state.json            # 最近一次检查结果
    ├── pending.json          # 已下载、等待安装的版本
    ├── staged/<版本>/         # 解压后的新程序
    ├── download/             # 下载的 zip
    ├── backup/<版本>/         # 被替换的旧文件
    └── launch.err            # 新版本启动失败时的错误输出
```

## 发布新版本（推荐：Gitee Release）

1. 改版本号并重新打包（在 `shixi_python` 目录下）：

   ```powershell
   .\.venv\Scripts\python.exe build_exe.py --version 1.0.1
   ```

   产物：`dist\shixi_python.exe`、`dist\shixi_python-1.0.1.zip`。

2. 在 <https://gitee.com/xlinna/shixi/releases> 新建 Release：
   - 标签：`v1.0.1`（必须能被程序解析出版本号）
   - 附件：上传 `dist\shixi_python-1.0.1.zip`
   - 不要把测试版勾成“预发布”，程序会跳过预发布。

3. 老版本程序下次启动就会看到更新，再下一次启动完成替换。

## 备用方式：提交 version.json

不想建 Release 时，可以把 exe 提交到仓库，并在仓库根目录放 `version.json`：

```json
{
  "version": "1.0.1",
  "file": "dist/shixi_python.exe",
  "notes": "修复若干问题"
}
```

程序会读取 `https://gitee.com/xlinna/shixi/raw/master/<file>` 下载。
Release 与 `version.json` 同时存在时取版本号更高的那个。

## 手动自检

```powershell
# 源码方式（不需要打包）
.\.venv\Scripts\python.exe updater.py --version   # 当前版本
.\.venv\Scripts\python.exe updater.py --check     # 立即检查 Gitee
.\.venv\Scripts\python.exe updater.py --status    # 查看状态
```

## 本地联调更新流程（不用真的发版）

`tests/fake_gitee.py` 可以模拟 Gitee 接口：

```powershell
# 1. 准备一个更高版本的更新包（会临时改写 version.py，最后记得改回来）
.\.venv\Scripts\python.exe build_exe.py --version 1.0.1

# 2. 起模拟接口
.\.venv\Scripts\python.exe tests\fake_gitee.py dist\shixi_python-1.0.1.zip 1.0.1 18000

# 3. 用环境变量把程序指向模拟接口，启动三次观察：
$env:SHIXI_GITEE_API = "http://127.0.0.1:18000"
$env:SHIXI_UPDATE_INTERVAL = "0"     # 关闭检查间隔限制
$env:SHIXI_NO_BROWSER = "1"          # 测试时不弹浏览器
.\dist\shixi_python.exe              # 第一次：后台下载；第二次：替换并启动新版本
```

已验证结果：第一次启动写 `pending.json`；第二次启动后
`shixi_python.exe` 的 SHA256 与更新包内一致，`updates\update.log` 出现
“新版本已启动”，新版本打印 `实习日志填写系统 v1.0.1`。

## 配置项

| 环境变量 | 作用 | 默认 |
| --- | --- | --- |
| `SHIXI_GITEE_API` | Gitee 接口地址 | `https://gitee.com/api/v5` |
| `SHIXI_GITEE_TOKEN` | 访问令牌（只读，私有仓库才需要；构建时注入，见下） | 未设置 |
| `SHIXI_GITEE_BRANCH` | `version.json` 所在分支 | `master` |
| `SHIXI_UPDATE_INTERVAL` | 两次检查最短间隔（秒） | `21600`（6 小时） |
| `SHIXI_NO_BROWSER` | 非空则不自动打开浏览器 | 未设置 |

## 注意

- 代码里不再保存访问令牌。Gitee 仓库是 **公开** 的话，客户端匿名就能读 Release，
  什么都不用配；是 **私有** 仓库才需要令牌，而且令牌必须随 exe 一起发出去（否则
  客户端无权读 Release，就没法更新）。做法是：构建时设环境变量
  `SHIXI_GITEE_TOKEN`，`build_exe.py` 会生成 `_build_secret.py` 并打进 exe，
  这个文件被 `.gitignore` 排除，仓库里永远看不到它。
  GitHub Actions 上则配仓库 Secret `SHIXI_GITEE_TOKEN`，工作流自动传进去。
- 只要令牌进过 exe，就一定能被提取，所以请用 **只读** 权限的令牌，泄露随时吊销。
  历史版本曾把只读令牌写进代码，如果你拿到过旧 exe 或旧提交，建议在 Gitee 上吊销它。
- 程序目录需要可写（`updates/`、`resource/data/`）；放在 `C:\Program Files`
  这类目录会失败，建议放在用户目录或 D 盘。
- 更新包只包含 `shixi_python.exe`，不会覆盖 `resource/data`，用户数据安全。
- 已有测试安装的旧版本（1.0.0 之前没有更新模块）不会自动升级，需要手动换一次新 exe。
