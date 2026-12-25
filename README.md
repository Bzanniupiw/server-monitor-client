# ServerMonitor Client

一个面向 Windows 的本地桌面客户端，通过 SSH 持续监控 Linux 服务器的 CPU、内存、NVIDIA GPU 和 GPU 进程归属。程序采用 PySide6 + Paramiko，监控工作始终在后台线程执行，不会阻塞界面。

## 已实现功能

- 密码或 OpenSSH 私钥认证；明确禁用 SSH Agent 和本机密钥自动探测
- 持久复用同一 SSH Transport，并设置 keepalive，避免每次刷新重新登录
- 首次连接展示 SHA-256 主机指纹，确认后原子写入本地保存；主机密钥变化时拒绝连接并展示新旧指纹
- 宽容读取系统 `~/.ssh/known_hosts`，跳过不支持的扩展行而不阻断连接
- 保存最多 10 个历史连接（不保存密码或私钥口令）
- CPU 使用率、物理内存总量/已用/可用量
- 每张 GPU 的核心利用率、显存占用率、显存容量和温度（不可用指标统一显示“—”，不以 0 冒充）
- GPU 任务表：GPU ID、PID、用户、完整命令、显存、进程 GPU 利用率、运行时间
- 表格按原始数值正确排序，支持右键复制 PID 或完整命令
- 1–300 秒自定义刷新、立即刷新（`Ctrl+R`）、断开连接
- 网络中断后保留最后一次数据，并按 1/2/5/10/30 秒退避自动重连
- CPU/内存可用而 `nvidia-smi` 失败时进行局部降级并显示原因
- 内置 `--demo` 演示数据，方便在没有服务器时验收界面

## 下载与使用

普通 Windows 用户可直接前往本仓库的 **Releases** 页面下载预构建的 `ServerMonitor.exe` 及对应的 `.sha256` 校验文件，无需安装 Python 或其他依赖。

被监控的 Linux 服务器需要：

- 可访问的 SSH 服务；
- `/proc/stat` 与 `/proc/meminfo`；
- NVIDIA 驱动及可执行的 `nvidia-smi`（可选，缺失时自动降级展示 CPU 与内存）；
- `ps` 命令，并允许当前 SSH 用户读取目标进程信息。

## 本地开发

本地开发需要 Python 3.10 或更高版本：

```powershell
cd server-monitor-client
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
server-monitor
```

没有可连接服务器时，可启动演示界面：

```powershell
python -m server_monitor --demo
```

运行测试：

```powershell
python -m pytest
```

## 构建单文件 EXE

在 Windows PowerShell 中执行：

```powershell
.\build.ps1
```

脚本会建立项目专用虚拟环境、安装依赖、运行测试，然后使用 PyInstaller 生成：

```text
dist\ServerMonitor.exe
```

重复构建且依赖没有变化时可以使用：

```powershell
.\build.ps1 -SkipInstall
```

本项目同时提供 GitHub Actions 自动构建工作流：推送 `v*` 标签（例如 `v1.0.1`）后，会在干净的 Windows 云端环境中运行测试、构建 `ServerMonitor.exe` 并自动发布到 GitHub Releases。

## 数据采集说明

客户端通过标准命令采集以下远端数据源：

- `/proc/stat`：相邻采样的 CPU 时间差；
- `/proc/meminfo`：`MemTotal`、`MemAvailable` 等；
- `env LC_ALL=C nvidia-smi --query-gpu ... --format=csv,noheader,nounits`：GPU 物理状态；
- `env LC_ALL=C nvidia-smi --query-compute-apps ...`：GPU UUID、PID 和显存；
- `env LC_ALL=C COLUMNS=4096 ps -ww -p ... -o pid= -o user:64= -o etimes= -o args=`：用户、完整命令和运行时间；
- `env LC_ALL=C nvidia-smi pmon -c 1 -s u`：尽力获取单进程 SM 利用率。

`--query-compute-apps` 本身不提供单进程 GPU 利用率。MIG、部分驱动或虚拟化环境不支持 `pmon` 或显存统计时，对应列会显示“—”；程序不会用整卡利用率或 0 值冒充不可用指标。

## 安全与隐私

- 密码和私钥口令只存在于当前进程内存中，不写入 `QSettings` 或日志；
- 历史连接仅保存服务器、端口、用户名、认证方式、私钥路径和刷新周期；
- 首次主机指纹应通过管理员或可信渠道核对后再确认；
- 进程命令可能包含敏感参数，客户端只展示当前快照，不进行落盘或导出。

## 项目结构

```text
src/server_monitor/
  app.py             Qt 应用入口与全局样式初始化
  models.py          不可变监控数据模型与凭证结构
  collector.py       Linux/NVIDIA 数据采集与合并
  parsers.py         可独立测试的纯解析逻辑
  ssh_session.py     SSH 认证、主机指纹和持久会话
  worker.py          后台轮询与断线重连线程
  demo.py            离线演示数据工作线程
  settings.py        非敏感历史配置存储
  assets/            应用矢量图标资源
  ui/                登录页、仪表盘、GPU 卡片、进程表格与样式
tests/               解析、采集、会话、线程与 UI 自动化测试
packaging/           Windows 图标生成脚本与 EXE 版本信息
ServerMonitor.spec   PyInstaller 单文件构建配置
build.ps1            Windows 一键构建脚本
.github/workflows/   GitHub Actions CI 测试与 Release 自动构建
```

## License

[MIT](LICENSE)
