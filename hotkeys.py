import ctypes
from ctypes import wintypes
from PySide6.QtCore import QAbstractNativeEventFilter

user32 = ctypes.windll.user32
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

VK_MAP = {
    **{str(i): 0x30 + i for i in range(10)},
    **{chr(c): c for c in range(ord("A"), ord("Z") + 1)},
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    "SPACE": 0x20, "ENTER": 0x0D, "TAB": 0x09,
    "UP": 0x26, "DOWN": 0x28, "LEFT": 0x25, "RIGHT": 0x27,
    "HOME": 0x24, "END": 0x23, "PGUP": 0x21, "PGDOWN": 0x22,
    "INS": 0x2D, "DEL": 0x2E,
}


def parse_hotkey(hotkey_str):
    """Parse 'Ctrl+Alt+1' or '1' into (modifiers, vk, is_bare_digit)."""
    if not hotkey_str or hotkey_str.strip().lower() == "none":
        return None
    mods = MOD_NOREPEAT
    has_modifier = False
    vk = None
    for part in hotkey_str.replace(" ", "").split("+"):
        up = part.upper()
        if up in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
            has_modifier = True
        elif up == "ALT":
            mods |= MOD_ALT
            has_modifier = True
        elif up == "SHIFT":
            mods |= MOD_SHIFT
            has_modifier = True
        elif up in ("WIN", "META"):
            mods |= MOD_WIN
            has_modifier = True
        elif up in VK_MAP:
            vk = VK_MAP[up]
    if vk is None:
        return None
    is_bare_digit = (not has_modifier) and (0x30 <= vk <= 0x39)
    return mods, vk, is_bare_digit


class WinHotkeyManager(QAbstractNativeEventFilter):
    """OS-level RegisterHotKey manager (0% CPU polling)."""

    def __init__(self):
        super().__init__()
        self._callbacks = {}
        self._registered_ids = []
        self._next_id = 100

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
            if msg.message == WM_HOTKEY:
                cb = self._callbacks.get(msg.wParam)
                if cb:
                    cb()
                return True, 0
        return False, 0

    def set_profile_hotkeys(self, profiles, manual_mode_active, on_profile):
        """Register profile hotkeys. Bare 0-9 keys only register when Manual Mode is active."""
        self.unregister_all()
        for name, data in profiles.items():
            parsed = parse_hotkey(data.get("hotkey", "None"))
            if not parsed:
                continue
            mods, vk, is_bare_digit = parsed
            if is_bare_digit and not manual_mode_active:
                continue
            hk_id = self._next_id
            self._next_id += 1
            if user32.RegisterHotKey(None, hk_id, mods, vk):
                self._callbacks[hk_id] = lambda n=name: on_profile(n)
                self._registered_ids.append(hk_id)

    def unregister_all(self):
        for hk_id in self._registered_ids:
            user32.UnregisterHotKey(None, hk_id)
            self._callbacks.pop(hk_id, None)
        self._registered_ids.clear()