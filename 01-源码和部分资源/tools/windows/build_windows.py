"""用当前 Python 环境构建 Windows 图形版。输出文件已存在时停止。"""
from importlib import metadata
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VERSION = runpy.run_path(str(ROOT / "bot/version.py"))["VERSION"]
NAME = f"MaaTavernBot-v{VERSION}-Windows-x64"


def build(work):
    site = metadata.distribution("maafw").locate_file("")
    agent = metadata.distribution("MaaAgentBinary").locate_file("MaaAgentBinary")
    if f"'ProductVersion', '{VERSION}'" not in (HERE / "version.txt").read_text(encoding="utf-8"):
        raise ValueError("请先更新 tools/windows/version.txt 和 quickstart.txt")
    subprocess.run([
        sys.executable, "-B", "-m", "PyInstaller", "--name", "MaaTavernBot",
        "--onedir", "--windowed", "--noupx", "--icon", "NONE",
        "--version-file", str(HERE / "version.txt"), "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'resource'};resource",
        "--add-binary", f"{site / 'maa/bin'};maa/bin",
        "--add-data", f"{agent};MaaAgentBinary", str(HERE / "windows_entry.py"),
    ], cwd=work, check=True)
    return work / "dist/MaaTavernBot"


def add_docs(app):
    docs = app / "docs"
    docs.mkdir()
    for name in ("DISCLAIMER.md", "USAGE.md"):
        shutil.copyfile(ROOT / "docs" / name, docs / name)
    shutil.copyfile(HERE / "quickstart.txt", app / "先读我.txt")
    licenses = app / "licenses"
    shutil.copytree(ROOT / "licenses", licenses)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
    versions = [f"Python {sys.version.split()[0]}"]
    for package in ("maafw", "MaaAgentBinary", "PySide6", "PySide6_Essentials",
                    "shiboken6", "numpy", "opencv-python", "StrEnum", "PyInstaller"):
        dist = metadata.distribution(package)
        versions.append(f"{package} {dist.version}")
        for item in dist.files or ():
            if not item.parts[0].endswith(".dist-info"):
                continue
            if not (item.name.lower().startswith(("license", "copying", "notice"))
                    or "licenses" in item.parts):
                continue
            dest = licenses / package / Path(*item.parts[1:])
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dist.locate_file(item), dest)
    (licenses / "components.txt").write_text("\n".join(versions) + "\n", encoding="utf-8")


def pack(app, output):
    add_docs(app)
    with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(app.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(app)
            if set(rel.parts) & {".maa", ".venv", "__pycache__", ".git", "debug", "logs"} \
                    or path.name in ("config.json", "mumu.ini", "last_port.txt") \
                    or path.name.startswith(".env") or path.suffix in (".log", ".pfx", ".key"):
                raise ValueError(f"不应打包的文件 {rel}")
            archive.write(path, f"{NAME}/{rel.as_posix()}")


def verify(archive, work):
    check = work / "离线检查 Windows"
    check.mkdir()
    with zipfile.ZipFile(archive) as z:
        z.extractall(check)
    exe = check / NAME / "MaaTavernBot.exe"
    result = subprocess.run([str(exe), "--self-test"], cwd=check, timeout=90)
    report = next(check.glob("self-test-*.txt"))
    detail = report.read_text(encoding="utf-8")
    print(detail)
    result.check_returncode()
    if not detail.rstrip().endswith("PASS"):
        raise RuntimeError("未通过 Windows 包离线检查")


if __name__ == "__main__":
    if sys.platform != "win32" or sys.maxsize < 2**32:
        sys.exit("请在 Windows x64 上使用 64 位 Python")
    output = ROOT / "dist" / (NAME + ".zip")
    output.parent.mkdir(exist_ok=True)
    if output.exists():
        sys.exit(f"请先移走旧的打包文件 {output}")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        app = build(work)
        archive = work / output.name
        pack(app, archive)
        verify(archive, work)
        archive.rename(output)
        print(output)
