# MaaTavernBot v1.8.4 修改版

## Windows 下载与启动

在本仓库的 **Releases → v1.8.4 → Assets** 下载 `MaaTavernBot-v1.8.4-Windows-x64.zip`。**完整解压**到可写目录，保留 `_internal` 文件夹，双击 `MaaTavernBot.exe`。无需安装 Python。MuMu 模拟器和游戏需自行安装，端口配置见[使用文档](docs/USAGE.md)。

GitHub 的 `Code → Download ZIP` 和 `Source code (zip)` 提供源码。误下源码时，回到 Releases 选择文件名包含 `Windows-x64` 的附件即可。

本项目在 [MaaTavernBot](https://github.com/0079527007/MaaTavernBot) 的基础上修改，用于学习 MaaFramework 的安卓界面识别、任务调度与异常恢复。链接沿用原项目资料。本仓库保存修改版源码，不含预装的 Python 环境、可执行文件、原版图标或界面主题。部分上游链接可能已失效。

原项目对代码标注 AGPL-3.0，另有图标和视觉设计的权利声明。请参阅[原项目免责声明](docs/DISCLAIMER.md)。游戏截图、OCR 模型等第三方资源的授权需单独核实。本程序会模拟游戏操作，可能导致账号受到限制或封禁。

## 从源码安装

使用 Windows 和 Python 3.12（64 位），在项目根目录打开 PowerShell 运行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests
```

第三条命令执行离线测试。安装完成后可双击 `MaaTavernBot.bat`。如果没有 `py` 命令，请用 Python 3.12 的实际路径创建虚拟环境。

使用中文游戏界面、横屏 1600×900、DPI 240 并开启 ADB 调试。请在设置页核对设备端口。自动开机仅适配安装于 `D:\MuMuPlayer\nx_main` 的 MuMu 0 号设备和端口 16384，其他环境请手动开机后连接。详细步骤见[使用文档](docs/USAGE.md)。


## 重新打包 Windows 运行版

完成源码安装后，在根目录打开 PowerShell 运行以下命令。

```powershell
.\.venv\Scripts\python.exe -m pip install PyInstaller==6.22.3
.\.venv\Scripts\python.exe -B -X utf8 tools\windows\build_windows.py
```

脚本会生成 EXE，收集运行依赖和许可文本，压缩后解压到临时目录做离线检查。通过后可在 `dist` 找到 `MaaTavernBot-v1.8.4-Windows-x64.zip`。同名 ZIP 已存在时会停止，以免覆盖旧包。请将 ZIP 添加到同一个源码标签的 Release。

## 修改说明

本版本改进了酒馆战棋入口复核、误入其他模式及旅途活动页面时的返回流程、招募操作确认和 MuMu 关机恢复。v1.8.4 新增八项微信通知开关、独立测试和保存、每小时统计及可选每日汇总。配置步骤见[使用文档](docs/USAGE.md)。应用内更新检测仍指向上游，不能用于更新这个修改版。

## 功能

| 功能 | 说明 |
|------|------|
| 自动导航 | 本地 OCR 复核酒馆战棋入口和大厅标题，识别到其他模式标题和返回按钮时尝试退出 |
| 活动页返回 | 核对旅途侧栏和左下金色弯箭头，返回后重新识别菜单 |
| 英雄选择 | 自动选第2个英雄并确认 |
| 升级酒馆 | 检测升级按钮和可用边框，每回合最多尝试一次 |
| 购买随从 | 识别剩余金币和随从位置，确认操作后再继续 |
| 打出手牌 | 识别可出手牌，检查手牌数和场上变化 |
| 英雄技能 | 检测技能按钮绿色边框后尝试使用 |
| 饰品选择 | 在可辨认的选择弹窗中尝试选择 |
| 出售随从 | 识别到至少 8 张手牌和 7 个场上随从时尝试卖掉最右侧随从 |
| 自动重开 | 对局结束自动重开 |
| 卡住自救 | 连续 5 分钟无有效进展时尝试重启，确认游戏画面后再报成功 |
| MuMu 开机 | GUI 可启动本机 #0，运行中发现关机时可自动开机、重新连接并恢复对战 |
| 定时运行 | 设置时间段自动启停 |
| 微信通知 | PushPlus 支持独立测试和保存，可订阅异常、恢复、每局、定时结束、小时及每日统计 |
| 系统托盘 | 最小化到托盘后台运行 |

