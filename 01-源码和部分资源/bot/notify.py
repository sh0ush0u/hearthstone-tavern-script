"""PushPlus 异步通知。测试发送和正常通知互不影响。"""
import json
import threading
import time
import urllib.error
import urllib.request

TOKEN = ""
DEBOUNCE_MIN = 30
DEFAULT_EVENTS = {
    "offline": True,
    "stuck": True,
    "emulator": True,
    "recovery": True,
    "scheduled_end": True,
    "match_end": False,
    "hourly": True,
    "daily": False,
}
_events = DEFAULT_EVENTS.copy()
_last_sent = {}
_lock = threading.Lock()


def set_token(token):
    global TOKEN, _last_sent
    token = (token or "").strip()
    with _lock:
        if token != TOKEN:
            TOKEN = token
            # 旧请求仍持有原记录，即使切回同一个令牌也不会改动新记录。
            _last_sent = {}


def set_events(mapping):
    """替换开关，旧配置中缺失的项目使用默认值。"""
    settings = {key: mapping.get(key, default) is True for key, default in DEFAULT_EVENTS.items()}
    with _lock:
        _events.update(settings)


def enabled(event) -> bool:
    with _lock:
        return bool(TOKEN) and _events.get(event, False)


def _send(token, title, msg):
    """仅返回本地生成的提示，不把网络异常或接口响应带入日志和界面。"""
    try:
        data = json.dumps({
            "token": token, "title": title, "content": msg,
            "template": "html", "channel": "wechat",
        }).encode()
        request = urllib.request.Request(
            "https://www.pushplus.plus/send", data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.load(response)
    except TimeoutError:
        return False, "PushPlus 请求超时，请稍后重试"
    except urllib.error.HTTPError:
        return False, "PushPlus 服务请求失败，请稍后重试"
    except (urllib.error.URLError, OSError):
        return False, "无法连接 PushPlus，请检查网络"
    except Exception:
        return False, "无法确认 PushPlus 返回结果，请稍后重试"
    if not isinstance(result, dict) or result.get("code") != 200:
        return False, "PushPlus 未受理，请检查令牌、微信绑定和推送额度"
    return True, "PushPlus 已受理，请在微信中确认是否收到消息"


def _queue(token, title, msg, callback) -> bool:
    def _post():
        callback(*_send(token, title, msg))

    try:
        threading.Thread(target=_post, daemon=True).start()
    except (RuntimeError, OSError):
        callback(False, "无法启动通知线程，请稍后重试")
        return False
    return True


def send_alert(title, msg, *, event="offline", throttle=True) -> bool:
    """返回是否排队。默认同标题限频 30 分钟，独立事件可跳过限频。"""
    with _lock:
        token = TOKEN
        if not token or not _events.get(event, False):
            return False
        sent = _last_sent
        now = time.time()
        if throttle:
            last = sent.get(title)
            if last is not None and 0 <= now - last < DEBOUNCE_MIN * 60:
                return False
            sent[title] = now

    def _complete(ok, message):
        if ok:
            return
        with _lock:
            if sent is not _last_sent:
                return
            if throttle and sent.get(title) == now:
                sent.pop(title, None)
        print(f"[通知] {message}")

    return _queue(token, title, msg, _complete)


def send_test(token, callback) -> None:
    """只使用输入框的令牌。后台回调仅确认接口是否受理。"""
    token = (token or "").strip()
    if not token:
        callback(False, "请先填写 PushPlus 令牌")
        return
    _queue(token, "MaaTavernBot 测试通知", "收到此消息说明微信通知可正常送达。", callback)
