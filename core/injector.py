from __future__ import annotations

import ctypes
import sys
import threading
import time

from config import get_config, log_msg

try:
    import pyperclip
except Exception:
    pyperclip = None  # type: ignore[assignment]

try:
    from pynput.keyboard import Controller as KeyController, Key
except Exception:
    KeyController = None  # type: ignore[assignment]
    Key = None  # type: ignore[assignment]

_keyboard = KeyController() if KeyController is not None else None
_inject_lock = threading.Lock()

# Constantes Win32 SendInput
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_V = 0x56


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("union", _INPUT_UNION),
    ]


def _wait_for_modifiers_released(timeout_sec: float = 0.45) -> None:
    """Attend le relâchement physique d'Alt/Ctrl/Shift/Win (évite les KeyTips jaunes dans Word)."""
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        deadline = time.monotonic() + timeout_sec
        mod_vks = (VK_MENU, VK_CONTROL, VK_SHIFT, VK_LWIN, VK_RWIN)
        while time.monotonic() < deadline:
            if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in mod_vks):
                return
            time.sleep(0.012)
    except Exception:
        pass


def _win32_send_vk_combo(modifier_vk: int, key_vk: int) -> None:
    inputs = (_INPUT * 4)()
    inputs[0].type = INPUT_KEYBOARD
    inputs[0].union.ki = _KEYBDINPUT(modifier_vk, 0, 0, 0, 0)
    inputs[1].type = INPUT_KEYBOARD
    inputs[1].union.ki = _KEYBDINPUT(key_vk, 0, 0, 0, 0)
    inputs[2].type = INPUT_KEYBOARD
    inputs[2].union.ki = _KEYBDINPUT(key_vk, 0, KEYEVENTF_KEYUP, 0, 0)
    inputs[3].type = INPUT_KEYBOARD
    inputs[3].union.ki = _KEYBDINPUT(modifier_vk, 0, KEYEVENTF_KEYUP, 0, 0)
    ctypes.windll.user32.SendInput(4, ctypes.byref(inputs), ctypes.sizeof(_INPUT))


def _win32_send_vk_tap(vk: int) -> None:
    inputs = (_INPUT * 2)()
    inputs[0].type = INPUT_KEYBOARD
    inputs[0].union.ki = _KEYBDINPUT(vk, 0, 0, 0, 0)
    inputs[1].type = INPUT_KEYBOARD
    inputs[1].union.ki = _KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0)
    ctypes.windll.user32.SendInput(2, ctypes.byref(inputs), ctypes.sizeof(_INPUT))


def _win32_send_unicode_text(text: str) -> None:
    utf16 = text.encode("utf-16-le")
    code_units = [int.from_bytes(utf16[i : i + 2], "little") for i in range(0, len(utf16), 2)]
    if not code_units:
        return
    arr = (_INPUT * (len(code_units) * 2))()
    idx = 0
    for unit in code_units:
        arr[idx].type = INPUT_KEYBOARD
        arr[idx].union.ki = _KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0)
        idx += 1
        arr[idx].type = INPUT_KEYBOARD
        arr[idx].union.ki = _KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)
        idx += 1
    ctypes.windll.user32.SendInput(len(arr), ctypes.byref(arr), ctypes.sizeof(_INPUT))


def send_enter_key() -> None:
    """Envoie la touche Entrée proprement via Win32 SendInput (ou pynput hors Windows)."""
    with _inject_lock:
        if sys.platform == "win32":
            _wait_for_modifiers_released(0.25)
            _win32_send_vk_tap(VK_RETURN)
        elif _keyboard is not None and Key is not None:
            _keyboard.press(Key.enter)
            _keyboard.release(Key.enter)


def inject_text(
    text: str,
    auto_enter: bool | None = None,
    method: str | None = None,
    trailing_space: bool = False,
) -> bool:
    """Injecte le texte de manière sérialisée et fiable via Win32 SendInput sans bloquer sur UIA."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False

    payload = f"{cleaned} " if trailing_space else cleaned
    use_auto_enter = bool(get_config("AUTO_ENTER", False) if auto_enter is None else auto_enter)
    inj_method = str(method or get_config("INJECTION_METHOD", "clipboard_paste"))

    with _inject_lock:
        try:
            if sys.platform == "win32":
                _wait_for_modifiers_released(0.45)

                if inj_method == "type_text" or pyperclip is None:
                    _win32_send_unicode_text(payload)
                else:
                    previous_clip: str | None = None
                    try:
                        previous_clip = pyperclip.paste()
                    except Exception:
                        previous_clip = None

                    pyperclip.copy(payload)
                    time.sleep(0.035)
                    _win32_send_vk_combo(VK_CONTROL, VK_V)
                    # Laisser le temps à Word / Electron de lire WM_PASTE avant de restaurer
                    time.sleep(0.26)

                    if previous_clip is not None:
                        try:
                            pyperclip.copy(previous_clip)
                        except Exception:
                            pass

                if use_auto_enter:
                    time.sleep(0.04)
                    _win32_send_vk_tap(VK_RETURN)
                return True

            if _keyboard is None or Key is None:
                log_msg("Contrôleur clavier pynput indisponible.", level="ERROR")
                return False

            if inj_method == "type_text" or pyperclip is None:
                _keyboard.type(payload)
            else:
                previous_clip = None
                try:
                    previous_clip = pyperclip.paste()
                except Exception:
                    previous_clip = None
                pyperclip.copy(payload)
                time.sleep(0.03)
                with _keyboard.pressed(Key.ctrl):
                    _keyboard.press("v")
                    _keyboard.release("v")
                time.sleep(0.20)
                if previous_clip is not None:
                    try:
                        pyperclip.copy(previous_clip)
                    except Exception:
                        pass

            if use_auto_enter:
                time.sleep(0.04)
                _keyboard.press(Key.enter)
                _keyboard.release(Key.enter)
            return True
        except Exception as exc:
            log_msg(f"Erreur injection texte: {exc}", level="ERROR")
            return False
