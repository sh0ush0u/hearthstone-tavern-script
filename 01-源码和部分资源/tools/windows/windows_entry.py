"""Windows 图形版入口。--self-test 在当前目录生成独立的离线检查报告。"""
import os
from pathlib import Path
import sys
import tempfile
import traceback


def offline_test(report):
    from gui import QApplication, BotGUI, Qt
    from bot.version import VERSION

    with tempfile.TemporaryDirectory() as state:
        class Preview(BotGUI):
            def _cfg_path(self):
                return os.path.join(state, "config.json")

            def _setup_tray(self):
                pass

            def _startup_tasks(self):
                pass

        app = QApplication([sys.argv[0]])
        app.setStyle("Fusion")
        window = Preview()
        window.status_timer.stop()
        window.schedule_timer.stop()
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.show()
        app.processEvents()
        if window.grab().isNull() or VERSION not in window.windowTitle():
            raise RuntimeError("未能绘制主窗口")
        if len(window.notify_checks) != 8 or window.token_input.text():
            raise RuntimeError("通知页初始化异常")
        print(window.windowTitle(), "GUI OK, 8 notification options", file=report, flush=True)
        window.hide()

        from maa.resource import Resource
        from maa.tasker import Tasker
        from maa.library import Library
        from tests.test_pipeline import OfflineController
        from bot.navigation import locate_with_tasker
        from bot.screen_regions import read_reference

        root = Path(sys._MEIPASS)
        if not Library.framework_libpath.resolve().is_relative_to(root):
            raise RuntimeError("加载了外部 MaaFramework")
        tasker = Tasker()
        tasker.set_log_dir("")
        tasker.set_save_draw(False)
        tasker.set_save_on_error(False)
        resource = Resource()
        controller = OfflineController()
        if not resource.post_bundle(root / "resource").wait().succeeded:
            raise RuntimeError("无法加载资源")
        if not controller.post_connection().wait().succeeded or not tasker.bind(resource, controller):
            raise RuntimeError("离线控制器初始化失败")
        print("MaaFramework + OpenCV OK", file=report, flush=True)
        for name, page in (("mode_select", "mode_select"), ("bg_lobby", "bg_lobby"),
                           ("journal_window", "journal")):
            frame = read_reference(root / "resource" / "image" / (name + ".png"))
            target = locate_with_tasker(frame, tasker)
            if not target or target.page != page:
                raise RuntimeError(f"{name} 页面识别失败")
            print(page, target.point, "OK", file=report, flush=True)


if __name__ == "__main__":
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if "--self-test" in sys.argv:
        with tempfile.NamedTemporaryFile("w", dir=".", prefix="self-test-", suffix=".txt",
                                         encoding="utf-8", delete=False) as report:
            try:
                offline_test(report)
                print("PASS", file=report)
            except Exception:
                traceback.print_exc(file=report)
                sys.exit(1)
    else:
        from gui import main
        main()
