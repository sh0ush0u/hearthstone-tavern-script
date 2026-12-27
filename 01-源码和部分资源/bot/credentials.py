"""PushPlus 凭据仅在用户保存设置时用 Windows 当前账户的 DPAPI 加密。"""
import base64
import ctypes
import json
import os
from pathlib import Path
import tempfile


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(data: bytes, *, encrypt: bool) -> bytes:
    if os.name != "nt":
        raise OSError("仅 Windows 支持本地凭据加密")
    buf = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.addressof(buf))
    target = _Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    # CRYPTPROTECT_UI_FORBIDDEN，未指定 LOCAL_MACHINE，密文绑定当前用户。
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.data))


def _settings(path: Path) -> dict:
    if not path.exists():
        return {}
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(cfg, dict):
        raise ValueError("配置格式错误")
    return cfg


def load_token(path: str) -> str:
    cfg = _settings(Path(path))
    encoded = cfg.get("pushplus_dpapi")
    if encoded:
        raw = base64.b64decode(encoded, validate=True)
        return _dpapi(raw, encrypt=False).decode("utf-8")
    return (cfg.get("pushplus_token") or "").strip()


def load_events(path: str) -> dict:
    events = _settings(Path(path)).get("pushplus_events")
    if not isinstance(events, dict):
        return {}
    return {name: value for name, value in events.items() if isinstance(value, bool)}


def save_token(path: str, token: str, *, events=None):
    dest = Path(path)
    cfg = _settings(dest)
    token = token.strip()
    if events is not None:
        cfg["pushplus_events"] = dict(events)
    if events is None and not token and not {"pushplus_token", "pushplus_dpapi"}.intersection(cfg):
        return
    cfg.pop("pushplus_token", None)
    if token:
        protected = _dpapi(token.encode("utf-8"), encrypt=True)
        cfg["pushplus_dpapi"] = base64.b64encode(protected).decode("ascii")
    else:
        cfg.pop("pushplus_dpapi", None)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=dest.parent, delete=False)
    try:
        with temp:
            json.dump(cfg, temp, ensure_ascii=False)
        os.replace(temp.name, dest)
    finally:
        Path(temp.name).unlink(missing_ok=True)
