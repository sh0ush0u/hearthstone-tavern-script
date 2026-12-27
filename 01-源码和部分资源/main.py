"""GUI 与命令行入口。启动时不结束其他同名进程。"""
import sys


def main():
    if "--cli" in sys.argv:
        from cli import main as start
    else:
        from gui import main as start
    start()


if __name__ == "__main__":
    main()
