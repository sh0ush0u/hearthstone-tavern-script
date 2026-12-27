"""GUI 界面 —— 顶部导航 + 左侧控制 + 右侧日志"""

import os, sys, json, threading, time
from datetime import datetime, timedelta
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QLineEdit, QPushButton, QTextEdit, QGroupBox, QFrame,
    QCheckBox, QTimeEdit, QSystemTrayIcon, QMenu, QScrollArea,
    QStackedWidget, QDialog, QDialogButtonBox, QMessageBox, QStyle, QStyleOptionButton
)
from PySide6.QtCore import Qt, QTimer, Signal, QObject, QTime, QUrl, Slot, QSettings
from PySide6.QtGui import QFont, QDesktopServices, QIcon, QPainter, QPen, QColor
from bot.version import VERSION as APP_VERSION
from bot import device_session, mumu, notify
from bot.reports import RunReports


GAME_PACKAGE = "com.blizzard.wtcg.hearthstone"


def schedule_window(now, start, end):
    """返回当前定时区间的开始时间。跨午夜时，凌晨仍属于前一天的区间。"""
    clock = now.time()
    if start <= end:
        if not start <= clock < end:
            return None
    elif clock < end:
        now -= timedelta(days=1)
    elif clock < start:
        return None
    return datetime.combine(now.date(), start)


class LogSignal(QObject):
    new_log = Signal(str)
    show_dialog = Signal(str, str)
    connection_done = Signal(object, object, str)
    power_checked = Signal(object, str, str)
    start_done = Signal(object, str)
    stop_done = Signal(bool)
    quest_done = Signal()
    test_done = Signal(bool, str)


class GuiLogStream:
    def __init__(self, s): self.s = s; self.buf = ""
    def write(self, t):
        self.buf += t
        if "\n" in self.buf:
            ls = self.buf.split("\n"); self.buf = ls[-1]
            for l in ls[:-1]:
                if l.strip(): self.s.new_log.emit(l.strip())
    def flush(self):
        if self.buf.strip(): self.s.new_log.emit(self.buf.strip()); self.buf = ""


class NotificationCheckBox(QCheckBox):
    """酒馆主题只给选中框填色，再画一个勾。原生主题已有勾号。"""
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked() or not QApplication.instance().styleSheet():
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#FFF4CF"))
        pen.setWidthF(2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.translate(rect.center())
        painter.drawLine(-5, 0, -1, 4)
        painter.drawLine(-1, 4, 6, -4)
        painter.end()


class BotGUI(QMainWindow):
    VERSION = APP_VERSION
    GITHUB_API = "https://api.github.com/repos/hubugui1111-lab/MaaTavernBot/releases/latest"
    CHANGELOG = f"""
MaaTavernBot v{VERSION} 更新内容

• PushPlus 可单独保存和测试，支持异常、恢复、结算、定时结束、每小时和每日统计
• 识别旅途活动页，复核左下金色弯箭头后返回，继续进入酒馆战棋
• 新增 MuMu #0 开机按钮，运行中发现关机时可自动开机、重连并恢复
• 进入酒馆战棋前核对两张截图中的按钮文字与位置
• 误入其他模式时核对标题和返回按钮，回到菜单后重新定位
• 识别金币、商店和手牌，按后续画面确认购买与出牌结果
• 修正英雄技能坐标和随从识别范围，增加本次运行统计
• 用本地 OCR 检查任务，游戏重启后确认画面才发送成功通知
• 启动等待期间可以停止，手动停止后暂停本次定时运行
• 按完整端口号选择模拟器，使用已连接的设备关闭游戏
• 任务更换与自动对战互斥，避免同时操作同一个界面
• 运行日志限制显示条数，减少长时间运行的内存占用
""".strip()

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"MaaTavernBot v{self.VERSION}")
        self.resize(960, 640); self.setMinimumSize(800, 500)

        # 图标路径
        if getattr(sys, 'frozen', False):
            self._app_dir = sys._MEIPASS
        else:
            self._app_dir = os.path.dirname(os.path.abspath(__file__))
        ico = os.path.join(self._app_dir, "resource", "app_icon.ico")
        if os.path.exists(ico):
            self.setWindowIcon(QIcon(ico))
        self.controller = None; self.tasker = None
        self.running = False; self.connected = False
        self._connecting = self._stopping = self._quest_running = False
        self._paused_window = self._startup_cancel = self._startup_thread = None
        self._quitting = False
        self._credential_load_failed = False
        self._main_job = None
        self._connection_cancel = self._checking_job = None
        self._stop_pending = False
        self._next_power_check = 0.0
        self._power_check_error = ""
        self._device_address = None
        self._recoveries = []
        self._reports = RunReports()
        self._scheduled_end = False
        self._pending_recovery = None
        self._emulator_outage = False
        self._settings = QSettings(os.path.join(os.path.dirname(self._cfg_path()), "mumu.ini"),
                                   QSettings.Format.IniFormat)
        self.log_signal = LogSignal()

        self._setup_theme()
        self._build_ui()
        self._setup_tray()
        self._connect_signals()
        self._load_notification_settings()
        self._update_power_controls()

        self.schedule_timer = QTimer(); self.schedule_timer.timeout.connect(self._check_schedule); self.schedule_timer.start(15000)
        self.status_timer = QTimer(); self.status_timer.timeout.connect(self._refresh_status); self.status_timer.start(1000)
        QTimer.singleShot(500, self._startup_tasks)

    def _startup_tasks(self):
        """启动流程：公告 → 检查更新 → 自动连接"""
        self._show_announcement(from_startup=True)
        self._check_update(silent=True)
        QTimer.singleShot(1500, self._auto_connect)

    def _setup_theme(self):
        # QSS 已由 main() 从 resource/tavern.qss 加载
        pass

    def _build_ui(self):
        c = QWidget(); self.setCentralWidget(c)
        root = QVBoxLayout(c); root.setContentsMargins(8,8,8,8); root.setSpacing(6)

        # 标题栏
        hdr = QHBoxLayout()
        title = QLabel("MaaTavernBot"); title.setObjectName("title")
        hdr.addWidget(title); hdr.addStretch()
        ver = QLabel(f"v{self.VERSION}"); ver.setStyleSheet("color:#8D6E63;font-size:11px;")
        hdr.addWidget(ver); root.addLayout(hdr)

        # 顶部导航
        nav = QHBoxLayout(); nav.setSpacing(4)
        self.pages = QStackedWidget()
        nav_names = [("🎮 一键长草", 0), ("❓ 帮助", 1), ("🔧 工具", 2), ("⚙️ 设置", 3)]
        self.nav_btns = []
        for name, idx in nav_names:
            btn = QLabel(name); btn.setObjectName("nav_btn"); btn.setAlignment(Qt.AlignmentFlag.AlignCenter)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.mousePressEvent = lambda e, i=idx: self._switch_page(i)
            nav.addWidget(btn); self.nav_btns.append(btn)
        nav.addStretch()
        root.addLayout(nav)

        # 分隔线
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine); sep.setStyleSheet("background:#5D4037;max-height:1px;")
        root.addWidget(sep)

        # 页面
        self.pages.addWidget(self._page_play())
        self.pages.addWidget(self._page_help())
        self.pages.addWidget(self._page_tools())
        settings = QScrollArea()
        settings.setWidgetResizable(True)
        settings.setFrameShape(QFrame.Shape.NoFrame)
        settings.setWidget(self._page_settings())
        self.pages.addWidget(settings)
        root.addWidget(self.pages, 1)
        self._switch_page(0)

    def _switch_page(self, idx):
        for i, b in enumerate(self.nav_btns):
            b.setStyleSheet("QLabel#nav_btn { background: " + ("#5D4037" if i == idx else "transparent") + "; padding: 6px 16px; border-radius: 4px; font-size: 14px; }")
        self.pages.setCurrentIndex(idx)

    # ===== 一键长草 =====
    def _page_play(self):
        w = QWidget(); l = QHBoxLayout(w); l.setContentsMargins(0,4,0,0)
        # 左侧控制
        left = QWidget(); left.setFixedWidth(360); ll = QVBoxLayout(left); ll.setContentsMargins(0,0,6,0); ll.setSpacing(8)

        # 状态
        gs = QGroupBox("运行状态"); gsl = QVBoxLayout(gs)
        self.status_bar = QFrame(); self.status_bar.setObjectName("status_bar"); sb = QHBoxLayout(self.status_bar)
        self.lbl_phase = QLabel("阶段: -"); self.lbl_turn = QLabel("回合: -"); self.lbl_running = QLabel("● 已停止")
        self.lbl_running.setProperty("status", "stopped")
        sb.addWidget(self.lbl_phase); sb.addWidget(self.lbl_turn); sb.addStretch(); sb.addWidget(self.lbl_running)
        gsl.addWidget(self.status_bar); ll.addWidget(gs)

        # 控制按钮
        gc = QGroupBox("控制"); gcl = QHBoxLayout(gc)
        self.btn_start = QPushButton("▶ 开始"); self.btn_start.setObjectName("btn_start")
        self.btn_stop = QPushButton("■ 停止"); self.btn_stop.setObjectName("btn_stop")
        self.btn_stop.setEnabled(False)
        btn_tray = QPushButton("⤓ 托盘"); btn_tray.clicked.connect(self._minimize_to_tray)
        gcl.addWidget(self.btn_start); gcl.addWidget(self.btn_stop); gcl.addWidget(btn_tray)
        ll.addWidget(gc)

        power_box = QGroupBox("MuMu #0 · 端口 16384")
        power_row = QHBoxLayout(power_box)
        self.btn_power = QPushButton("⏻ 开机并连接")
        self.btn_power.setToolTip("仅启动本机 MuMu #0 并连接，不启动对战")
        self.auto_power = QCheckBox("自动开机并恢复")
        self.auto_power.setChecked(self._settings.value("auto_power", True, type=bool))
        self.auto_power.setToolTip("开始或定时运行时，确认设备关机后自动开机。主动关机前请先点停止。")
        power_row.addWidget(self.btn_power)
        power_row.addWidget(self.auto_power)
        ll.addWidget(power_box)

        # 定时
        gsc = QGroupBox("定时运行"); gscl = QVBoxLayout(gsc)
        self.sched_enable = QCheckBox("启用定时运行"); gscl.addWidget(self.sched_enable)
        r = QHBoxLayout(); r.addWidget(QLabel("开始:")); self.time_start = QTimeEdit(QTime(0,0)); self.time_start.setDisplayFormat("HH:mm"); r.addWidget(self.time_start)
        r.addWidget(QLabel("结束:")); self.time_end = QTimeEdit(QTime(8,0)); self.time_end.setDisplayFormat("HH:mm"); r.addWidget(self.time_end); r.addStretch()
        gscl.addLayout(r)
        self.lbl_sched = QLabel("定时未启用"); self.lbl_sched.setStyleSheet("color:#9E9E9E;"); gscl.addWidget(self.lbl_sched)
        ll.addWidget(gsc); ll.addStretch()

        # 右侧日志
        right = QWidget(); rl = QVBoxLayout(right); rl.setContentsMargins(6,0,0,0)
        glog = QGroupBox("操作日志"); gll = QVBoxLayout(glog)
        h = QHBoxLayout()
        self.lbl_stats = QLabel("本次运行统计将在启动后显示")
        self.lbl_stats.setWordWrap(True)
        h.addWidget(self.lbl_stats, 1)
        btn_clear = QPushButton("清空"); btn_clear.setMaximumWidth(50); btn_clear.clicked.connect(lambda: self.log_text.clear()); h.addWidget(btn_clear)
        gll.addLayout(h)
        self.log_text = QTextEdit(); self.log_text.setReadOnly(True); self.log_text.setFont(QFont("Consolas", 10))
        self.log_text.document().setMaximumBlockCount(1000)
        gll.addWidget(self.log_text); rl.addWidget(glog)

        l.addWidget(left); l.addWidget(right, 1)
        return w

    # ===== 帮助 =====
    def _page_help(self):
        w = QWidget(); l = QVBoxLayout(w)
        g = QGroupBox("使用说明"); gl = QVBoxLayout(g)
        txt = QTextEdit(); txt.setReadOnly(True); txt.setFont(QFont("Microsoft YaHei", 11))
        txt.setHtml("""
<h3>MaaTavernBot 使用说明</h3>
<p><b>1. 环境准备</b><br>
MuMu模拟器，分辨率<b>1600×900横屏、DPI 240</b>，开启ADB调试</p>
<p><b>2. 启动</b><br>
本机 MuMu #0（端口 16384）可点「开机并连接」。勾选自动开机后，点「开始」会按需开机，运行中设备异常关机也会尝试恢复。主动关闭模拟器前请先点「停止」。其他设备请在设置页输入 ADB 端口并连接。</p>
<p><b>3. 功能</b><br>
自动导航、选英雄、升级酒馆、购买随从、打出手牌、使用技能、饰品选择、对局重开。</p>
<p><b>4. 定时运行</b><br>
设置起止时间后启用定时，到点自动启停。手动停止后暂停本时段，点击开始可恢复。</p>
<p><b>5. 注意事项</b><br>
本软件开源免费，仅供学习交流。使用风险自负。</p>
<p><b>下载/反馈:</b> <a href='https://github.com/hubugui1111-lab/MaaTavernBot'>GitHub</a></p>
""")
        gl.addWidget(txt); l.addWidget(g)
        return w

    # ===== 工具 =====
    def _page_tools(self):
        w = QWidget(); l = QVBoxLayout(w)
        g = QGroupBox("任务管理"); gl = QVBoxLayout(g)
        gl.addWidget(QLabel("使用自带的本地 OCR 识别零进度任务并尝试更换。请先停止自动对战。"))
        btn = QPushButton("📋 检查并更换任务"); btn.setMinimumHeight(40); btn.clicked.connect(self._quest_reroll)
        gl.addWidget(btn); l.addWidget(g)
        g2 = QGroupBox("更多工具（预留）"); g2l = QVBoxLayout(g2)
        g2l.addWidget(QLabel("即将推出..."))
        l.addWidget(g2); l.addStretch()
        return w

    # ===== 设置 =====
    def _page_settings(self):
        w = QWidget(); l = QVBoxLayout(w)
        g = QGroupBox("ADB 连接"); gl = QVBoxLayout(g)
        r = QHBoxLayout(); r.addWidget(QLabel("端口:"))
        self.port_input = QLineEdit(self._initial_port()); self.port_input.setMaximumWidth(120); r.addWidget(self.port_input)
        self.btn_connect = QPushButton("连接"); r.addWidget(self.btn_connect)
        self.conn_status = QLabel("● 未连接"); self.conn_status.setProperty("status", "disconnected")
        r.addWidget(self.conn_status); r.addStretch()
        gl.addLayout(r)
        btn_find = QPushButton("🔍 查找设备"); btn_find.clicked.connect(self._list_devices); gl.addWidget(btn_find)
        l.addWidget(g)

        g_push = QGroupBox("PushPlus 微信通知")
        push = QVBoxLayout(g_push)
        row = QHBoxLayout()
        row.addWidget(QLabel("Token"))
        self.token_input = QLineEdit()
        self.token_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_input.setPlaceholderText("粘贴 PushPlus Token，清空并保存可关闭通知")
        row.addWidget(self.token_input, 1)
        self.btn_test_notify = QPushButton("发送测试消息")
        self.btn_save_notify = QPushButton("保存设置")
        row.addWidget(self.btn_test_notify)
        row.addWidget(self.btn_save_notify)
        push.addLayout(row)
        events = (
            ("offline", "游戏掉线"), ("stuck", "游戏卡住或重启失败"),
            ("emulator", "模拟器异常"), ("recovery", "开机或自动恢复成功"),
            ("scheduled_end", "定时挂机结束"), ("match_end", "每局结束"),
            ("hourly", "每小时运行统计"), ("daily", "每日汇总（零点）"),
        )
        self.notify_checks = {}
        grid = QGridLayout()
        for i, (name, label) in enumerate(events):
            box = NotificationCheckBox(label)
            box.setChecked(notify.DEFAULT_EVENTS[name])
            grid.addWidget(box, i // 4, i % 4)
            self.notify_checks[name] = box
        grid.setVerticalSpacing(9)
        push.addLayout(grid)
        self.notify_status = QLabel("测试只使用当前输入的 Token。保存后立即生效，无需重启。")
        self.notify_status.setWordWrap(True)
        self.notify_status.setTextFormat(Qt.TextFormat.PlainText)
        push.addWidget(self.notify_status)
        l.addWidget(g_push)

        g2 = QGroupBox("关于"); g2l = QVBoxLayout(g2)
        g2l.addWidget(QLabel(f"版本: v{self.VERSION}"))
        btn_chk = QPushButton("🔍 检测更新"); btn_chk.clicked.connect(lambda: self._check_update(silent=False)); g2l.addWidget(btn_chk)
        btn_ann = QPushButton("📢 查看公告"); btn_ann.clicked.connect(self._show_announcement); g2l.addWidget(btn_ann)
        l.addWidget(g2); l.addStretch()
        return w

    # ===== Tray =====
    def _setup_tray(self):
        self.tray = QSystemTrayIcon(self)
        icon_path = os.path.join(self._app_dir, "resource", "tray_icon.png")
        if os.path.exists(icon_path):
            self.tray.setIcon(QIcon(icon_path))
        else:
            from PySide6.QtGui import QPixmap, QPainter, QColor
            px = QPixmap(32,32); px.fill(Qt.GlobalColor.transparent); p = QPainter(px)
            p.setBrush(QColor("#5D4037")); p.drawRoundedRect(2,2,28,28,6,6); p.end()
            self.tray.setIcon(QIcon(px))
        self.tray.setToolTip(f"MaaTavernBot v{self.VERSION}")
        m = QMenu(); m.addAction("显示").triggered.connect(self._show_window)
        m.addAction("退出").triggered.connect(self._quit_app)
        self.tray.setContextMenu(m); self.tray.show()
    def _show_window(self): self.show(); self.activateWindow()
    def _quit_app(self):
        self._quitting = True
        self.schedule_timer.stop()
        if self.running or self._quest_running or self._connecting:
            self._stop()
        elif not self._stopping:
            self.tray.hide()
            QApplication.quit()

    def closeEvent(self, e):
        e.ignore()
        self._quit_app()

    # ===== 公告 =====
    def _show_announcement(self, from_startup=False):
        try:
            if from_startup:
                cfg = self._cfg_path()
                if os.path.exists(cfg):
                    try:
                        with open(cfg) as f:
                            if json.load(f).get("announcement_seen") == self.VERSION:
                                return
                    except: pass
            dlg = QDialog(self); dlg.setWindowTitle(f"MaaTavernBot v{self.VERSION} 更新内容")
            dlg.resize(520, 400)
            l = QVBoxLayout(dlg)
            text = QTextEdit(); text.setReadOnly(True); text.setFont(QFont("Microsoft YaHei", 11))
            text.setPlainText(self.CHANGELOG); l.addWidget(text)
            cb = QCheckBox("不再显示此公告"); l.addWidget(cb)
            bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok); bb.accepted.connect(dlg.accept); l.addWidget(bb)
            dlg.exec()
            if cb.isChecked():
                cfg = self._cfg_path()
                os.makedirs(os.path.dirname(cfg), exist_ok=True)
                existing = {}
                if os.path.exists(cfg):
                    with open(cfg) as f:
                        existing = json.load(f)
                existing["announcement_seen"] = self.VERSION
                with open(cfg, 'w') as f: json.dump(existing, f)
        except Exception as e:
            self._log(f"[公告] 错误: {e}")

    # ===== 更新检查 =====
    def _check_update(self, silent=False):
        def do():
            try:
                import urllib.request, json, urllib.error, socket
                req = urllib.request.Request(self.GITHUB_API, headers={"User-Agent": f"MaaTavernBot/{self.VERSION}"})
                data = json.loads(urllib.request.urlopen(req, timeout=8).read())
                latest = data.get("tag_name", "").lstrip("v")
                url = data.get("html_url", "https://github.com/hubugui1111-lab/MaaTavernBot/releases/latest")
                if not latest:
                    if not silent:
                        self.log_signal.show_dialog.emit("检测更新", "无法获取最新版本信息")
                    return
                cur_parts = [int(x) for x in self.VERSION.split(".")]
                new_parts = [int(x) for x in latest.split(".")]
                # 补零对齐: 1.5 vs 1.5.0 → [1,5,0] vs [1,5,0]
                max_len = max(len(cur_parts), len(new_parts))
                cur_parts += [0] * (max_len - len(cur_parts))
                new_parts += [0] * (max_len - len(new_parts))
                newer = False
                for c, n in zip(cur_parts, new_parts):
                    if n > c: newer = True; break
                    if n < c: break
                if newer:
                    msg = f"当前版本: v{self.VERSION}\n最新版本: v{latest}\n\n是否更新？"
                    self._show_update_dialog_via_signal("发现新版本", msg, url)
                elif not silent:
                    self.log_signal.show_dialog.emit("检测更新", f"当前 v{self.VERSION} 无可用更新")
            except (urllib.error.URLError, socket.timeout, ConnectionError, TimeoutError) as e:
                if not silent:
                    self.log_signal.show_dialog.emit("检测更新",
                        "网络不通，无法连接 GitHub\n如需检查更新请开启 VPN 或代理后重试")
            except Exception as e:
                if not silent:
                    self.log_signal.show_dialog.emit("检测更新", f"检查失败: {e}")
        threading.Thread(target=do, daemon=True).start()

    def _show_update_dialog_via_signal(self, title, msg, url):
        """通过信号从后台线程通知主线程显示更新弹窗"""
        # 直接在 do 线程里用 invokeMethod
        from PySide6.QtCore import QMetaObject, Qt, Q_ARG
        QMetaObject.invokeMethod(
            self, "_show_update_dialog",
            Qt.ConnectionType.QueuedConnection,
            Q_ARG(str, title), Q_ARG(str, msg), Q_ARG(str, url)
        )

    # ===== 任务 =====
    def _quest_reroll(self):
        if not self.connected: self._log("[任务] 请先连接"); return
        if self.running or self._stopping or self._quest_running or self._connecting:
            self._log("[任务] 当前操作尚未结束，请稍后再试")
            return
        self._quest_running = True
        self._update_power_controls()
        self._quest_cancel = threading.Event()
        self.btn_stop.setEnabled(True)
        self.btn_start.setEnabled(False)
        self._log("[任务] 开始检查...")
        def do():
            try:
                from bot.quest_reroll import QuestReroll
                qr = QuestReroll()
                old_stdout = sys.stdout
                sys.stdout = GuiLogStream(self.log_signal)
                try: qr.do_reroll(self.controller, tasker=self.tasker, cancel=self._quest_cancel)
                finally: sys.stdout = old_stdout
            except Exception as e: self.log_signal.new_log.emit(f"[任务] {e}")
            finally: self.log_signal.quest_done.emit()
        threading.Thread(target=do, daemon=True).start()

    @Slot()
    def _on_quest_done(self):
        self._quest_running = False
        self._update_power_controls()
        self.btn_stop.setEnabled(False)
        self.btn_start.setEnabled(True)
        if self._quitting:
            self.tray.hide()
            QApplication.quit()

    # ===== 连接 =====
    def _list_devices(self):
        self._log("查找设备...")
        def f():
            try:
                from maa.toolkit import Toolkit; self._maa_init()
                for d in Toolkit.find_adb_devices(): self.log_signal.new_log.emit(f"  {d.address}")
            except Exception as e: self.log_signal.new_log.emit(f"[错误] {e}")
        threading.Thread(target=f, daemon=True).start()

    def _initial_port(self):
        try:
            path = os.path.join(os.path.dirname(self._cfg_path()), "last_port.txt")
            with open(path, encoding="utf-8") as file:
                port = file.read().strip()
            if port:
                return port
        except (OSError, UnicodeError):
            pass
        return mumu.DEFAULT_PORT if mumu.available() else "16416"

    def _auto_connect(self):
        if not (self.connected or self._connecting or self.port_input.isModified() or self._quitting):
            # 仅打开窗口时尝试普通连接。开机需要用户点击按钮或进入定时区间。
            self._connect()

    def _power_target(self):
        if self.port_input.text().strip() != mumu.DEFAULT_PORT:
            return False
        return not self.connected or device_session.is_local_mumu(self._device_address)

    def _auto_power_enabled(self):
        return self.auto_power.isChecked() and self._power_target() and mumu.available()

    def _update_power_controls(self):
        target = self._power_target()
        idle = not (self._connecting or self._stopping or self._stop_pending or self._quest_running or self._quitting)
        self.btn_power.setEnabled(target and idle and not self.running)
        self.auto_power.setEnabled(target and idle)

    def _power_log(self, message):
        from bot.game_bot import record_log
        line = f"[MuMu] {message}"
        record_log(line)
        self._log(line)

    def _connect(self, *, power=False, play=False):
        if self._connecting or self._stopping or self._quest_running or self._quitting:
            return
        if not power and (self.connected or self.running):
            return
        if power and (not self._power_target() or (self.running and not play)):
            self._log("[MuMu] 请核对端口，只支持本机 #0（16384）")
            return
        port = self.port_input.text().strip()
        if not port:
            self._log("[错误] 请输入端口号")
            return
        self._connecting = True
        self._connection_cancel = cancel = threading.Event()
        self._checking_job = None
        old_tasker = self.tasker if self._main_job is not None and not self._main_job.done else None
        self.running = play
        self.btn_connect.setEnabled(False)
        self.port_input.setEnabled(False)
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self._update_power_controls()
        if power:
            self._power_log("正在检查 #0 的电源状态")
        self._set_run_state("设备准备中" if power else "连接中", True)
        self._set_connection_status("连接中", False)

        def do():
            connection = None
            error = ""
            try:
                self._maa_init()
                connection = device_session.connect(port, self._app_dir, cancel, self._power_log,
                                                    power=power, old_tasker=old_tasker)
            except Exception as exc:
                error = str(exc) or "连接未完成"
            self.log_signal.connection_done.emit(cancel, connection, error)
        threading.Thread(target=do, daemon=True).start()

    def _set_connection_status(self, label, connected):
        self.conn_status.setText(f"● {label}")
        self.conn_status.setProperty("status", "connected" if connected else "disconnected")
        self.conn_status.style().unpolish(self.conn_status)
        self.conn_status.style().polish(self.conn_status)

    @Slot(object, object, str)
    def _on_connection_done(self, cancel, connection, error):
        if cancel is not self._connection_cancel:
            return
        self._connection_cancel = None
        self._connecting = False
        # 旧任务未确认停止时保留其引用，绝不并行启动第二个 MainLoop。
        if self._main_job is not None and not self._main_job.done:
            self._set_connection_status("旧任务未结束", False)
            self._power_log(error or "旧任务尚未退出，请点击停止")
            if not cancel.is_set() and not self._quitting:
                self._pause_after_failure("旧任务未退出，已暂停自动恢复", event="emulator")
            self._on_stop_done(False)
            return
        self._main_job = None
        if cancel.is_set() or self._quitting:
            connection = None
        self.connected = connection is not None
        self.port_input.setEnabled(not self.connected)
        self.btn_connect.setEnabled(not self.connected)
        if not self.connected:
            self._device_address = None
            self.controller = self.tasker = None
            self._set_connection_status("未连接", False)
            if not cancel.is_set() and not self._quitting:
                if self.running:
                    self._power_log(f"恢复失败，已暂停。{error}")
                    self._pause_after_failure("MuMu 开机或重新连接失败，请查看脚本日志", event="emulator")
                else:
                    self._log(f"[连接] {error}")
            self._on_stop_done(True)
            return
        self._device_address = connection.address
        self.controller, self.tasker = connection.controller, connection.tasker
        self.detector, self.bot_action = connection.detector, connection.action
        self._save_port(self.port_input.text().strip())
        self._set_connection_status("已连接", True)
        if connection.powered_on:
            if self._pending_recovery:
                if not self._emulator_outage:
                    notify.send_alert("模拟器异常", "恢复连接时发现 MuMu #0 已关机，现已重新开机。",
                                      event="emulator")
                self._reports.stats.emulator_restarts += 1
                self._pending_recovery = "MuMu #0 已重新开机并连接"
            else:
                notify.send_alert("模拟器开机成功", "MuMu #0 已开机，ADB 连接和截图均已确认。",
                                  event="recovery")
        self._log(f"[信息] 已连接 {connection.address}")
        self._update_power_controls()
        if self.running:
            if self.sched_enable.isChecked() and self._schedule_window(datetime.now()) is None:
                self._stop(close_game=True)
                return
            self._begin_game()
        else:
            self.btn_stop.setEnabled(False)
            self.btn_start.setEnabled(True)
            self._set_run_state("已停止", False)

    def _save_port(self, port):
        try:
            exe_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
            os.makedirs(os.path.join(exe_dir, '.maa'), exist_ok=True)
            with open(os.path.join(exe_dir, '.maa', 'last_port.txt'), 'w') as f: f.write(str(port))
        except: pass

    def _maa_init(self):
        exe_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
        from maa.toolkit import Toolkit
        os.makedirs(os.path.join(exe_dir, '.maa'), exist_ok=True); Toolkit.init_option(os.path.join(exe_dir, '.maa'))

    def _cfg_path(self):
        exe_dir = os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
        return os.path.join(exe_dir, '.maa', 'config.json')

    # ===== 开始/停止 =====
    def _set_run_state(self, text, active):
        self.lbl_running.setText(f"● {text}")
        self.lbl_running.setProperty("status", "running" if active else "stopped")
        self.lbl_running.style().unpolish(self.lbl_running)
        self.lbl_running.style().polish(self.lbl_running)

    def _start(self):
        if self.running or self._stopping or self._quest_running or self._quitting or self._connecting:
            return
        if not self.connected and not self._auto_power_enabled():
            self._log("[错误] 请先连接设备，或启用本机 MuMu #0 自动开机")
            return
        self._paused_window = None
        self._recoveries.clear()
        self._pending_recovery = None
        self._emulator_outage = self._scheduled_end = False
        self._save_notification_settings()
        self._reports.start()
        if not self.connected:
            self._connect(power=True, play=True)
            return
        self.running = True
        self._begin_game()

    def _begin_game(self):
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self._update_power_controls()
        self._set_run_state("启动中", True)
        self._log("检测游戏状态...")
        if not hasattr(self, "_orig_stdout"):
            self._orig_stdout = sys.stdout
            sys.stdout = GuiLogStream(self.log_signal)
        self._startup_cancel = threading.Event()
        self._startup_thread = threading.Thread(
            target=self._prepare_game, args=(self._startup_cancel,), daemon=True,
        )
        self._startup_thread.start()

    def _pause_after_failure(self, message, event="offline"):
        if self.sched_enable.isChecked():
            self._paused_window = self._schedule_window(datetime.now())
        title = "模拟器恢复失败" if event == "emulator" else "掉线"
        notify.send_alert(title, f"{message}。时间 {datetime.now():%H:%M:%S}", event=event)

    def _recover(self, reason):
        if not self.running or self._connecting or self._stopping or self._stop_pending or self._quitting:
            return
        if self.sched_enable.isChecked() and self._schedule_window(datetime.now()) is None:
            self._stop(close_game=True)
            return
        now = time.monotonic()
        self._recoveries = [t for t in self._recoveries if now - t < 600]
        if len(self._recoveries) >= 3:
            message = "10 分钟内已尝试恢复 3 次，暂停自动运行，请检查 MuMu 的错误原因"
            self._power_log(message)
            self._pause_after_failure(message, event="emulator")
            self._stop()
            return
        self._recoveries.append(now)
        self._power_log(f"{reason}，准备重新连接 #0")
        if not self._emulator_outage:
            notify.send_alert("掉线", f"{reason}，将尝试自动重连。", event="offline")
        self._reports.stats.errors += 1
        self._pending_recovery = "设备已重新连接"
        self._connect(power=True, play=True)

    def _monitor_power(self):
        return (self._power_target() and mumu.available()
                and (self.auto_power.isChecked() or notify.enabled("emulator")))

    def _check_power(self, job):
        """即使 Maa 正阻塞在获取画面，GUI 定时器仍可从 Windows 查询 MuMu。"""
        now = time.monotonic()
        if self._checking_job is not None or now < self._next_power_check:
            return
        # 平时每分钟复核，15 秒无可用画面则提前检查。
        if now - self.bot_action.last_frame_at < 15 and now < self._next_power_check + 45:
            return
        self._next_power_check = now + 15
        if not self._monitor_power():
            return
        self._checking_job = job

        def check():
            try:
                state, error = mumu.status(), ""
            except Exception as exc:
                state, error = "", str(exc)
            self.log_signal.power_checked.emit(job, state, error)
        threading.Thread(target=check, daemon=True).start()

    @Slot(object, str, str)
    def _on_power_checked(self, job, state, error):
        if job is not self._checking_job:
            return
        self._checking_job = None
        if (job is not self._main_job or not self.running or self._connecting or self._stopping
                or self._quitting or not self._monitor_power()):
            return
        if error and self._power_check_error != error:
            self._power_log(f"无法确认电源状态，稍后再检查。{error}")
        self._power_check_error = error
        if state in ("off", "booting"):
            reason = "设备已关机" if state == "off" else "设备正在启动"
            if not self._emulator_outage:
                self._emulator_outage = True
                action = "正在自动恢复。" if self.auto_power.isChecked() else "自动开机已关闭，请检查设备。"
                notify.send_alert("模拟器异常", f"MuMu #0 {reason}，{action}", event="emulator")
            if self.auto_power.isChecked():
                self._recover(reason)
        elif state == "ready" and self._emulator_outage:
            self._emulator_outage = False
            self.bot_action.recovery_notice = "模拟器已重新上线"

    def _prepare_game(self, cancel):
        """截图和等待在工作线程进行。只有界面线程可以提交 MainLoop。"""
        def get_phase():
            image = device_session.capture(self.controller, cancel)
            phase = self.detector.detect(image)
            if phase == "unknown" and not cancel.is_set():
                from bot.navigation import startup_page
                phase = startup_page(image, self.tasker, cancel)
            return phase

        try:
            if cancel.is_set():
                return
            phase = get_phase()
            self.log_signal.new_log.emit(f"[启动] 当前阶段: {phase}")
            if phase == "unknown" and not cancel.is_set():
                self.log_signal.new_log.emit("[启动] 正在启动游戏...")
                device_session.wait_job(self.controller.post_start_app(GAME_PACKAGE), cancel, "启动游戏")
                for i in range(24):
                    if cancel.wait(5):
                        return
                    phase = get_phase()
                    self.log_signal.new_log.emit(f"[启动] {(i+1)*5}s: {phase}")
                    if phase != "unknown":
                        break
        except Exception as exc:
            if not cancel.is_set():
                self.log_signal.start_done.emit(cancel, str(exc) or "截图或启动失败")
            return
        if not cancel.is_set():
            self.log_signal.start_done.emit(cancel, "")

    @Slot(object, str)
    def _on_start_done(self, cancel, error):
        # 已排队的旧回调也不能在用户点击停止后重新启动。
        if cancel is not self._startup_cancel or cancel.is_set() or not self.running:
            return
        self._startup_thread = self._startup_cancel = None
        if not error:
            try:
                self.bot_action.reset_session()
                self.bot_action.stats = self._reports.stats
                self.bot_action.recovery_notice = self._pending_recovery
                self._next_power_check = time.monotonic() + 15
                self._main_job = self.tasker.post_task("MainLoop")
            except Exception as exc:
                error = str(exc) or "任务提交失败"
        if error:
            self._log(f"[启动] 错误: {error}")
            if self._auto_power_enabled():
                self._recover("启动期间设备连接异常")
                return
            self._pause_after_failure("Bot 启动失败，请检查设备连接")
            self._on_stop_done(True)
            return
        self._pending_recovery = None
        self._emulator_outage = False
        self._set_run_state("运行中", True)
        self._log("[信息] Bot 启动")

    def _stop(self, close_game=False):
        if self._quest_running:
            self._quest_cancel.set()
            self.btn_stop.setEnabled(False)
            self._log("[任务] 正在取消检查")
            return
        if self._stopping or not (self.running or self._connecting):
            return
        if not close_game and self.sched_enable.isChecked():
            self._paused_window = self._schedule_window(datetime.now())
        if close_game:
            self._scheduled_end = True
        self._stopping = True
        self.running = False
        self.btn_stop.setEnabled(False)
        self._set_run_state("停止中", False)
        self._log("停止中...")
        self._checking_job = None
        self._update_power_controls()
        if self._connecting:
            # 等工作线程确认旧任务停止，期间不允许新的开始或定时重入。
            self._connection_cancel.set()
            return
        if self._startup_cancel is not None:
            self._startup_cancel.set()
        startup = self._startup_thread

        def do():
            try:
                if startup is not None:
                    # 启动准备期间尚未提交 MainLoop。
                    startup.join()
                else:
                    device_session.wait_job(self.tasker.post_stop(), threading.Event(), "停止任务")
            except Exception as exc:
                self.log_signal.new_log.emit(f"[停止] {exc}")
                self.log_signal.stop_done.emit(False)
                return
            if close_game:
                try:
                    device_session.wait_job(self.controller.post_stop_app(GAME_PACKAGE),
                                            threading.Event(), "关闭游戏")
                except Exception as exc:
                    self.log_signal.new_log.emit(f"[定时] 关闭游戏失败: {exc}")
            self.log_signal.stop_done.emit(True)
        threading.Thread(target=do, daemon=True).start()

    @Slot(bool)
    def _on_stop_done(self, stopped):
        self._stopping = False
        self._stop_pending = not stopped
        self._startup_thread = self._startup_cancel = None
        self._checking_job = None
        if stopped:
            self._reports.finish(self._scheduled_end)
            self._scheduled_end = False
            self._pending_recovery = None
            self._main_job = None
            self.running = False
            if hasattr(self, "_orig_stdout"):
                sys.stdout = self._orig_stdout
                del self._orig_stdout
            self.btn_start.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self._set_run_state("已停止", False)
            self._log("[信息] 已停止")
        else:
            self.running = True
            self.btn_stop.setEnabled(True)
            self._set_run_state("等待停止", False)
            self._log("[停止] 旧任务尚未退出，已禁用自动恢复，可再次点击停止")
        self._update_power_controls()
        if self._quitting:
            self.tray.hide()
            QApplication.quit()

    def _schedule_window(self, now):
        return schedule_window(now, self.time_start.time().toPython(), self.time_end.time().toPython())

    def _check_schedule(self):
        if not self.sched_enable.isChecked():
            self._paused_window = None
            self.lbl_sched.setText("定时未启用")
            return
        if self._stopping or self._stop_pending or self._quitting:
            return
        now = datetime.now()
        window = self._schedule_window(now)
        if window is None:
            self._paused_window = None
            if self.running:
                self._stop(close_game=True)
                self.lbl_sched.setText(f"自动停止 {now:%H:%M}")
            else:
                self.lbl_sched.setText(f"等待 {now:%H:%M}")
        elif self._paused_window == window:
            self.lbl_sched.setText("本时段已暂停，点击开始可恢复")
        elif self.running:
            self.lbl_sched.setText(f"运行中 {now:%H:%M}")
        elif self._quest_running:
            self.lbl_sched.setText("等待任务检查结束...")
        elif self._connecting:
            self.lbl_sched.setText("等待连接完成...")
        elif self.connected or self._auto_power_enabled():
            self._start()
            self.lbl_sched.setText(f"自动开始 {now:%H:%M}")
        else:
            self.lbl_sched.setText("等待连接...")

    def _log(self, msg): self.log_signal.new_log.emit(msg)
    @Slot(str)
    def _append_log(self, msg): self.log_text.append(f"{datetime.now():%H:%M:%S} {msg}")
    def _refresh_status(self):
        if not self._quitting and not self._stopping and not self._stop_pending:
            if self._connecting or self._startup_cancel is not None:
                status = "正在恢复连接" if self._pending_recovery else "启动中"
            elif self._emulator_outage:
                status = "模拟器未就绪"
            elif self._main_job is not None and self._main_job.done:
                status = "任务已结束"
            elif self._main_job is not None and time.monotonic() - self.bot_action.last_frame_at >= 15:
                status = "等待游戏画面"
            else:
                status = "运行中"
            self._reports.tick(status)
        if self._stop_pending:
            if not self._stopping and (self._main_job is None or self._main_job.done):
                self._on_stop_done(True)
            return
        if self.connected and self.running and not self._connecting and self._startup_cancel is None:
            if self._main_job is not None:
                if self._main_job.done:
                    if not self._main_job.succeeded and self._auto_power_enabled():
                        self._recover("主循环异常结束")
                        return
                    self._log("[停止] 主循环已结束，请检查设备连接和运行日志")
                    if not self._main_job.succeeded:
                        self._pause_after_failure("主循环异常结束，请检查设备连接")
                    self._on_stop_done(True)
                    return
                self._check_power(self._main_job)
            self.lbl_phase.setText(f"阶段: {self.bot_action.last_phase}")
            self.lbl_turn.setText(f"回合: {self.bot_action.turn_number}")
            self.lbl_stats.setText(self.bot_action.stats.summary())

    @Slot(str, str)
    def _show_info_dialog(self, title, msg):
        QMessageBox.information(self, title, msg)

    @Slot(str, str, str)
    def _show_update_dialog(self, title, msg, url):
        mb = QMessageBox(self); mb.setWindowTitle(title); mb.setText(msg)
        mb.addButton("更新", QMessageBox.ButtonRole.AcceptRole)
        mb.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        if mb.exec() == 0:
            QDesktopServices.openUrl(QUrl(url))

    def _connect_signals(self):
        self.btn_connect.clicked.connect(self._connect)
        self.btn_start.clicked.connect(self._start); self.btn_stop.clicked.connect(self._stop)
        self.log_signal.new_log.connect(self._append_log)
        self.log_signal.show_dialog.connect(self._show_info_dialog)
        self.btn_power.clicked.connect(lambda: self._connect(power=True))
        self.auto_power.toggled.connect(lambda checked: self._settings.setValue("auto_power", checked))
        self.port_input.textChanged.connect(self._update_power_controls)
        self.log_signal.connection_done.connect(self._on_connection_done)
        self.log_signal.power_checked.connect(self._on_power_checked)
        self.log_signal.start_done.connect(self._on_start_done)
        self.log_signal.stop_done.connect(self._on_stop_done)
        self.log_signal.quest_done.connect(self._on_quest_done)
        self.log_signal.test_done.connect(self._on_test_done)
        self.btn_test_notify.clicked.connect(self._test_notification)
        self.btn_save_notify.clicked.connect(self._save_notification_settings)
        self.sched_enable.toggled.connect(lambda: self._check_schedule())
        self.time_start.timeChanged.connect(lambda: self._check_schedule())
        self.time_end.timeChanged.connect(lambda: self._check_schedule())

    def _load_notification_settings(self):
        from bot.credentials import load_events, load_token
        try:
            token = load_token(self._cfg_path())
            saved = load_events(self._cfg_path())
        except Exception:
            self._credential_load_failed = True
            notify.set_token("")
            self.notify_status.setText("无法读取通知配置，请重新输入 Token 并保存。原凭据会保留。")
            self._log("[通知] 无法读取通知凭据，请重新填写")
            return
        self._credential_load_failed = False
        for name, box in self.notify_checks.items():
            box.setChecked(saved.get(name, notify.DEFAULT_EVENTS[name]))
        self.token_input.setText(token)
        notify.set_events(saved)
        notify.set_token(token)

    @Slot()
    def _save_notification_settings(self):
        from bot.credentials import save_token
        tok = self.token_input.text().strip()
        if self._credential_load_failed and not tok:
            self.notify_status.setText("旧凭据未能读取，请重新输入 Token。未覆盖原设置。")
            return
        events = {name: box.isChecked() for name, box in self.notify_checks.items()}
        notify.set_events(events)
        notify.set_token(tok)
        try:
            save_token(self._cfg_path(), tok, events=events)
            self._credential_load_failed = False
        except Exception:
            note = "无法保存通知设置，本次修改仅在当前会话生效。"
            self._log(f"[通知] {note}")
            self.notify_status.setText(note)
            return
        self.notify_status.setText("设置已保存并生效。" if tok else "设置已保存，微信通知已关闭。")

    @Slot()
    def _test_notification(self):
        token = self.token_input.text().strip()
        if not token:
            self.notify_status.setText("请先填写 PushPlus Token。")
            self.token_input.setFocus()
            return
        if not self.btn_test_notify.isEnabled():
            return
        self.btn_test_notify.setEnabled(False)
        self.notify_status.setText("正在向 PushPlus 发送测试消息…")
        def done(ok, message):
            try:
                self.log_signal.test_done.emit(ok, message)
            except RuntimeError:
                pass  # 测试期间窗口已退出。
        notify.send_test(token, done)

    @Slot(bool, str)
    def _on_test_done(self, ok, message):
        self.btn_test_notify.setEnabled(True)
        self.notify_status.setText(message)
        self._log(("[通知] " if ok else "[通知] 测试失败，") + message)

    def _minimize_to_tray(self): self.hide(); self._log("已最小化到托盘")


def main():
    app = QApplication(sys.argv); app.setStyle("Fusion")
    # 加载炉石酒馆 QSS 样式
    app_dir = sys._MEIPASS if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))
    qss_path = os.path.join(app_dir, "resource", "tavern.qss")
    if os.path.exists(qss_path):
        with open(qss_path, "r", encoding="utf-8") as f:
            app.setStyleSheet(f.read())
    app.setQuitOnLastWindowClosed(False)
    window = BotGUI()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__": main()
