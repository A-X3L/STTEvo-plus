from __future__ import annotations

import ctypes
import sys
import threading
import time

from config import get_config, hud_bridge, log_msg
from core.api import declencher_action_micro, exit_command_mode, is_command_mode_active

try:
    from pynput import keyboard as pynput_keyboard
except Exception:
    pynput_keyboard = None  # type: ignore[assignment]


XINPUT_BUTTON_MASKS: dict[str, int] = {
    "DPAD_UP": 0x0001,
    "DPAD_DOWN": 0x0002,
    "DPAD_LEFT": 0x0004,
    "DPAD_RIGHT": 0x0008,
    "START": 0x0010,
    "BACK": 0x0020,
    "L_THUMB": 0x0040,
    "R_THUMB": 0x0080,
    "LB": 0x0100,
    "RB": 0x0200,
    "A": 0x1000,
    "B": 0x2000,
    "X": 0x4000,
    "Y": 0x8000,
}

WINDOWS_VK_MAP: dict[int, str] = {
    8: "backspace",
    9: "tab",
    13: "enter",
    27: "esc",
    32: "space",
    33: "page_up",
    34: "page_down",
    35: "end",
    36: "home",
    37: "left",
    38: "up",
    39: "right",
    40: "down",
    45: "insert",
    46: "delete",
    186: ";",
    187: "=",
    188: ",",
    189: "-",
    190: ".",
    191: "/",
    192: "`",
    219: "[",
    220: "\\",
    221: "]",
    222: "'",
}


class _XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", ctypes.c_ushort),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class _XINPUT_STATE(ctypes.Structure):
    _fields_ = [
        ("dwPacketNumber", ctypes.c_uint32),
        ("Gamepad", _XINPUT_GAMEPAD),
    ]


def _load_xinput_dll():
    if sys.platform != "win32":
        return None
    for dll_name in ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll"):
        try:
            dll = ctypes.WinDLL(dll_name)
            dll.XInputGetState.argtypes = [ctypes.c_uint32, ctypes.POINTER(_XINPUT_STATE)]
            dll.XInputGetState.restype = ctypes.c_uint32
            return dll
        except Exception:
            continue
    return None


def _vk_to_key_name(vk: int) -> str | None:
    if 65 <= vk <= 90:
        return chr(vk).lower()
    if 48 <= vk <= 57:
        return chr(vk)
    if 96 <= vk <= 105:
        return f"num{vk - 96}"
    if 112 <= vk <= 135:
        return f"f{vk - 111}"
    return WINDOWS_VK_MAP.get(vk)


def _normalize_pynput_key(key) -> str:
    if pynput_keyboard is not None and isinstance(key, pynput_keyboard.Key):
        name = key.name or str(key)
        if name.endswith("_l") or name.endswith("_r"):
            base = name[:-2]
            if base in ("ctrl", "shift", "alt", "cmd"):
                return base
        if name == "alt_gr":
            return "alt"
        return name.lower()

    name_attr = getattr(key, "name", None)
    if name_attr:
        name = str(name_attr)
        if name.endswith("_l") or name.endswith("_r"):
            base = name[:-2]
            if base in ("ctrl", "shift", "alt", "cmd"):
                return base
        return name.lower()

    vk = getattr(key, "vk", None)
    if isinstance(vk, int):
        mapped = _vk_to_key_name(vk)
        if mapped:
            return mapped

    char = getattr(key, "char", None)
    if char and ord(str(char)[0]) >= 32:
        return str(char).lower()

    if vk is not None:
        return f"vk_{vk}"
    return str(key).lower()


def format_hotkey_display(raw: str) -> str:
    """Formate proprement un raccourci clavier pour l'affichage (ex: CTRL + ALT + P)."""
    parts = [p.strip() for p in (raw or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        return ""
    mod_order = {"ctrl": 0, "alt": 1, "shift": 2, "cmd": 3}
    mods = sorted((p.lower() for p in parts if p.lower() in mod_order), key=lambda m: mod_order[m])
    others = [p.lower() for p in parts if p.lower() not in mod_order]
    return " + ".join(p.upper() for p in (mods + others))


def format_gamepad_display(raw: str) -> str:
    """Formate proprement une touche ou combinaison manette en MAJUSCULES (ex: LB + RB)."""
    parts = [p.strip().upper() for p in (raw or "").replace(" ", "").split("+") if p.strip()]
    return " + ".join(parts)


class GlobalInputManager:
    """Gestionnaire global des raccourcis clavier (pynput) et combinaisons manette Xbox (XInput)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._suspended = False

        self._kb_listener = None
        self._pressed_keys: set[str] = set()
        self._hotkey_active = False

        self._capturing_hotkey = False
        self._capturing_gamepad = False
        self._gamepad_capture_deadline = 0.0
        self._gamepad_capture_peak: set[str] = set()
        self._gamepad_capture_started_press = False
        self._gamepad_capture_settle_at = 0.0

        self._xinput = _load_xinput_dll()
        self._gamepad_thread: threading.Thread | None = None
        self._gamepad_active = False

    def start(self) -> None:
        self._stop_event.clear()
        if pynput_keyboard is not None and self._kb_listener is None:
            try:
                self._kb_listener = pynput_keyboard.Listener(
                    on_press=self._on_key_press,
                    on_release=self._on_key_release,
                )
                self._kb_listener.daemon = True
                self._kb_listener.start()
            except Exception as exc:
                log_msg(f"Impossible de démarrer le listener clavier: {exc}", level="WARN")

        if self._xinput is not None and self._gamepad_thread is None:
            self._gamepad_thread = threading.Thread(
                target=self._poll_gamepad_loop,
                name="xinput_gamepad_poller",
                daemon=True,
            )
            self._gamepad_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._kb_listener is not None:
            try:
                self._kb_listener.stop()
            except Exception:
                pass
            self._kb_listener = None
        if self._gamepad_thread is not None and self._gamepad_thread.is_alive():
            self._gamepad_thread.join(timeout=0.5)
        self._gamepad_thread = None

    def set_suspended(self, suspended: bool) -> None:
        with self._lock:
            self._suspended = suspended
            self._pressed_keys.clear()
            self._hotkey_active = False
            self._gamepad_active = False

    def begin_hotkey_capture(self) -> None:
        with self._lock:
            self._capturing_hotkey = True
            self._pressed_keys.clear()

    def cancel_hotkey_capture(self) -> None:
        with self._lock:
            self._capturing_hotkey = False

    def begin_gamepad_capture(self, timeout_seconds: float = 8.0) -> None:
        clamped = min(8.0, max(1.0, float(timeout_seconds)))
        with self._lock:
            self._capturing_gamepad = True
            self._gamepad_capture_deadline = time.monotonic() + clamped
            self._gamepad_capture_peak.clear()
            self._gamepad_capture_started_press = False
            self._gamepad_capture_settle_at = 0.0

    def cancel_gamepad_capture(self) -> None:
        with self._lock:
            self._capturing_gamepad = False
            self._gamepad_capture_peak.clear()
            self._gamepad_capture_started_press = False

    def _parse_configured_hotkey(self) -> set[str]:
        raw = str(get_config("HOTKEY", "f8")).strip().lower()
        if not raw:
            return set()
        return {part.strip().lower() for part in raw.replace(" ", "").split("+") if part.strip()}

    def _parse_configured_gamepad(self) -> set[str]:
        raw = str(get_config("GAMEPAD_BUTTON", "R_THUMB")).strip().upper()
        if not raw:
            return set()
        return {part.strip().upper() for part in raw.replace(" ", "").split("+") if part.strip()}

    def _on_key_press(self, key) -> None:
        norm = _normalize_pynput_key(key)
        if not norm:
            return

        with self._lock:
            if self._capturing_hotkey:
                modifiers = {"ctrl", "shift", "alt", "cmd"}
                self._pressed_keys.add(norm)
                if norm not in modifiers:
                    combo = format_hotkey_display("+".join(self._pressed_keys))
                    self._capturing_hotkey = False
                    self._pressed_keys.clear()
                    hud_bridge.hotkey_captured.emit(combo)
                return

            if self._suspended:
                return

            if norm == "esc" and is_command_mode_active():
                exit_command_mode("escape")

            self._pressed_keys.add(norm)
            target_combo = self._parse_configured_hotkey()
            if not target_combo:
                return

            if target_combo.issubset(self._pressed_keys) and not self._hotkey_active:
                self._hotkey_active = True
                self._dispatch_trigger_press()

    def _on_key_release(self, key) -> None:
        norm = _normalize_pynput_key(key)
        if not norm:
            return

        with self._lock:
            self._pressed_keys.discard(norm)
            if self._capturing_hotkey or self._suspended:
                return
            target_combo = self._parse_configured_hotkey()
            if self._hotkey_active and not target_combo.issubset(self._pressed_keys):
                self._hotkey_active = False
                self._dispatch_trigger_release()

    def _read_xinput_pressed_buttons(self) -> set[str]:
        pressed: set[str] = set()
        if self._xinput is None:
            return pressed
        state = _XINPUT_STATE()
        for user_idx in range(4):
            res = self._xinput.XInputGetState(user_idx, ctypes.byref(state))
            if res == 0:
                buttons = int(state.Gamepad.wButtons)
                for name, mask in XINPUT_BUTTON_MASKS.items():
                    if buttons & mask:
                        pressed.add(name)
                if state.Gamepad.bLeftTrigger > 128:
                    pressed.add("LT")
                if state.Gamepad.bRightTrigger > 128:
                    pressed.add("RT")
        return pressed

    def _poll_gamepad_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                pressed = self._read_xinput_pressed_buttons()
                now = time.monotonic()
                with self._lock:
                    if self._capturing_gamepad:
                        if now >= self._gamepad_capture_deadline:
                            chosen = format_gamepad_display("+".join(sorted(self._gamepad_capture_peak)))
                            self._capturing_gamepad = False
                            self._gamepad_capture_peak.clear()
                            self._gamepad_capture_started_press = False
                            hud_bridge.gamepad_captured.emit(chosen)
                        elif pressed:
                            if not self._gamepad_capture_started_press:
                                self._gamepad_capture_started_press = True
                                self._gamepad_capture_settle_at = now + 0.25
                            self._gamepad_capture_peak.update(pressed)
                            if len(self._gamepad_capture_peak) >= 2 and now >= self._gamepad_capture_settle_at:
                                chosen = format_gamepad_display("+".join(sorted(self._gamepad_capture_peak)))
                                self._capturing_gamepad = False
                                self._gamepad_capture_peak.clear()
                                self._gamepad_capture_started_press = False
                                hud_bridge.gamepad_captured.emit(chosen)
                        elif self._gamepad_capture_started_press and (
                            not pressed or now >= self._gamepad_capture_settle_at
                        ):
                            chosen = format_gamepad_display("+".join(sorted(self._gamepad_capture_peak)))
                            self._capturing_gamepad = False
                            self._gamepad_capture_peak.clear()
                            self._gamepad_capture_started_press = False
                            hud_bridge.gamepad_captured.emit(chosen)
                        time.sleep(0.016)
                        continue

                    if self._suspended:
                        time.sleep(0.03)
                        continue

                    target_combo = self._parse_configured_gamepad()
                    if target_combo:
                        is_down = target_combo.issubset(pressed)
                        if is_down and not self._gamepad_active:
                            self._gamepad_active = True
                            self._dispatch_trigger_press()
                        elif not is_down and self._gamepad_active:
                            self._gamepad_active = False
                            self._dispatch_trigger_release()
            except Exception:
                pass
            time.sleep(0.016)

    @staticmethod
    def _dispatch_trigger_press() -> None:
        if bool(get_config("IS_MUTED", False)):
            log_msg("", level="WARN", i18n_key="err_muted")
            return
        mode = str(get_config("RECORD_MODE", "hold")).lower()
        if mode == "toggle":
            declencher_action_micro("toggle")
        else:
            declencher_action_micro("start")

    @staticmethod
    def _dispatch_trigger_release() -> None:
        mode = str(get_config("RECORD_MODE", "hold")).lower()
        if mode == "hold":
            declencher_action_micro("stop")
