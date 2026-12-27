@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "gui.py"
    exit /b
)
if exist "MaaTavernBot.exe" (
    start "" "MaaTavernBot.exe"
    exit /b
)
chcp 65001 >nul
echo 当前目录是源码，尚未安装 Python 运行环境。
echo 如需双击启动，请在 GitHub 仓库的 Releases 中下载
echo MaaTavernBot-v1.8.4-Windows-x64.zip
echo 完整解压后双击 MaaTavernBot.exe，并保留 _internal 文件夹。
echo 如需运行源码，请按 README.md 中的步骤安装依赖。
pause
exit /b 1
