from __future__ import annotations

import base64
import colorsys
import importlib
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
from core import api, audio, byok_speech, command_mode, groq_speech, inputs, security, text_processing
from ui.dock_geometry import (
    ALLOWED_DOCK_EDGES,
    RectSpec,
    compute_drawer_and_tab_rects,
    compute_drawer_size,
    compute_snap_result,
    compute_tab_size,
    compute_taskbar_thickness,
)


class _BridgeCallbackProxy:
    """Enveloppe appelable stable permettant de déconnecter un slot PyQt6."""

    def __init__(self, callback) -> None:
        self.callback = callback

    def __call__(self, *args, **kwargs):
        return self.callback(*args, **kwargs)


class _BridgeSignalSpy:
    """Relais isolant les connexions d'un test sur un pyqtBoundSignal réel."""

    def __init__(self, original) -> None:
        self._original = original
        self._wrappers: list[_BridgeCallbackProxy] = []

    def connect(self, callback) -> None:
        wrapper = _BridgeCallbackProxy(callback)
        self._original.connect(wrapper)
        self._wrappers.append(wrapper)

    def disconnect(self, callback=None) -> None:
        if callback is None:
            self.close()
            return
        for wrapper in list(self._wrappers):
            if wrapper.callback == callback:
                self._original.disconnect(wrapper)
                self._wrappers.remove(wrapper)
                return
        self._original.disconnect(callback)

    def emit(self, *args, **kwargs):
        return self._original.emit(*args, **kwargs)

    def close(self) -> None:
        for wrapper in self._wrappers:
            try:
                self._original.disconnect(wrapper)
            except TypeError:
                pass
        self._wrappers.clear()


def _snapshot_bridge_signals(signal_names) -> list:
    """Capture les signaux hud_bridge avant un test (repli _DummySignal ou PyQt6 réel)."""
    bridge = config.hud_bridge
    saved = []
    for name in signal_names:
        signal = getattr(bridge, name)
        callbacks = getattr(signal, "_callbacks", None)
        if isinstance(callbacks, list):
            saved.append((name, None, signal, list(callbacks), False, None))
        else:
            had_attr = name in vars(bridge)
            previous_attr = vars(bridge).get(name)
            spy = _BridgeSignalSpy(signal)
            setattr(bridge, name, spy)
            saved.append((name, spy, signal, None, had_attr, previous_attr))
    return saved


def _restore_bridge_signals(saved) -> None:
    """Restaure les signaux hud_bridge après un test, sans accès à _callbacks sur PyQt6."""
    bridge = config.hud_bridge
    for name, spy, signal, callbacks, had_attr, previous_attr in saved:
        if spy is None:
            signal._callbacks = callbacks
        else:
            spy.close()
            if had_attr:
                setattr(bridge, name, previous_attr)
            elif name in vars(bridge):
                delattr(bridge, name)


class ConfigAndMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._cfg_file = Path(self._tmpdir.name) / "config.json"
        self._orig_cfg_path = config.CONFIG_PATH
        config.CONFIG_PATH = self._cfg_file
        config.reset_config(save=True, notify=False)

    def tearDown(self) -> None:
        config.CONFIG_PATH = self._orig_cfg_path
        config.reset_config(save=False, notify=False)
        self._tmpdir.cleanup()

    def test_load_update_and_reset(self) -> None:
        loaded = config.load_config(self._cfg_file)
        self.assertEqual(loaded["HOTKEY"], "f8")
        self.assertEqual(loaded["DOCK_EDGE"], "top")
        self.assertEqual(loaded["SPEECH_ENGINE"], "gemini")
        self.assertEqual(loaded["GEMINI_MODEL"], "gemini-flash-lite-latest")
        self.assertEqual(loaded["BYOK_INPUT_MODE"], "text")
        self.assertEqual(loaded["KEY_STORAGE"], "dpapi")
        self.assertEqual(loaded["LLM_STYLE"], "standard")

        config.update_config({"TARGET_LANG": "ja", "UI_LANG": "en"}, save=True, notify=False)
        self.assertEqual(config.get_config("TARGET_LANG"), "ja")
        self.assertEqual(config.get_msg("edge_top"), "Top")
        self.assertEqual(config.get_msg("tab_dict_mod"), "Dictionary & Moderation")
        self.assertEqual(config.get_msg("tab_appearance"), "Appearance")

        reset = config.reset_config(save=True, notify=False)
        self.assertEqual(reset["TARGET_LANG"], "en")
        self.assertEqual(config.get_msg("edge_top"), "Haut")
        self.assertEqual(config.get_msg("tab_dict_mod"), "Dictionnaire & Modération")

    def test_target_language_lookup_and_custom_languages(self) -> None:
        info = config.get_target_language_info("es")
        self.assertEqual(info["flag"], "es")
        self.assertEqual(info["fr"], "Espagnol")

        uk_info = config.get_target_language_info("uk")
        self.assertEqual(uk_info["flag"], "ua")

        us_info = config.get_target_language_info("en-us")
        self.assertEqual(us_info["flag"], "us")

        added_sv = config.add_custom_language("SV")
        self.assertIsNotNone(added_sv)
        self.assertEqual(added_sv["code"], "sv")
        self.assertEqual(added_sv["flag"], "se")

        codes = {lang["code"] for lang in config.get_all_target_languages()}
        self.assertIn("uk", codes)
        self.assertIn("en-us", codes)
        self.assertIn("sv", codes)

    def test_legacy_azure_detection_and_migration(self) -> None:
        legacy_payload = {
            "SPEECH_ENGINE": "azure",
            "AZURE_SPEECH_KEY": "old-az-secret",
            "AZURE_SPEECH_REGION": "francecentral",
            "AZURE_SOURCE_LANG": "fr-FR",
            "AZURE_SILENCE_TIMEOUT_MS": 1500,
            "HOTKEY": "f9",
            "TARGET_LANG": "de",
        }
        self._cfg_file.write_text(json.dumps(legacy_payload), encoding="utf-8")

        loaded = config.load_config(self._cfg_file)
        self.assertEqual(loaded["HOTKEY"], "f9")
        self.assertEqual(loaded["TARGET_LANG"], "de")
        self.assertNotIn("AZURE_SPEECH_KEY", loaded)

        pending = config.detect_legacy_azure_config()
        self.assertIsNotNone(pending)
        self.assertTrue(pending["detected"])
        self.assertTrue(pending["had_azure_key"])

        migrated = config.migrate_legacy_azure_config("groq", self._cfg_file)
        self.assertEqual(migrated["SPEECH_ENGINE"], "groq")
        self.assertIsNone(config.detect_legacy_azure_config())

        on_disk = json.loads(self._cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["SPEECH_ENGINE"], "groq")
        for key in config.LEGACY_AZURE_KEYS:
            self.assertNotIn(key, on_disk)

    def test_groq_model_ids_migrate_on_load(self) -> None:
        cases = (
            ("qwen-3.8-27b", "qwen/qwen3.8-27b"),
            ("gpt-oss-120b", "openai/gpt-oss-120b"),
            ("gpt-oss-20b", "openai/gpt-oss-20b"),
            ("llama-3.3-70b-versatile", "qwen/qwen3.8-27b"),
        )
        for legacy, expected in cases:
            with self.subTest(legacy=legacy):
                self._cfg_file.write_text(
                    json.dumps({"GROQ_LLM_MODEL": legacy, "GROQ_STT_MODEL": ""}),
                    encoding="utf-8",
                )
                loaded = config.load_config(self._cfg_file)
                self.assertEqual(loaded["GROQ_LLM_MODEL"], expected)
                self.assertEqual(loaded["GROQ_STT_MODEL"], config.DEFAULT_GROQ_STT_MODEL)
                on_disk = json.loads(self._cfg_file.read_text(encoding="utf-8"))
                self.assertEqual(on_disk["GROQ_LLM_MODEL"], expected)
                self.assertEqual(on_disk["GROQ_STT_MODEL"], config.DEFAULT_GROQ_STT_MODEL)

    def test_bottom_edge_migrates_to_top(self) -> None:
        self._cfg_file.write_text(
            json.dumps({"DOCK_EDGE": "bottom", "HOTKEY": "f8"}),
            encoding="utf-8",
        )
        loaded = config.load_config(self._cfg_file)
        self.assertEqual(loaded["DOCK_EDGE"], "top")
        on_disk = json.loads(self._cfg_file.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["DOCK_EDGE"], "top")

        config.set_config("DOCK_EDGE", "bottom", save=True, notify=False)
        self.assertEqual(config.get_config("DOCK_EDGE"), "top")


class DockGeometryTests(unittest.TestCase):
    SCREEN = RectSpec(0, 0, 1920, 1080)

    def test_taskbar_thickness_clamped(self) -> None:
        self.assertEqual(compute_taskbar_thickness(1920, 1080, 1920, 1032), 48)
        self.assertEqual(compute_taskbar_thickness(1920, 1080, 1920, 1060), 36)
        self.assertEqual(compute_taskbar_thickness(1920, 1080, 1920, 980), 56)

    def test_dock_edge_enum_rejects_bottom(self) -> None:
        self.assertEqual(ALLOWED_DOCK_EDGES, ("top", "left", "right"))
        with self.assertRaises(ValueError):
            compute_drawer_size("bottom", False, 236, 48)
        with self.assertRaises(ValueError):
            compute_tab_size("bottom")
        with self.assertRaises(ValueError):
            compute_drawer_and_tab_rects("bottom", False, False, self.SCREEN, 236, 48, 0.5, 0, 0)

    def test_separate_drawer_and_tab_sizes(self) -> None:
        self.assertEqual(compute_drawer_size("top", False, 236, 48), (236, 48))
        self.assertEqual(compute_drawer_size("left", False, 236, 48), (48, 236))
        self.assertEqual(compute_drawer_size("left", True, 236, 48), (236, 48))

        self.assertEqual(compute_tab_size("top"), (62, 16))
        self.assertEqual(compute_tab_size("left"), (16, 62))
        self.assertEqual(compute_tab_size("right"), (16, 62))

    def test_three_edge_docking_expanded_and_retracted(self) -> None:
        drawer_t, tab_t = compute_drawer_and_tab_rects("top", False, False, self.SCREEN, 236, 48, 0.0, 0, 0)
        self.assertEqual(drawer_t.top, 0)
        self.assertEqual(drawer_t.left, 0)
        self.assertIsNotNone(tab_t)
        self.assertEqual(tab_t.top, drawer_t.bottom + 1)

        _, tab_t_ret = compute_drawer_and_tab_rects("top", True, False, self.SCREEN, 236, 48, 0.5, 0, 0)
        self.assertIsNotNone(tab_t_ret)
        self.assertEqual(tab_t_ret.top, 0)
        self.assertEqual((tab_t_ret.width, tab_t_ret.height), (62, 16))

        drawer_l, tab_l_ret = compute_drawer_and_tab_rects("left", True, False, self.SCREEN, 236, 48, 0.5, 0, 0)
        self.assertEqual((drawer_l.width, drawer_l.height), (48, 236))
        self.assertIsNotNone(tab_l_ret)
        self.assertEqual(tab_l_ret.left, 0)
        self.assertEqual((tab_l_ret.width, tab_l_ret.height), (16, 62))

        drawer_r, tab_r_ret = compute_drawer_and_tab_rects("right", True, False, self.SCREEN, 236, 48, 1.0, 0, 0)
        self.assertEqual(drawer_r.right, 1919)
        self.assertEqual(drawer_r.bottom, 1079)
        self.assertIsNotNone(tab_r_ret)
        self.assertEqual(tab_r_ret.right, 1919)

    def test_floating_clamps_to_screen_without_tab(self) -> None:
        floating, tab = compute_drawer_and_tab_rects("top", False, True, self.SCREEN, 236, 48, 0.5, 5000, -40)
        self.assertEqual(floating.right, 1919)
        self.assertEqual(floating.top, 0)
        self.assertEqual((floating.width, floating.height), (236, 48))
        self.assertIsNone(tab)

    def test_snap_detection_top_left_right_only(self) -> None:
        near_top = RectSpec(500, 10, 236, 48)
        res_top = compute_snap_result(near_top, self.SCREEN, snap_dist=36)
        self.assertEqual(res_top["HUD_MODE"], "docked_expanded")
        self.assertEqual(res_top["DOCK_EDGE"], "top")

        near_left = RectSpec(12, 420, 236, 48)
        res_left = compute_snap_result(near_left, self.SCREEN, snap_dist=36)
        self.assertEqual(res_left["HUD_MODE"], "docked_expanded")
        self.assertEqual(res_left["DOCK_EDGE"], "left")

        near_right = RectSpec(1920 - 236 - 10, 300, 236, 48)
        res_right = compute_snap_result(near_right, self.SCREEN, snap_dist=36)
        self.assertEqual(res_right["HUD_MODE"], "docked_expanded")
        self.assertEqual(res_right["DOCK_EDGE"], "right")

        center = RectSpec(700, 400, 236, 48)
        res_float = compute_snap_result(center, self.SCREEN, snap_dist=36)
        self.assertEqual(res_float["HUD_MODE"], "floating")
        self.assertEqual(res_float["HUD_FLOAT_X"], 700)

    def test_bottom_snap_zone_ignored(self) -> None:
        near_bottom = RectSpec(500, 1080 - 48 - 6, 236, 48)
        res = compute_snap_result(near_bottom, self.SCREEN, snap_dist=36)
        self.assertEqual(res["HUD_MODE"], "floating")
        self.assertNotEqual(res.get("DOCK_EDGE"), "bottom")


class AudioTests(unittest.TestCase):
    def test_wasapi_only_deduplication(self) -> None:
        hostapis = [
            {"name": "MME"},
            {"name": "Windows DirectSound"},
            {"name": "Windows WASAPI"},
        ]
        devices = [
            {"name": "Micro Casque USB", "max_input_channels": 2, "hostapi": 0, "default_samplerate": 44100},
            {"name": "Micro Casque USB", "max_input_channels": 2, "hostapi": 1, "default_samplerate": 44100},
            {"name": "Micro Casque USB", "max_input_channels": 2, "hostapi": 2, "default_samplerate": 48000},
            {"name": "Microphone Studio", "max_input_channels": 1, "hostapi": 2, "default_samplerate": 48000},
            {"name": "Casque Haut-Parleurs", "max_input_channels": 0, "hostapi": 2, "default_samplerate": 48000},
        ]
        filtered = audio.filter_wasapi_input_devices(devices, hostapis)
        self.assertEqual(len(filtered), 2)
        self.assertEqual([d["index"] for d in filtered], [2, 3])
        self.assertEqual([d["name"] for d in filtered], ["Micro Casque USB", "Microphone Studio"])

    def test_fft_bands_shape_and_bounds(self) -> None:
        if audio.np is None:
            bands = audio.compute_fft_bands(None, 16000)  # type: ignore[arg-type]
            self.assertEqual(len(bands), audio.SPECTRUM_BAND_COUNT)
            self.assertTrue(all(v == 0.0 for v in bands))
        else:
            t = audio.np.linspace(0.0, 0.05, 800, endpoint=False, dtype=audio.np.float32)
            tone = 0.5 * audio.np.sin(2.0 * audio.np.pi * 440.0 * t)
            bands = audio.compute_fft_bands(tone, 16000)
            self.assertEqual(len(bands), audio.SPECTRUM_BAND_COUNT)
            self.assertTrue(all(0.0 <= b <= 1.0 for b in bands))
            self.assertGreater(max(bands), 0.1)


class AcrylicTests(unittest.TestCase):
    def test_acrylic_tint_alpha_below_threshold(self) -> None:
        acrylic_src = (PROJECT_ROOT / "ui" / "acrylic.py").read_text(encoding="utf-8")
        self.assertNotIn("if hr == 0:\n            return True", acrylic_src)
        self.assertIn("SetWindowCompositionAttribute", acrylic_src)

        class _FakeColor:
            def __init__(self, *args) -> None:
                if len(args) == 4:
                    self._r, self._g, self._b, self._a = (int(v) for v in args)
                elif len(args) == 3:
                    self._r, self._g, self._b = (int(v) for v in args)
                    self._a = 255
                else:
                    self._r = self._g = self._b = 0
                    self._a = 255

            def red(self) -> int:
                return self._r

            def green(self) -> int:
                return self._g

            def blue(self) -> int:
                return self._b

            def alpha(self) -> int:
                return self._a

        class _FakeRect:
            def __init__(self, w: int = 236, h: int = 48) -> None:
                self._w = w
                self._h = h

            def adjusted(self, *_a):
                return self

            def width(self) -> int:
                return self._w

            def height(self) -> int:
                return self._h

        class _FakePainter:
            def __init__(self) -> None:
                self.fill_colors: list[_FakeColor] = []

            def save(self) -> None:
                pass

            def restore(self) -> None:
                pass

            def setCompositionMode(self, *_a) -> None:
                pass

            def fillRect(self, _rect, color) -> None:
                self.fill_colors.append(color)

            def setPen(self, *_a) -> None:
                pass

            def setBrush(self, *_a) -> None:
                pass

            def drawRect(self, *_a) -> None:
                pass

        qt_core = types.ModuleType("PyQt6.QtCore")
        qt_core.QRectF = _FakeRect  # type: ignore[attr-defined]
        qt_core.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
            BrushStyle=types.SimpleNamespace(NoBrush=0),
            AspectRatioMode=types.SimpleNamespace(KeepAspectRatioByExpanding=1),
            TransformationMode=types.SimpleNamespace(SmoothTransformation=1),
        )
        qt_gui = types.ModuleType("PyQt6.QtGui")
        qt_gui.QColor = _FakeColor  # type: ignore[attr-defined]
        qt_gui.QPainter = type(  # type: ignore[attr-defined]
            "QPainter",
            (),
            {"CompositionMode": types.SimpleNamespace(CompositionMode_Source=0, CompositionMode_SourceOver=1)},
        )
        qt_gui.QPen = lambda *a, **kw: None  # type: ignore[attr-defined]
        qt_gui.QPixmap = object  # type: ignore[attr-defined]

        pyqt6_pkg = types.ModuleType("PyQt6")
        pyqt6_pkg.QtCore = qt_core  # type: ignore[attr-defined]
        pyqt6_pkg.QtGui = qt_gui  # type: ignore[attr-defined]

        fake_mods = {
            "PyQt6": pyqt6_pkg,
            "PyQt6.QtCore": qt_core,
            "PyQt6.QtGui": qt_gui,
        }
        with mock.patch.dict(sys.modules, fake_mods):
            sys.modules.pop("ui.acrylic", None)
            try:
                acrylic_mod = importlib.import_module("ui.acrylic")
                accent = _FakeColor(34, 211, 238, 255)
                alpha_072 = acrylic_mod.compute_acrylic_tint_alpha(0.72)
                self.assertGreaterEqual(alpha_072, 70)
                self.assertLessEqual(alpha_072, 200)

                for op in (0.50, 0.60, 0.72, 0.85, 0.95):
                    for etat in ("repos", "ecoute", "transcription", "erreur"):
                        painter = _FakePainter()
                        acrylic_mod.paint_acrylic_backdrop(
                            painter=painter,
                            rect=_FakeRect(),
                            acrylic_opacity=op,
                            accent=accent,
                            etat=etat,
                            is_muted=False,
                        )
                        # fill_colors[0] est le clear (0,0,0,0), fill_colors[1] est le tint principal
                        self.assertGreaterEqual(len(painter.fill_colors), 2)
                        tint_alpha = painter.fill_colors[1].alpha()
                        self.assertLessEqual(
                            tint_alpha,
                            250,
                            f"tint_alpha={tint_alpha} > 250 pour opacity={op}, etat={etat}",
                        )

                # Découplage DWM (alpha bas) + courbes non-linéaires tint & image de fond
                dwm_low = acrylic_mod.compute_dwm_gradient_alpha(0.10)
                dwm_72 = acrylic_mod.compute_dwm_gradient_alpha(0.72)
                dwm_95 = acrylic_mod.compute_dwm_gradient_alpha(0.95)
                self.assertGreaterEqual(dwm_low, 0)
                self.assertLessEqual(dwm_95, 0x30)
                self.assertLess(dwm_low, dwm_72)
                self.assertLess(dwm_72, dwm_95)

                self.assertLess(acrylic_mod.compute_acrylic_tint_alpha(0.10), 25)
                # Non-régression : progression linéaire du voile Qt et alpha DWM bas borné.
                self.assertEqual(acrylic_mod.compute_acrylic_tint_alpha(0.10), 12)
                self.assertEqual(acrylic_mod.compute_acrylic_tint_alpha(0.51), 123)
                self.assertEqual(acrylic_mod.compute_acrylic_tint_alpha(0.95), 242)
                self.assertEqual(acrylic_mod.compute_dwm_gradient_alpha(0.10), 1)
                self.assertEqual(acrylic_mod.compute_dwm_gradient_alpha(0.95), 10)

                # Non-régression : SWCA Acrylic doit utiliser AccentFlags=0. Le flag 2
                # (états non Acrylic) ajoute sur Windows 11 une couche sombre quasi opaque
                # qui écrase le voile Qt à faible opacité (10 %).
                self.assertNotIn("_ACCENT_POLICY(4, 2", acrylic_src)
                for op in (0.10, 0.51, 0.72, 0.95):
                    policy = acrylic_mod._build_accent_policy(op)
                    self.assertEqual(policy.AccentState, 4)
                    self.assertEqual(policy.AccentFlags, 0)
                    self.assertEqual(policy.AnimationId, 0)
                    self.assertEqual(
                        policy.GradientColor, acrylic_mod._build_dwm_gradient_abgr(op)
                    )

                self.assertLess(acrylic_mod.compute_bg_image_opacity(0.35), 0.35)
                self.assertLess(
                    acrylic_mod.compute_bg_image_opacity(0.10),
                    acrylic_mod.compute_bg_image_opacity(0.85),
                )
            finally:
                sys.modules.pop("ui.acrylic", None)


class SecurityDpapiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._cfg_file = Path(self._tmpdir.name) / "config.json"
        self._orig_cfg_path = config.CONFIG_PATH
        config.CONFIG_PATH = self._cfg_file
        config.reset_config(save=True, notify=False)

    def tearDown(self) -> None:
        config.CONFIG_PATH = self._orig_cfg_path
        config.reset_config(save=False, notify=False)
        self._tmpdir.cleanup()

    def test_dpapi_inline_prefix_roundtrip_and_silent_reencrypt(self) -> None:
        def _fake_protect(raw_bytes: bytes) -> bytes:
            return b"ENC:" + raw_bytes

        def _fake_unprotect(cipher_bytes: bytes) -> bytes:
            self.assertTrue(cipher_bytes.startswith(b"ENC:"))
            return cipher_bytes[4:]

        with (
            mock.patch.object(security, "is_dpapi_available", return_value=True),
            mock.patch.object(config, "is_dpapi_available", return_value=True),
            mock.patch.object(security, "_dpapi_protect", side_effect=_fake_protect),
            mock.patch.object(security, "_dpapi_unprotect", side_effect=_fake_unprotect),
        ):
            # 1) Plaintext clé initiale -> rechiffrement silencieux au premier load_config
            self._cfg_file.write_text(
                json.dumps({"KEY_STORAGE": "dpapi", "GEMINI_API_KEY": "AIza-secret-123"}),
                encoding="utf-8",
            )
            loaded = config.load_config(self._cfg_file)
            self.assertEqual(loaded["GEMINI_API_KEY"], "AIza-secret-123")

            on_disk = json.loads(self._cfg_file.read_text(encoding="utf-8"))
            self.assertTrue(str(on_disk["GEMINI_API_KEY"]).startswith("dpapi:"))

            # 2) Rechargement depuis dpapi:... -> déchiffré en mémoire uniquement
            reloaded = config.load_config(self._cfg_file)
            self.assertEqual(reloaded["GEMINI_API_KEY"], "AIza-secret-123")

            # 3) Mode plain -> stocké tel quel sans préfixe
            config.set_config("KEY_STORAGE", "plain", save=True, notify=False)
            disk_plain = json.loads(self._cfg_file.read_text(encoding="utf-8"))
            self.assertEqual(disk_plain["GEMINI_API_KEY"], "AIza-secret-123")

    def test_log_redacts_api_keys(self) -> None:
        config.set_config("GEMINI_API_KEY", "AIzaSecretXYZ987654", save=False, notify=False)
        redacted = security.redact_secrets_in_text(
            "Erreur avec AIzaSecretXYZ987654 sur endpoint",
            ["AIzaSecretXYZ987654"],
        )
        self.assertNotIn("AIzaSecretXYZ987654", redacted)


class TextProcessingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._cfg_file = Path(self._tmpdir.name) / "config.json"
        self._orig_cfg_path = config.CONFIG_PATH
        config.CONFIG_PATH = self._cfg_file
        config.reset_config(save=True, notify=False)

    def tearDown(self) -> None:
        config.CONFIG_PATH = self._orig_cfg_path
        config.reset_config(save=False, notify=False)
        self._tmpdir.cleanup()

    def test_build_translation_system_prompt_styles_and_no_llm_moderation(self) -> None:
        p_formal = text_processing.build_translation_system_prompt(
            target_lang="en",
            style="formal",
            punctuation_cleanup="prompt_and_strip",
        )
        self.assertIn("Formal", p_formal)
        self.assertNotIn("neutral, non-offensive equivalents", p_formal)
        self.assertNotIn("[BLOCKED]", p_formal)
        self.assertIn("Output ONLY the raw translated", p_formal)

        p_casual = text_processing.build_translation_system_prompt(
            target_lang="fr",
            style="casual",
        )
        self.assertIn("Gaming", p_casual)
        self.assertNotIn("[BLOCKED]", p_casual)

        p_custom = text_processing.build_translation_system_prompt(
            target_lang="en",
            style="custom",
            custom_prompt="Speak like a space marine",
        )
        self.assertIn("Custom instruction: Speak like a space marine", p_custom)

        p_custom_empty = text_processing.build_translation_system_prompt(
            target_lang="en",
            style="custom",
            custom_prompt="   ",
        )
        self.assertIn("Register: Standard", p_custom_empty)

    def test_strip_short_segment_punctuation(self) -> None:
        fn = text_processing.strip_short_segment_punctuation
        self.assertEqual(fn("Salut l'équipe.", mode="prompt_and_strip"), "Salut l'équipe")
        self.assertEqual(fn("Ça va ?", mode="prompt_and_strip"), "Ça va ?")
        self.assertEqual(fn("Attention !", mode="prompt_and_strip"), "Attention !")
        self.assertEqual(fn("Attends...", mode="prompt_and_strip"), "Attends...")
        self.assertEqual(
            fn("Je pense. que c'est une bonne idée.", mode="prompt_and_strip"),
            "Je pense que c'est une bonne idée",
        )
        long_sentence = "Ceci est une phrase complète contenant largement plus de huit mots."
        self.assertEqual(fn(long_sentence, mode="prompt_and_strip"), long_sentence)
        self.assertEqual(fn("Salut.", mode="prompt_only"), "Salut.")
        self.assertEqual(fn("Salut.", mode="off"), "Salut.")

    def test_personal_dictionary_crud_and_apply(self) -> None:
        dict_path = Path(self._tmpdir.name) / "dictionary_personal.json"
        text_processing.save_personal_dictionary(
            [{"wrong": "Cohen", "correct": "Qwen", "case_sensitive": False}],
            path=dict_path,
        )
        added = text_processing.add_personal_dictionary_entry("Grock", "Groq", path=dict_path)
        self.assertTrue(added)

        applied = text_processing.apply_personal_dictionary(
            "cohen et grock fonctionnent bien",
            path=dict_path,
        )
        self.assertEqual(applied, "Qwen et Groq fonctionnent bien")

    def test_local_moderation_mask_replace_block(self) -> None:
        flt_path = Path(self._tmpdir.name) / "filters.json"
        data = {
            "version": 1,
            "categories": {
                "insults": [{"pattern": "idiot", "is_regex": False, "replacement": "maladroit"}],
                "sexual": [],
                "racial": [],
            },
        }
        text_processing.save_filters(data, path=flt_path)

        out_mask, blk_mask = text_processing.apply_local_moderation(
            "Quel idiot ce bot", enabled=True, mode="mask", path=flt_path
        )
        self.assertFalse(blk_mask)
        self.assertEqual(out_mask, "Quel *** ce bot")

        out_rep, blk_rep = text_processing.apply_local_moderation(
            "Quel idiot ce bot", enabled=True, mode="replace", path=flt_path
        )
        self.assertFalse(blk_rep)
        self.assertEqual(out_rep, "Quel maladroit ce bot")

        out_blk, is_blk = text_processing.apply_local_moderation(
            "Quel idiot ce bot", enabled=True, mode="block", path=flt_path
        )
        self.assertTrue(is_blk)
        self.assertEqual(out_blk, "")

    def test_moderation_variant_detection_and_appdata_separation(self) -> None:
        # 1) Le fichier filters.json du dépôt ne contient aucun mot grossier en dur
        repo_filters = json.loads((PROJECT_ROOT / "filters.json").read_text(encoding="utf-8"))
        self.assertEqual(text_processing.flatten_filter_rules(repo_filters), [])

        # 2) Séparation AppData base EN (lecture seule) vs règles utilisateur
        base_file = Path(self._tmpdir.name) / "moderation_base_en.json"
        user_file = Path(self._tmpdir.name) / "filters_user.json"

        # Sans base téléchargée -> repli minimal actif
        with mock.patch.object(text_processing, "get_moderation_base_path", return_value=base_file):
            terms, has_file = text_processing.load_moderation_base_terms()
            self.assertFalse(has_file)
            self.assertEqual(terms, list(text_processing.MINIMAL_OFFLINE_FALLBACK_TERMS))

        # Téléchargement simulé -> écriture read-only dans %APPDATA%
        fake_resp = types.SimpleNamespace(status_code=200, text="fuck\nshit\nasshole\n")
        with mock.patch.object(
            text_processing, "requests", types.SimpleNamespace(get=mock.MagicMock(return_value=fake_resp))
        ):
            ok, count, _msg = text_processing.download_moderation_base(base_path=base_file)
            self.assertTrue(ok)
            self.assertEqual(count, 3)

        # Règles utilisateur distinctes + détection de variantes locales (leetspeak, répétitions, séparateurs)
        text_processing.save_filters(
            {
                "version": 1,
                "categories": {
                    "insults": [{"pattern": "abruti", "is_regex": False, "replacement": "***"}],
                    "sexual": [],
                    "racial": [],
                },
            },
            path=user_file,
        )
        with (
            mock.patch.object(text_processing, "get_moderation_base_path", return_value=base_file),
            mock.patch.object(text_processing, "resolve_user_filters_path", return_value=user_file),
        ):
            out, blocked = text_processing.apply_local_moderation(
                "What the f@ck and sh1t and fuuuuck and f.u.c.k abrutiiii!",
                enabled=True,
                mode="mask",
            )
            self.assertFalse(blocked)
            self.assertNotIn("f@ck", out.lower())
            self.assertNotIn("sh1t", out.lower())
            self.assertNotIn("fuuuuck", out.lower())
            self.assertNotIn("f.u.c.k", out.lower())
            self.assertNotIn("abrutiiii", out.lower())


class CommandModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._cfg_file = Path(self._tmpdir.name) / "config.json"
        self._orig_cfg_path = config.CONFIG_PATH
        config.CONFIG_PATH = self._cfg_file
        config.reset_config(save=True, notify=False)

    def tearDown(self) -> None:
        config.CONFIG_PATH = self._orig_cfg_path
        config.reset_config(save=False, notify=False)
        self._tmpdir.cleanup()

    def test_magic_phrase_normalization_and_levenshtein(self) -> None:
        self.assertTrue(command_mode.matches_magic_phrase("Evo changement de mode."))
        self.assertTrue(command_mode.matches_magic_phrase("Évo changment de mod"))
        self.assertTrue(command_mode.matches_magic_phrase("he vo changement de mode"))
        self.assertFalse(command_mode.matches_magic_phrase("Bonjour tout le monde"))

    def test_phonetic_spelling_nato_and_french(self) -> None:
        self.assertEqual(
            command_mode.parse_phonetic_spelling("Québec William Echo Nicolas"),
            "qwen",
        )
        self.assertEqual(
            command_mode.parse_phonetic_spelling("Alpha tiret Bravo point zéro un"),
            "a-b.01",
        )

    def test_command_mode_buffer_and_silent_learning(self) -> None:
        mgr = command_mode.CommandModeManager()
        try:
            mgr.enter("magic_phrase")
            self.assertTrue(mgr.is_active)

            # Dictée en mode commande -> buffer local dédié (pas d'injection)
            res_buf = mgr.process_utterance("Bonjour Cohen")
            self.assertEqual(res_buf["action"], "buffered")
            self.assertEqual(mgr.get_buffer_text(), "Bonjour Cohen")

            # Remplacement du dernier mot
            res_rep = mgr.process_utterance("remplace le dernier mot par Qwen")
            self.assertEqual(res_rep["action"], "replace_last")
            self.assertEqual(mgr.get_buffer_text(), "Bonjour Qwen")

            # Épellation en 2 temps + apprentissage silencieux
            mgr.append_to_buffer("Grock")
            res_wait = mgr.process_utterance("épelle le dernier mot")
            self.assertEqual(res_wait["action"], "awaiting_spelling")
            res_sp = mgr.process_utterance("Golf Roméo Oscar Québec")
            self.assertEqual(res_sp["action"], "spelled")
            self.assertEqual(res_sp["word"], "groq")
            self.assertEqual(mgr.get_buffer_text(), "Bonjour Qwen groq")

            dict_entries = text_processing.load_personal_dictionary()
            self.assertTrue(
                any(e["wrong"] == "Grock" and e["correct"] == "groq" for e in dict_entries)
            )

            # Volume + / -
            self.assertEqual(mgr.process_utterance("volume +")["action"], "volume_up")
            self.assertEqual(mgr.process_utterance("volume -")["action"], "volume_down")

            # Envoi + vidage buffer
            res_send = mgr.process_utterance("envoie")
            self.assertEqual(res_send["action"], "send")
            self.assertEqual(res_send["text"], "Bonjour Qwen groq")
            self.assertEqual(mgr.get_buffer_text(), "")

            # Annule
            mgr.append_to_buffer("brouillon")
            self.assertEqual(mgr.process_utterance("annule")["action"], "cancel")
            self.assertEqual(mgr.get_buffer_text(), "")

            # Sortie vocale
            res_exit = mgr.process_utterance("repasse en dictée")
            self.assertEqual(res_exit["action"], "exit_command")
            self.assertFalse(mgr.is_active)
        finally:
            mgr.stop()

    def test_command_mode_persists_without_timeout(self) -> None:
        self.assertEqual(config.DEFAULT_CONFIG["COMMAND_MODE_TIMEOUT_SEC"], 0)
        config.set_config("COMMAND_MODE_TIMEOUT_SEC", 0, save=False, notify=False)
        mgr = command_mode.CommandModeManager()
        try:
            mgr.enter("magic_phrase")
            self.assertTrue(mgr.is_active)
            self.assertIsNone(mgr._timeout_timer)
            res = mgr.process_utterance("phrase en attente")
            self.assertEqual(res["action"], "buffered")
            self.assertTrue(mgr.is_active)
            self.assertIsNone(mgr._timeout_timer)
            mgr.exit("escape")
            self.assertFalse(mgr.is_active)
        finally:
            mgr.stop()


class EnginesPipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._cfg_file = Path(self._tmpdir.name) / "config.json"
        self._orig_cfg_path = config.CONFIG_PATH
        config.CONFIG_PATH = self._cfg_file
        config.reset_config(save=True, notify=False)

    def tearDown(self) -> None:
        config.CONFIG_PATH = self._orig_cfg_path
        config.reset_config(save=False, notify=False)
        self._tmpdir.cleanup()

    def test_no_azure_or_gemma_or_local_llm(self) -> None:
        self.assertFalse((PROJECT_ROOT / "core" / "azure_speech.py").exists())
        api_src = (PROJECT_ROOT / "core" / "api.py").read_text(encoding="utf-8")
        settings_src = (PROJECT_ROOT / "ui" / "settings.py").read_text(encoding="utf-8")
        self.assertNotIn("gemma-", api_src)
        self.assertNotIn("gemma-", settings_src)
        self.assertNotIn("azure_speech", api_src)
        self.assertNotIn("AZURE_SPEECH_KEY", settings_src)

    def test_groq_pipeline_two_calls(self) -> None:
        config.update_config(
            {
                "SPEECH_ENGINE": "groq",
                "GROQ_API_KEY": "gsk_test_12345",
                "GROQ_STT_MODEL": "whisper-large-v3-turbo",
                "GROQ_LLM_MODEL": "qwen/qwen3.8-27b",
            },
            save=False,
            notify=False,
        )

        class _FakeGroqClient:
            def __init__(self, api_key: str) -> None:
                self.api_key = api_key
                self.audio = types.SimpleNamespace(
                    transcriptions=types.SimpleNamespace(
                        create=lambda **_kw: "Bonjour monde"
                    )
                )
                self.chat = types.SimpleNamespace(
                    completions=types.SimpleNamespace(
                        create=lambda **_kw: types.SimpleNamespace(
                            choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="Hello world"))]
                        )
                    )
                )

        with mock.patch.object(groq_speech, "Groq", _FakeGroqClient):
            raw_t, out_t = groq_speech.run_groq_pipeline(b"RIFFWAVE", "en")
            self.assertEqual(raw_t, "Bonjour monde")
            self.assertEqual(out_t, "Hello world")

    def test_byok_two_stage_and_audio_flag(self) -> None:
        config.update_config(
            {
                "SPEECH_ENGINE": "byok",
                "BYOK_ENDPOINT": "https://api.example.com/v1/chat/completions",
                "BYOK_KEY": "sk-byok-secret",
                "BYOK_MODEL": "deepseek-chat",
                "BYOK_INPUT_MODE": "text",
                "BYOK_AUDIO_PROVIDER": "groq",
            },
            save=False,
            notify=False,
        )

        fake_resp = types.SimpleNamespace(
            status_code=200,
            text='{"choices":[{"message":{"content":"Hi team"}}]}',
            json=lambda: {"choices": [{"message": {"content": "Hi team"}}]},
        )

        with (
            mock.patch.object(byok_speech, "transcribe_stage1_for_byok", return_value="Salut l'équipe") as st1_mock,
            mock.patch.object(byok_speech, "requests", types.SimpleNamespace(post=mock.MagicMock(return_value=fake_resp))) as req_mock,
        ):
            raw_t, out_t = byok_speech.run_byok_pipeline(b"WAV", "en")
            st1_mock.assert_called_once()
            req_mock.post.assert_called_once()
            self.assertEqual(raw_t, "Salut l'équipe")
            self.assertEqual(out_t, "Hi team")

        # Mode audio explicite
        config.set_config("BYOK_INPUT_MODE", "audio", save=False, notify=False)
        with mock.patch.object(byok_speech, "requests", types.SimpleNamespace(post=mock.MagicMock(return_value=fake_resp))) as req_audio_mock:
            _, out_a = byok_speech.run_byok_pipeline(b"WAV", "en")
            self.assertEqual(out_a, "Hi team")
            sent_json = req_audio_mock.post.call_args.kwargs["json"]
            self.assertEqual(sent_json["messages"][1]["content"][1]["type"], "input_audio")

    def test_byok_test_connection_masks_key_and_uses_max_completion_tokens(self) -> None:
        fake_ok_resp = types.SimpleNamespace(
            status_code=200,
            text='{"choices":[{"message":{"content":"ok"}}]}',
        )
        post_ok = mock.MagicMock(return_value=fake_ok_resp)
        with mock.patch.object(byok_speech, "requests", types.SimpleNamespace(post=post_ok)):
            ok, msg = byok_speech.test_byok_connection(
                "https://api.example.com/v1/chat/completions",
                "sk-super-secret-token-999",
                "gpt-5-mini",
                timeout=30,
            )
            self.assertTrue(ok)
            self.assertIn("HTTP 200", msg)
            sent_payload = post_ok.call_args.kwargs["json"]
            self.assertEqual(sent_payload.get("max_completion_tokens"), 16)
            self.assertNotIn("max_tokens", sent_payload)

        fake_err_resp = types.SimpleNamespace(
            status_code=401,
            text="Invalid token sk-super-secret-token-999",
        )
        with mock.patch.object(byok_speech, "requests", types.SimpleNamespace(post=mock.MagicMock(return_value=fake_err_resp))):
            ok, msg = byok_speech.test_byok_connection(
                "https://api.example.com/v1/chat/completions",
                "sk-super-secret-token-999",
                "deepseek-chat",
                timeout=30,
            )
            self.assertFalse(ok)
            self.assertIn("HTTP 401", msg)
            self.assertNotIn("sk-super-secret-token-999", msg)

        # Gemini / Groq connection test redaction when missing or failing
        ok_gem, msg_gem = byok_speech.test_gemini_connection("")
        self.assertFalse(ok_gem)
        self.assertTrue(len(msg_gem) > 0)

        ok_groq, msg_groq = groq_speech.test_groq_connection("")
        self.assertFalse(ok_groq)
        self.assertTrue(len(msg_groq) > 0)

    def test_pipeline_command_mode_and_magic_phrase_dispatch(self) -> None:
        config.update_config(
            {"SPEECH_ENGINE": "gemini", "GEMINI_API_KEY": "AIzaFake", "MAGIC_PHRASE_ENABLED": True},
            save=False,
            notify=False,
        )
        pipeline = api.TranslationPipeline()

        class _FakeDucker:
            def apply(self) -> None:
                pass

            def restore(self) -> None:
                pass

        with (
            mock.patch.object(api, "AudioDucker", _FakeDucker),
            mock.patch.object(pipeline, "_capture_batch_wav", return_value=b"RIFFWAV"),
            mock.patch.object(pipeline, "_execute_engine", return_value=("Evo changement de mode", "Evo changement de mode")),
            mock.patch.object(api, "inject_text") as inject_mock,
        ):
            pipeline._run_session()
            self.assertTrue(pipeline.command_mode.is_active)
            inject_mock.assert_not_called()

        # En mode commande, la dictée va dans le buffer local, puis "envoie" injecte
        with (
            mock.patch.object(api, "AudioDucker", _FakeDucker),
            mock.patch.object(pipeline, "_capture_batch_wav", return_value=b"RIFFWAV"),
            mock.patch.object(pipeline, "_transcribe_for_command_mode", return_value="Test buffer."),
            mock.patch.object(api, "inject_text") as inject_mock,
        ):
            pipeline._run_session()
            self.assertEqual(pipeline.command_mode.get_buffer_text(), "Test buffer.")
            inject_mock.assert_not_called()

        with (
            mock.patch.object(api, "AudioDucker", _FakeDucker),
            mock.patch.object(pipeline, "_capture_batch_wav", return_value=b"RIFFWAV"),
            mock.patch.object(pipeline, "_transcribe_for_command_mode", return_value="envoie"),
            mock.patch.object(api, "inject_text") as inject_mock,
        ):
            pipeline._run_session()
            inject_mock.assert_called_once_with("Test buffer")
        pipeline.command_mode.stop()


class RulesAndInputsTests(unittest.TestCase):
    def test_two_window_acrylic_architecture(self) -> None:
        hud_code = (PROJECT_ROOT / "ui" / "hud.py").read_text(encoding="utf-8")
        acrylic_code = (PROJECT_ROOT / "ui" / "acrylic.py").read_text(encoding="utf-8")
        self.assertIn("class HudDrawerWindow", hud_code)
        self.assertIn("class HudTabWindow", hud_code)
        self.assertIn("DWMWA_SYSTEMBACKDROP_TYPE", acrylic_code)
        self.assertIn("DWMWA_WINDOW_CORNER_PREFERENCE", acrylic_code)

    def test_settings_tab_positions_and_byok_button(self) -> None:
        settings_code = (PROJECT_ROOT / "ui" / "settings.py").read_text(encoding="utf-8")
        self.assertIn("HELP_TAB_INDEX = 6", settings_code)
        self.assertIn("_build_dict_mod_tab", settings_code)
        self.assertIn("btn_test_byok", settings_code)
        idx_dict = settings_code.index("_build_dict_mod_tab()")
        idx_app = settings_code.index("_build_appearance_tab()")
        self.assertLess(idx_dict, idx_app)

    def test_settings_ui_fixes_for_indicators_cursor_and_initial_size(self) -> None:
        settings_code = (PROJECT_ROOT / "ui" / "settings.py").read_text(encoding="utf-8")
        self.assertIn("def _apply_initial_size", settings_code)
        self.assertIn("max(920, self.minimumSizeHint().width())", settings_code)
        self.assertIn("def nativeEvent", settings_code)
        self.assertIn("WM_SETCURSOR", settings_code)
        self.assertNotIn("border: 4px solid {accent};", settings_code)
        radio_start = settings_code.index("QRadioButton::indicator {{")
        radio_checked = settings_code.index("QRadioButton::indicator:checked {{")
        radio_block = settings_code[radio_start:radio_checked]
        self.assertIn("width: 18px;", radio_block)
        self.assertIn("height: 18px;", radio_block)
        self.assertIn("border-radius: 4px;", radio_block)

    def test_resolve_app_icon_path_prefers_provided_asset_and_keeps_fallback(self) -> None:
        self.assertTrue((PROJECT_ROOT / "assets" / "icons" / "STTEvo+.ico").is_file())
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            assets = root / "assets"
            icons = assets / "icons"
            icons.mkdir(parents=True)
            official = icons / "STTEvo+.ico"
            official.write_bytes(b"ico")
            with mock.patch.object(config, "ASSETS_DIR", assets), mock.patch.object(config, "BASE_DIR", root):
                self.assertEqual(config.resolve_app_icon_path(), official)
                official.unlink()
                legacy = root / "icon.ico"
                legacy.write_bytes(b"legacy")
                self.assertEqual(config.resolve_app_icon_path(), legacy)

    def test_dictation_starts_without_uia_focus_blocking(self) -> None:
        config.set_config("IS_MUTED", False, save=False, notify=False)
        pipeline = api.TranslationPipeline()
        with mock.patch.object(pipeline, "_start_locked") as start_mock:
            pipeline.trigger("toggle")
            start_mock.assert_called_once()

    def test_muted_blocks_dictation_start(self) -> None:
        config.set_config("IS_MUTED", True, save=False, notify=False)
        pipeline = api.TranslationPipeline()
        with mock.patch.object(pipeline, "_start_locked") as start_mock:
            pipeline.trigger("start")
            start_mock.assert_not_called()
        config.set_config("IS_MUTED", False, save=False, notify=False)

    def test_vk_decoding_and_display_formatting(self) -> None:
        fake_ctrl = type("FakeKey", (), {"name": "ctrl_l"})()
        fake_f8 = type("FakeKey", (), {"name": "f8"})()
        fake_vk_p = type("FakeKey", (), {"vk": 80, "char": "\x10"})()
        self.assertEqual(inputs._normalize_pynput_key(fake_ctrl), "ctrl")
        self.assertEqual(inputs._normalize_pynput_key(fake_f8), "f8")
        self.assertEqual(inputs._normalize_pynput_key(fake_vk_p), "p")
        self.assertEqual(inputs.format_hotkey_display("alt+ctrl+p"), "CTRL + ALT + P")
        self.assertEqual(inputs.format_gamepad_display("lb+rb"), "LB + RB")

    def test_dynamic_accent_across_settings_help_and_dialogs(self) -> None:
        for rel in ("settings.py", "help.py", "language_dialog.py", "hud.py"):
            content = (PROJECT_ROOT / "ui" / rel).read_text(encoding="utf-8")
            self.assertIn("build_accent_tokens", content, f"Missing build_accent_tokens in {rel}")
            self.assertNotIn("#22d3ee", content, f"Hardcoded cyan #22d3ee still present in {rel}")
            self.assertNotIn("#67e8f9", content, f"Hardcoded cyan #67e8f9 still present in {rel}")

    def test_windows_accent_sync_sources(self) -> None:
        activity_code = (PROJECT_ROOT / "ui" / "activity_state.py").read_text(encoding="utf-8")
        self.assertIn("QPalette.ColorRole", activity_code)
        self.assertIn("AccentColorMenu", activity_code)
        self.assertIn("paletteChanged", activity_code)

    def test_non_rotating_radial_wave_implementation(self) -> None:
        wave_code = (PROJECT_ROOT / "ui" / "circular_wave_widget.py").read_text(encoding="utf-8")
        self.assertNotIn("sin_h", wave_code)
        self.assertIn("target_r = base_r + 0.48 * spec_field", wave_code)

    def test_no_palette_change_recursion_in_dialogs(self) -> None:
        for rel in ("language_dialog.py", "settings.py", "help.py"):
            content = (PROJECT_ROOT / "ui" / rel).read_text(encoding="utf-8")
            self.assertNotIn("QEvent.Type.PaletteChange", content, f"PaletteChange recursion risk in {rel}")

        class _FakeColor:
            def __init__(self, *args) -> None:
                if len(args) == 3:
                    r, g, b = (max(0, min(255, int(v))) for v in args)
                    self._hex = f"#{r:02x}{g:02x}{b:02x}"
                    self._valid = True
                elif len(args) == 1 and isinstance(args[0], _FakeColor):
                    self._hex = args[0]._hex
                    self._valid = args[0]._valid
                elif len(args) == 1 and isinstance(args[0], str) and args[0].startswith("#") and len(args[0]) == 7:
                    self._hex = args[0].lower()
                    self._valid = True
                elif not args:
                    self._hex = "#22d3ee"
                    self._valid = True
                else:
                    self._hex = "#000000"
                    self._valid = False

            def isValid(self) -> bool:
                return self._valid

            def name(self) -> str:
                return self._hex

            def red(self) -> int:
                return int(self._hex[1:3], 16)

            def green(self) -> int:
                return int(self._hex[3:5], 16)

            def blue(self) -> int:
                return int(self._hex[5:7], 16)

            def redF(self) -> float:
                return self.red() / 255.0

            def greenF(self) -> float:
                return self.green() / 255.0

            def blueF(self) -> float:
                return self.blue() / 255.0

            def lightness(self) -> int:
                return int((self.red() + self.green() + self.blue()) / 3)

        class _FakeEventType:
            PaletteChange = 39
            ApplicationPaletteChange = 38
            ThemeChange = 210

        class _FakeEvent:
            Type = _FakeEventType

            def __init__(self, t: int) -> None:
                self._t = t

            def type(self) -> int:
                return self._t

        class _FakeSignal:
            def connect(self, *_a, **_kw) -> None:
                pass

            def emit(self, *_a, **_kw) -> None:
                pass

        class _FakeWidget:
            def __init__(self, *_a, **_kw) -> None:
                self.stylesheet_calls = 0
                self.clicked = _FakeSignal()
                self.returnPressed = _FakeSignal()
                self.toggled = _FakeSignal()

            def count(self) -> int:
                return 0

            def __getattr__(self, _name: str):
                return lambda *a, **kw: None

            def setStyleSheet(self, _qss: str) -> None:
                self.stylesheet_calls += 1
                self.changeEvent(_FakeEvent(_FakeEventType.PaletteChange))

            def changeEvent(self, _event) -> None:
                pass

        qt_core = types.ModuleType("PyQt6.QtCore")
        qt_core.QEvent = _FakeEvent  # type: ignore[attr-defined]
        qt_core.QObject = type("QObject", (), {"__init__": lambda self, parent=None: None})  # type: ignore[attr-defined]
        qt_core.QSize = lambda w, h: (w, h)  # type: ignore[attr-defined]
        qt_core.QTimer = type("QTimer", (), {"__init__": lambda self, p=None: None, "setSingleShot": lambda *a: None, "setInterval": lambda *a: None, "timeout": _FakeSignal()})  # type: ignore[attr-defined]
        qt_core.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
            WindowType=types.SimpleNamespace(Dialog=1, WindowStaysOnTopHint=2, WindowCloseButtonHint=4),
            CursorShape=types.SimpleNamespace(ArrowCursor=0, PointingHandCursor=1),
        )
        qt_core.pyqtSignal = lambda *_a: _FakeSignal()  # type: ignore[attr-defined]

        qt_gui = types.ModuleType("PyQt6.QtGui")
        qt_gui.QColor = _FakeColor  # type: ignore[attr-defined]
        qt_gui.QGuiApplication = type("QGuiApplication", (), {"instance": staticmethod(lambda: None)})  # type: ignore[attr-defined]
        qt_gui.QPalette = type("QPalette", (), {"ColorRole": types.SimpleNamespace(Accent=21)})  # type: ignore[attr-defined]
        qt_gui.QIcon = lambda *a: None  # type: ignore[attr-defined]
        qt_gui.QPixmap = lambda *a: types.SimpleNamespace(isNull=lambda: True)  # type: ignore[attr-defined]

        qt_widgets = types.ModuleType("PyQt6.QtWidgets")
        qt_widgets.QButtonGroup = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QDialog = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QWidget = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QGridLayout = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QGroupBox = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QHBoxLayout = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QVBoxLayout = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QLabel = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QLineEdit = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QPlainTextEdit = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QPushButton = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QRadioButton = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QScrollArea = _FakeWidget  # type: ignore[attr-defined]

        pyqt6_pkg = types.ModuleType("PyQt6")
        pyqt6_pkg.QtCore = qt_core  # type: ignore[attr-defined]
        pyqt6_pkg.QtGui = qt_gui  # type: ignore[attr-defined]
        pyqt6_pkg.QtWidgets = qt_widgets  # type: ignore[attr-defined]

        fake_mods = {
            "PyQt6": pyqt6_pkg,
            "PyQt6.QtCore": qt_core,
            "PyQt6.QtGui": qt_gui,
            "PyQt6.QtWidgets": qt_widgets,
            "requests": types.ModuleType("requests"),
        }
        with mock.patch.dict(sys.modules, fake_mods):
            sys.modules.pop("ui.activity_state", None)
            sys.modules.pop("ui.language_dialog", None)
            try:
                activity_state = importlib.import_module("ui.activity_state")
                language_dialog = importlib.import_module("ui.language_dialog")

                tokens_str = activity_state.build_accent_tokens("#ff5500")
                self.assertEqual(tokens_str["accent"], "#ff5500")
                tokens_col = activity_state.build_accent_tokens(_FakeColor("#112233"))
                self.assertEqual(tokens_col["accent"], "#112233")
                self.assertEqual(tokens_col["contrast_fg"], "#f8fafc")

                with mock.patch.object(language_dialog, "ensure_flag_async"):
                    dlg = language_dialog.LanguageDialog()
                self.assertEqual(dlg.stylesheet_calls, 1)
                self.assertEqual(
                    set(dlg._style_radios.keys()),
                    {"standard", "formal", "casual", "custom"},
                )
                dlg.changeEvent(_FakeEvent(_FakeEventType.PaletteChange))
                dlg.changeEvent(_FakeEvent(_FakeEventType.ApplicationPaletteChange))
                dlg.changeEvent(_FakeEvent(_FakeEventType.ThemeChange))
                self.assertEqual(dlg.stylesheet_calls, 1)

                prompt_dlg = language_dialog.CustomPromptDialog()
                self.assertEqual(prompt_dlg.stylesheet_calls, 1)
            finally:
                sys.modules.pop("ui.activity_state", None)
                sys.modules.pop("ui.language_dialog", None)

    def test_hud_tab_hidden_during_drag_and_restored_only_on_snap(self) -> None:
        class _BoundSignal:
            def __init__(self) -> None:
                self._callbacks: list = []

            def connect(self, cb) -> None:
                self._callbacks.append(cb)

            def emit(self, *args, **kwargs) -> None:
                for cb in list(self._callbacks):
                    cb(*args, **kwargs)

        class _FakeSignal:
            def __init__(self, *_a) -> None:
                self._attr = ""
                self._fallback = _BoundSignal()

            def __set_name__(self, _owner, name: str) -> None:
                self._attr = f"_sig_{name}"

            def __get__(self, instance, _owner=None):
                if instance is None:
                    return self._fallback
                sig = instance.__dict__.get(self._attr)
                if sig is None:
                    sig = _BoundSignal()
                    instance.__dict__[self._attr] = sig
                return sig

        class _FakePoint:
            def __init__(self, x: int = 0, y: int = 0) -> None:
                self._x = int(x)
                self._y = int(y)

            def x(self) -> int:
                return self._x

            def y(self) -> int:
                return self._y

            def __sub__(self, other: "_FakePoint") -> "_FakePoint":
                return _FakePoint(self._x - other._x, self._y - other._y)

        class _FakeRect:
            def __init__(self, x: int, y: int, w: int, h: int) -> None:
                self._x = int(x)
                self._y = int(y)
                self._w = int(w)
                self._h = int(h)

            def left(self) -> int:
                return self._x

            def top(self) -> int:
                return self._y

            def x(self) -> int:
                return self._x

            def y(self) -> int:
                return self._y

            def width(self) -> int:
                return self._w

            def height(self) -> int:
                return self._h

            def topLeft(self) -> _FakePoint:
                return _FakePoint(self._x, self._y)

        class _FakeColor:
            def __init__(self, *args) -> None:
                if len(args) == 3:
                    r, g, b = (max(0, min(255, int(v))) for v in args)
                    self._hex = f"#{r:02x}{g:02x}{b:02x}"
                    self._valid = True
                elif len(args) == 1 and isinstance(args[0], _FakeColor):
                    self._hex = args[0]._hex
                    self._valid = args[0]._valid
                elif len(args) == 1 and isinstance(args[0], str) and args[0].startswith("#") and len(args[0]) == 7:
                    self._hex = args[0].lower()
                    self._valid = True
                elif not args:
                    self._hex = "#22d3ee"
                    self._valid = True
                else:
                    self._hex = "#000000"
                    self._valid = False

            def isValid(self) -> bool:
                return self._valid

            def name(self) -> str:
                return self._hex

            def red(self) -> int:
                return int(self._hex[1:3], 16)

            def green(self) -> int:
                return int(self._hex[3:5], 16)

            def blue(self) -> int:
                return int(self._hex[5:7], 16)

            def redF(self) -> float:
                return self.red() / 255.0

            def greenF(self) -> float:
                return self.green() / 255.0

            def blueF(self) -> float:
                return self.blue() / 255.0

            def lightness(self) -> int:
                return int((self.red() + self.green() + self.blue()) / 3)

        class _FakeMouseEvent:
            def __init__(self, x: int, y: int, button: int = 1, buttons: int = 1) -> None:
                self._pt = _FakePoint(x, y)
                self._button = button
                self._buttons = buttons

            def button(self) -> int:
                return self._button

            def buttons(self) -> int:
                return self._buttons

            def globalPosition(self):
                return types.SimpleNamespace(toPoint=lambda: self._pt)

            def accept(self) -> None:
                pass

            def ignore(self) -> None:
                pass

        class _FakeObject:
            def __init__(self, _parent=None) -> None:
                pass

        class _FakeTimer:
            timeout = _FakeSignal()

            def __init__(self, _parent=None) -> None:
                pass

            def setInterval(self, _ms: int) -> None:
                pass

            def setSingleShot(self, _flag: bool) -> None:
                pass

            def start(self) -> None:
                pass

            def stop(self) -> None:
                pass

        class _FakeWidget:
            def __init__(self, _parent=None) -> None:
                self._x = 0
                self._y = 0
                self._w = 0
                self._h = 0
                self._visible = False
                self._slider_val = 100
                self.valueChanged = _BoundSignal()
                self.activated = _BoundSignal()
                self.triggered = _BoundSignal()
                self.toggled = _BoundSignal()

            def setVisible(self, visible: bool) -> None:
                self._visible = bool(visible)

            def show(self) -> None:
                self._visible = True

            def hide(self) -> None:
                self._visible = False

            def close(self) -> None:
                self._visible = False

            def isVisible(self) -> bool:
                return self._visible

            def setFixedSize(self, w: int, h: int) -> None:
                self._w = int(w)
                self._h = int(h)

            def move(self, x_or_pt, y=None) -> None:
                if y is None and isinstance(x_or_pt, _FakePoint):
                    self._x = x_or_pt.x()
                    self._y = x_or_pt.y()
                else:
                    self._x = int(x_or_pt)
                    self._y = int(y)

            def x(self) -> int:
                return self._x

            def y(self) -> int:
                return self._y

            def width(self) -> int:
                return self._w

            def height(self) -> int:
                return self._h

            def winId(self) -> int:
                return 1

            def frameGeometry(self) -> _FakeRect:
                return _FakeRect(self._x, self._y, self._w, self._h)

            def value(self) -> int:
                return self._slider_val

            def setValue(self, val: int) -> None:
                self._slider_val = int(val)

            def __getattr__(self, _name: str):
                return lambda *a, **kw: None

        class _FakeBoxLayout(_FakeWidget):
            Direction = types.SimpleNamespace(LeftToRight=0, TopToBottom=1)

            def __init__(self, _direction=0, _parent=None) -> None:
                super().__init__(_parent)

        class _FakeSlider(_FakeWidget):
            def __init__(self, _orientation=1, parent=None) -> None:
                super().__init__(parent)

        class _FakeScreen:
            def geometry(self) -> _FakeRect:
                return _FakeRect(0, 0, 1920, 1080)

            def availableGeometry(self) -> _FakeRect:
                return _FakeRect(0, 0, 1920, 1032)

        class _FakeApp:
            @staticmethod
            def primaryScreen() -> _FakeScreen:
                return _FakeScreen()

        qt_core = types.ModuleType("PyQt6.QtCore")
        qt_core.QEvent = type("QEvent", (), {"Type": types.SimpleNamespace(PaletteChange=39, ApplicationPaletteChange=38, ThemeChange=210)})  # type: ignore[attr-defined]
        qt_core.QObject = _FakeObject  # type: ignore[attr-defined]
        qt_core.QPoint = _FakePoint  # type: ignore[attr-defined]
        qt_core.QPointF = lambda x=0.0, y=0.0: (x, y)  # type: ignore[attr-defined]
        qt_core.QRectF = lambda *a: a  # type: ignore[attr-defined]
        qt_core.QTimer = _FakeTimer  # type: ignore[attr-defined]
        qt_core.QUrl = types.SimpleNamespace(fromLocalFile=lambda p: p)  # type: ignore[attr-defined]
        qt_core.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
            WindowType=types.SimpleNamespace(FramelessWindowHint=1, Tool=2, WindowStaysOnTopHint=4, WindowDoesNotAcceptFocus=8),
            WidgetAttribute=types.SimpleNamespace(WA_TranslucentBackground=1, WA_NoSystemBackground=2, WA_ShowWithoutActivating=3),
            CursorShape=types.SimpleNamespace(ArrowCursor=0, PointingHandCursor=1),
            MouseButton=types.SimpleNamespace(LeftButton=1, RightButton=2),
            Orientation=types.SimpleNamespace(Horizontal=1, Vertical=2),
            AlignmentFlag=types.SimpleNamespace(AlignCenter=0),
            GlobalColor=types.SimpleNamespace(transparent=0),
            PenStyle=types.SimpleNamespace(NoPen=0, SolidLine=1),
            PenCapStyle=types.SimpleNamespace(RoundCap=1),
            PenJoinStyle=types.SimpleNamespace(RoundJoin=1),
            BrushStyle=types.SimpleNamespace(NoBrush=0),
        )
        qt_core.pyqtSignal = _FakeSignal  # type: ignore[attr-defined]

        qt_gui = types.ModuleType("PyQt6.QtGui")
        qt_gui.QAction = _FakeWidget  # type: ignore[attr-defined]
        qt_gui.QActionGroup = _FakeWidget  # type: ignore[attr-defined]
        qt_gui.QColor = _FakeColor  # type: ignore[attr-defined]
        qt_gui.QGuiApplication = type("QGuiApplication", (), {"instance": staticmethod(lambda: None)})  # type: ignore[attr-defined]
        qt_gui.QIcon = lambda *a: types.SimpleNamespace(isNull=lambda: True)  # type: ignore[attr-defined]
        qt_gui.QImage = _FakeWidget  # type: ignore[attr-defined]
        qt_gui.QMouseEvent = _FakeMouseEvent  # type: ignore[attr-defined]
        qt_gui.QPainter = _FakeWidget  # type: ignore[attr-defined]
        qt_gui.QPainterPath = _FakeWidget  # type: ignore[attr-defined]
        qt_gui.QPalette = type("QPalette", (), {"ColorRole": types.SimpleNamespace(Accent=21)})  # type: ignore[attr-defined]
        qt_gui.QPen = _FakeWidget  # type: ignore[attr-defined]
        qt_gui.QPixmap = lambda *a: types.SimpleNamespace(isNull=lambda: True)  # type: ignore[attr-defined]
        qt_gui.QPolygonF = lambda *a: a  # type: ignore[attr-defined]

        qt_widgets = types.ModuleType("PyQt6.QtWidgets")
        qt_widgets.QApplication = _FakeApp  # type: ignore[attr-defined]
        qt_widgets.QBoxLayout = _FakeBoxLayout  # type: ignore[attr-defined]
        qt_widgets.QMenu = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QSlider = _FakeSlider  # type: ignore[attr-defined]
        qt_widgets.QSystemTrayIcon = _FakeWidget  # type: ignore[attr-defined]
        qt_widgets.QWidget = _FakeWidget  # type: ignore[attr-defined]

        pyqt6_pkg = types.ModuleType("PyQt6")
        pyqt6_pkg.QtCore = qt_core  # type: ignore[attr-defined]
        pyqt6_pkg.QtGui = qt_gui  # type: ignore[attr-defined]
        pyqt6_pkg.QtWidgets = qt_widgets  # type: ignore[attr-defined]

        numpy_stub = types.ModuleType("numpy")
        numpy_stub.ndarray = object  # type: ignore[attr-defined]
        numpy_stub.float32 = float  # type: ignore[attr-defined]
        numpy_stub.zeros = lambda n, dtype=None: [0.0] * int(n)  # type: ignore[attr-defined]
        numpy_stub.asarray = lambda arr, dtype=None: [float(v) for v in arr]  # type: ignore[attr-defined]
        numpy_stub.clip = lambda arr, lo, hi: [max(lo, min(hi, float(v))) for v in arr]  # type: ignore[attr-defined]

        fake_mods = {
            "PyQt6": pyqt6_pkg,
            "PyQt6.QtCore": qt_core,
            "PyQt6.QtGui": qt_gui,
            "PyQt6.QtWidgets": qt_widgets,
            "numpy": numpy_stub,
            "requests": types.ModuleType("requests"),
        }

        tmpdir = tempfile.TemporaryDirectory()
        orig_cfg_path = config.CONFIG_PATH
        saved_bridge_signals = _snapshot_bridge_signals(
            (
                "config_updated",
                "state_changed",
                "muted_changed",
                "mic_gain_changed",
                "mic_volume_changed",
                "target_lang_changed",
                "flag_loaded",
                "command_mode_changed",
            )
        )

        try:
            config.CONFIG_PATH = Path(tmpdir.name) / "config.json"
            config.reset_config(save=True, notify=False)
            config.update_config({"DOCK_EDGE": "top", "HUD_MODE": "docked_expanded"}, save=True, notify=False)

            with mock.patch.dict(sys.modules, fake_mods):
                for mod_name in ("core.sounds", "ui.activity_state", "ui.circular_wave_widget", "ui.acrylic", "ui.hud"):
                    sys.modules.pop(mod_name, None)

                activity_state = importlib.import_module("ui.activity_state")
                hud_mod = importlib.import_module("ui.hud")

                with mock.patch.object(hud_mod, "ensure_flag_async"):
                    state = activity_state.ActivityState()
                    hud_win = hud_mod.HudWindow(state)
                    try:
                        # Au repos en mode ancré déployé (haut), la languette est visible
                        self.assertTrue(hud_win._tab.isVisible())
                        self.assertTrue(hud_win._drawer.isVisible())

                        # Début du glisser-déposer vers le centre de l'écran -> la languette disparaît immédiatement
                        start_x = hud_win._drawer.x() + 20
                        start_y = hud_win._drawer.y() + 20
                        hud_win._drawer.mousePressEvent(_FakeMouseEvent(start_x, start_y, button=1, buttons=1))
                        self.assertTrue(hud_win._tab.isVisible())

                        hud_win._drawer.mouseMoveEvent(_FakeMouseEvent(820, 520, button=0, buttons=1))
                        self.assertFalse(hud_win._tab.isVisible())

                        # Relâchement loin des bords -> passage en mode flottant, la languette reste masquée
                        hud_win._drawer.mouseReleaseEvent(_FakeMouseEvent(820, 520, button=1, buttons=0))
                        self.assertEqual(config.get_config("HUD_MODE"), "floating")
                        self.assertFalse(hud_win._tab.isVisible())
                        self.assertTrue(hud_win._drawer.isVisible())

                        # Clic droit sur le HUD quitte le mode commande s'il est actif
                        api.get_command_mode_manager().enter("test")
                        self.assertTrue(api.is_command_mode_active())
                        hud_win._drawer.mousePressEvent(_FakeMouseEvent(820, 520, button=2, buttons=2))
                        self.assertFalse(api.is_command_mode_active())

                        # Re-glisser près du bord gauche -> ré-aimantation, la languette réapparaît
                        hud_win._drawer.mousePressEvent(_FakeMouseEvent(hud_win._drawer.x() + 20, hud_win._drawer.y() + 20, button=1, buttons=1))
                        hud_win._drawer.mouseMoveEvent(_FakeMouseEvent(10, 420, button=0, buttons=1))
                        self.assertFalse(hud_win._tab.isVisible())

                        hud_win._drawer.mouseReleaseEvent(_FakeMouseEvent(10, 420, button=1, buttons=0))
                        self.assertEqual(config.get_config("HUD_MODE"), "docked_expanded")
                        self.assertEqual(config.get_config("DOCK_EDGE"), "left")
                        self.assertTrue(hud_win._tab.isVisible())
                    finally:
                        api.get_command_mode_manager().stop()
                        hud_win.stop()
        finally:
            _restore_bridge_signals(saved_bridge_signals)
            for mod_name in ("core.sounds", "ui.activity_state", "ui.circular_wave_widget", "ui.acrylic", "ui.hud"):
                sys.modules.pop(mod_name, None)
            config.CONFIG_PATH = orig_cfg_path
            config.reset_config(save=False, notify=False)
            tmpdir.cleanup()


class Lot5FinishingTests(unittest.TestCase):
    def _build_qt_stubs(self):
        class _BoundSignal:
            def __init__(self) -> None:
                self._callbacks: list = []

            def connect(self, cb) -> None:
                self._callbacks.append(cb)

            def emit(self, *args, **kwargs) -> None:
                for cb in list(self._callbacks):
                    cb(*args, **kwargs)

        class _FakeSignal:
            def __init__(self, *_a) -> None:
                self._attr = ""
                self._fallback = _BoundSignal()

            def __set_name__(self, _owner, name: str) -> None:
                self._attr = f"_sig_{name}"

            def __get__(self, instance, _owner=None):
                if instance is None:
                    return self._fallback
                sig = instance.__dict__.get(self._attr)
                if sig is None:
                    sig = _BoundSignal()
                    instance.__dict__[self._attr] = sig
                return sig

        class _FakeColor:
            def __init__(self, *args) -> None:
                if len(args) == 4:
                    r, g, b, a = (max(0, min(255, int(v))) for v in args)
                    self._r, self._g, self._b, self._a = r, g, b, a
                    self._valid = True
                elif len(args) == 3:
                    r, g, b = (max(0, min(255, int(v))) for v in args)
                    self._r, self._g, self._b, self._a = r, g, b, 255
                    self._valid = True
                elif len(args) == 1 and isinstance(args[0], _FakeColor):
                    self._r, self._g, self._b, self._a = args[0]._r, args[0]._g, args[0]._b, args[0]._a
                    self._valid = args[0]._valid
                elif len(args) == 1 and isinstance(args[0], str) and args[0].startswith("#") and len(args[0]) == 7:
                    self._r = int(args[0][1:3], 16)
                    self._g = int(args[0][3:5], 16)
                    self._b = int(args[0][5:7], 16)
                    self._a = 255
                    self._valid = True
                else:
                    self._r, self._g, self._b, self._a = 0, 0, 0, 255
                    self._valid = False

            def isValid(self) -> bool:
                return self._valid

            def name(self) -> str:
                return f"#{self._r:02x}{self._g:02x}{self._b:02x}"

            def red(self) -> int:
                return self._r

            def green(self) -> int:
                return self._g

            def blue(self) -> int:
                return self._b

            def alpha(self) -> int:
                return self._a

            def redF(self) -> float:
                return self._r / 255.0

            def greenF(self) -> float:
                return self._g / 255.0

            def blueF(self) -> float:
                return self._b / 255.0

            def lightness(self) -> int:
                return int((self._r + self._g + self._b) / 3)

        class _FakeTimer:
            def __init__(self, _parent=None) -> None:
                self.interval = 0
                self.single_shot = False
                self.running = False
                self.timeout = _BoundSignal()

            def setInterval(self, ms: int) -> None:
                self.interval = int(ms)

            def setSingleShot(self, flag: bool) -> None:
                self.single_shot = bool(flag)

            def start(self) -> None:
                self.running = True

            def stop(self) -> None:
                self.running = False

        class _FakeRect:
            def __init__(self, x: float = 0, y: float = 0, w: float = 160, h: float = 40) -> None:
                self._x, self._y, self._w, self._h = x, y, w, h

            def width(self) -> float:
                return self._w

            def height(self) -> float:
                return self._h

            def adjusted(self, dx1, dy1, dx2, dy2):
                return _FakeRect(self._x + dx1, self._y + dy1, self._w + dx2 - dx1, self._h + dy2 - dy1)

            def size(self):
                return types.SimpleNamespace(toSize=lambda: (int(self._w), int(self._h)))

            def toRect(self):
                return self

        class _FakePainter:
            CompositionMode = types.SimpleNamespace(
                CompositionMode_Source=0,
                CompositionMode_SourceOver=1,
            )

            def __init__(self, *_a) -> None:
                self.fill_colors: list[_FakeColor] = []
                self.pen_colors: list[_FakeColor] = []
                self.pen_widths: list[float] = []

            def save(self) -> None:
                pass

            def restore(self) -> None:
                pass

            def end(self) -> None:
                pass

            def setRenderHint(self, *_a) -> None:
                pass

            def setCompositionMode(self, *_a) -> None:
                pass

            def fillRect(self, _rect, color) -> None:
                self.fill_colors.append(color)

            def setPen(self, pen) -> None:
                if hasattr(pen, "color"):
                    self.pen_colors.append(pen.color)
                    self.pen_widths.append(pen.width)

            def setBrush(self, *_a) -> None:
                pass

            def drawRect(self, *_a) -> None:
                pass

            def drawRoundedRect(self, *_a) -> None:
                pass

            def drawPolyline(self, *_a) -> None:
                pass

        class _FakePen:
            def __init__(self, color=None, width: float = 1.0, *_a) -> None:
                self.color = color
                self.width = float(width)

        class _FakeSoundEffect:
            created_instances: list["_FakeSoundEffect"] = []
            force_playing: bool = False

            def __init__(self, _parent=None) -> None:
                self.source = None
                self.volume = 1.0
                self.play_count = 0
                self._playing = False
                _FakeSoundEffect.created_instances.append(self)

            def setSource(self, url) -> None:
                self.source = str(url)

            def setVolume(self, vol: float) -> None:
                self.volume = float(vol)

            def isPlaying(self) -> bool:
                return bool(_FakeSoundEffect.force_playing or self._playing)

            def play(self) -> None:
                self.play_count += 1

        qt_core = types.ModuleType("PyQt6.QtCore")
        qt_core.QObject = type("QObject", (), {"__init__": lambda self, parent=None: None})  # type: ignore[attr-defined]
        qt_core.QTimer = _FakeTimer  # type: ignore[attr-defined]
        qt_core.QRectF = _FakeRect  # type: ignore[attr-defined]
        qt_core.QPointF = lambda x=0.0, y=0.0: (x, y)  # type: ignore[attr-defined]
        qt_core.QUrl = types.SimpleNamespace(fromLocalFile=lambda p: p)  # type: ignore[attr-defined]
        qt_core.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
            AspectRatioMode=types.SimpleNamespace(KeepAspectRatioByExpanding=1),
            TransformationMode=types.SimpleNamespace(SmoothTransformation=1),
            BrushStyle=types.SimpleNamespace(NoBrush=0),
            PenStyle=types.SimpleNamespace(NoPen=0, SolidLine=1),
            PenCapStyle=types.SimpleNamespace(RoundCap=1),
            PenJoinStyle=types.SimpleNamespace(RoundJoin=1),
        )
        qt_core.pyqtSignal = _FakeSignal  # type: ignore[attr-defined]

        qt_gui = types.ModuleType("PyQt6.QtGui")
        qt_gui.QColor = _FakeColor  # type: ignore[attr-defined]
        qt_gui.QGuiApplication = type("QGuiApplication", (), {"instance": staticmethod(lambda: None)})  # type: ignore[attr-defined]
        qt_gui.QPalette = type("QPalette", (), {"ColorRole": types.SimpleNamespace(Accent=21)})  # type: ignore[attr-defined]
        qt_gui.QPainter = _FakePainter  # type: ignore[attr-defined]
        qt_gui.QPen = _FakePen  # type: ignore[attr-defined]
        qt_gui.QPixmap = lambda *a: types.SimpleNamespace(isNull=lambda: True)  # type: ignore[attr-defined]
        qt_gui.QPolygonF = lambda *a: a  # type: ignore[attr-defined]

        qt_multimedia = types.ModuleType("PyQt6.QtMultimedia")
        qt_multimedia.QSoundEffect = _FakeSoundEffect  # type: ignore[attr-defined]

        pyqt6_pkg = types.ModuleType("PyQt6")
        pyqt6_pkg.QtCore = qt_core  # type: ignore[attr-defined]
        pyqt6_pkg.QtGui = qt_gui  # type: ignore[attr-defined]
        pyqt6_pkg.QtMultimedia = qt_multimedia  # type: ignore[attr-defined]

        fake_mods = {
            "PyQt6": pyqt6_pkg,
            "PyQt6.QtCore": qt_core,
            "PyQt6.QtGui": qt_gui,
            "PyQt6.QtMultimedia": qt_multimedia,
        }
        return fake_mods, _FakeColor, _FakePainter, _FakeRect, _FakeSoundEffect

    def test_rainbow_hsv_bounds_cycle_pulse_timer_and_error_precedence(self) -> None:
        # La fonctionnalité arc-en-ciel est obligatoire (aucune clé ni case de désactivation)
        for rel in ("config.py", "ui/activity_state.py", "ui/settings.py"):
            content = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("COMMAND_RAINBOW_DISABLED", content, f"Forbidden disable key in {rel}")

        fake_mods, _FakeColor, _FakePainter, _FakeRect, _FakeSoundEffect = self._build_qt_stubs()
        saved_bridge_signals = _snapshot_bridge_signals(
            (
                "state_changed",
                "volume_changed",
                "spectrum_changed",
                "muted_changed",
                "config_updated",
                "command_mode_changed",
            )
        )
        orig_cfg = dict(config.get_all_config())

        try:
            config.set_config("COMMAND_RAINBOW_CYCLE_SEC", 4.0, save=False, notify=False)
            with mock.patch.dict(sys.modules, fake_mods):
                sys.modules.pop("ui.activity_state", None)
                act = importlib.import_module("ui.activity_state")

                # 1) Bornes HSV S in [0.65, 0.85] et V in [0.85, 1.0], cycle complet sur 4.0 s
                hues = []
                for t in (0.0, 1.0, 2.0, 3.0):
                    col = act.compute_rainbow_hsv_color(t, 4.0)
                    h, s, v = colorsys.rgb_to_hsv(col.redF(), col.greenF(), col.blueF())
                    self.assertGreaterEqual(s, 0.65)
                    self.assertLessEqual(s, 0.85)
                    self.assertGreaterEqual(v, 0.85)
                    self.assertLessEqual(v, 1.0)
                    hues.append(round(h * 360.0))
                self.assertEqual(hues, [0, 90, 180, 270])

                # 2) Pulsation ~2.0 s dans [0.85, 1.15]
                self.assertAlmostEqual(act.compute_command_pulse_factor(0.0), 1.0, places=4)
                self.assertAlmostEqual(act.compute_command_pulse_factor(0.5), 1.15, places=4)
                self.assertAlmostEqual(act.compute_command_pulse_factor(1.5), 0.85, places=4)

                # 3) Timer ~30 fps inactif au repos, actif en commande, fondu 300ms à la sortie puis stop
                with mock.patch.object(act.time, "monotonic", return_value=100.0):
                    state = act.ActivityState()
                    self.assertEqual(state._command_halo_timer.interval, 33)
                    self.assertFalse(state._command_halo_timer.running)

                    state.on_command_mode_changed(True, "magic_phrase")
                    self.assertTrue(state._command_halo_timer.running)
                    self.assertEqual(state.etat, "commande")
                    self.assertLess(state.command_halo_intensity, 0.25)

                    # Après 300 ms d'entrée -> halo plein
                    state._on_command_halo_tick(now=100.30)
                    self.assertAlmostEqual(state.command_halo_intensity, 1.0, places=3)

                    # Précédence stricte de l'état erreur (aucun clignotement arc-en-ciel)
                    state.set_etat("erreur")
                    self.assertEqual(state.active_color().name(), act.COLOR_ERROR)
                    state.set_etat("commande")

                    # Sortie du mode commande -> fondu 300 ms progressif puis arrêt du timer
                    with mock.patch.object(act.time, "monotonic", return_value=101.0):
                        state.on_command_mode_changed(False, "exit")
                    self.assertTrue(state._command_halo_timer.running)
                    state._on_command_halo_tick(now=101.15)
                    self.assertAlmostEqual(state.command_halo_intensity, 0.5, places=2)
                    self.assertTrue(state._command_halo_timer.running)

                    state._on_command_halo_tick(now=101.30)
                    self.assertEqual(state.command_halo_intensity, 0.0)
                    self.assertEqual(state.command_pulse_factor, 1.0)
                    self.assertFalse(state._command_halo_timer.running)
        finally:
            _restore_bridge_signals(saved_bridge_signals)
            sys.modules.pop("ui.activity_state", None)
            config.update_config(orig_cfg, save=False, notify=False)

    def test_rainbow_propagates_to_acrylic_backdrop_and_error_remains_solid(self) -> None:
        fake_mods, _FakeColor, _FakePainter, _FakeRect, _FakeSoundEffect = self._build_qt_stubs()
        with mock.patch.dict(sys.modules, fake_mods):
            sys.modules.pop("ui.acrylic", None)
            acrylic = importlib.import_module("ui.acrylic")

            rainbow_col = _FakeColor(240, 120, 40)
            p_cmd = _FakePainter()
            acrylic.paint_acrylic_backdrop(
                painter=p_cmd,
                rect=_FakeRect(0, 0, 200, 40),
                acrylic_opacity=0.72,
                accent=rainbow_col,
                etat="commande",
                is_muted=False,
                command_halo=1.0,
                command_halo_color=rainbow_col,
                command_pulse=1.15,
            )
            self.assertEqual(len(p_cmd.fill_colors), 2)
            self.assertLessEqual(p_cmd.fill_colors[1].alpha(), 250)
            self.assertGreater(p_cmd.fill_colors[1].red(), 50)
            self.assertEqual(p_cmd.pen_colors[-1].name(), rainbow_col.name())
            self.assertGreater(p_cmd.pen_widths[-1], 2.0)

            # L'état erreur prime toujours sur le halo arc-en-ciel
            err_col = _FakeColor(239, 68, 68)
            p_err = _FakePainter()
            acrylic.paint_acrylic_backdrop(
                painter=p_err,
                rect=_FakeRect(0, 0, 200, 40),
                acrylic_opacity=0.72,
                accent=err_col,
                etat="erreur",
                is_muted=False,
                command_halo=1.0,
                command_halo_color=rainbow_col,
                command_pulse=1.15,
            )
            self.assertEqual(p_err.pen_colors[-1].name(), err_col.name())
            self.assertEqual(p_err.fill_colors[1].red(), 56)
            sys.modules.pop("ui.acrylic", None)

    def test_sound_assets_fallback_and_non_overlapping_playback(self) -> None:
        sounds_dir = PROJECT_ROOT / "assets" / "sounds"
        for _event_name, (_cfg_key, filename) in config.SOUND_EVENT_KEYS.items():
            wav_path = sounds_dir / filename
            self.assertTrue(wav_path.exists(), f"Missing default sound {wav_path}")
            data = wav_path.read_bytes()
            self.assertGreater(len(data), 44)
            self.assertEqual(data[:4], b"RIFF")
            self.assertEqual(data[8:12], b"WAVE")

        orig_cfg = dict(config.get_all_config())
        fake_mods, _FakeColor, _FakePainter, _FakeRect, _FakeSoundEffect = self._build_qt_stubs()
        saved_bridge_signals = _snapshot_bridge_signals(
            (
                "state_changed",
                "command_mode_changed",
                "config_updated",
            )
        )

        try:
            with tempfile.TemporaryDirectory() as td:
                valid_custom = Path(td) / "custom_start.wav"
                valid_custom.write_bytes((sounds_dir / "dictation_start.wav").read_bytes())

                # Repli silencieux si chemin introuvable
                config.update_config(
                    {
                        "SOUNDS_ENABLED": True,
                        "SOUNDS_VOLUME": 65,
                        "SOUND_PATH_DICTATION_START": str(valid_custom),
                        "SOUND_PATH_DICTATION_STOP": str(Path(td) / "missing_file.wav"),
                    },
                    save=False,
                    notify=False,
                )
                self.assertEqual(config.resolve_sound_file_path("dictation_start"), valid_custom)
                self.assertEqual(
                    config.resolve_sound_file_path("dictation_stop"),
                    sounds_dir / "dictation_stop.wav",
                )

                with mock.patch.dict(sys.modules, fake_mods):
                    sys.modules.pop("core.sounds", None)
                    sounds_mod = importlib.import_module("core.sounds")
                    mgr = sounds_mod.SoundFeedbackManager()

                    # Déclenchement des 4 événements distincts
                    mgr._on_state_changed("ecoute")
                    mgr._on_state_changed("transcription")
                    mgr._on_command_mode_changed(True, "magic_phrase")
                    mgr._on_command_mode_changed(False, "exit")
                    total_plays = sum(inst.play_count for inst in _FakeSoundEffect.created_instances)
                    self.assertEqual(total_plays, 4)

                    # Pas de superposition si un son est déjà en cours de lecture
                    _FakeSoundEffect.force_playing = True
                    self.assertFalse(mgr.play_event("dictation_start"))
                    _FakeSoundEffect.force_playing = False

                    # Désactivation globale
                    config.set_config("SOUNDS_ENABLED", False, save=False, notify=False)
                    self.assertFalse(mgr.play_event("command_enter"))
        finally:
            _FakeSoundEffect.force_playing = False
            _restore_bridge_signals(saved_bridge_signals)
            sys.modules.pop("core.sounds", None)
            config.update_config(orig_cfg, save=False, notify=False)


class AudioDuckingTests(unittest.TestCase):
    def test_ducked_volume_scalar_uses_attenuation_percentage(self) -> None:
        self.assertAlmostEqual(audio.compute_ducked_volume_scalar(0.64, 0.8), 0.128, places=9)
        self.assertAlmostEqual(audio.compute_ducked_volume_scalar(0.8, 0.5), 0.4, places=9)
        self.assertEqual(audio.compute_ducked_volume_scalar(0.5, 1.0), 0.0)
        self.assertAlmostEqual(audio.compute_ducked_volume_scalar(0.5, 0.0), 0.5, places=9)

    def test_audio_ducker_applies_and_restores_scalar_and_mute(self) -> None:
        class _FakeVolume:
            def __init__(self, scalar: float, mute: int) -> None:
                self.scalar = float(scalar)
                self.mute = int(mute)
                self.calls: list[tuple[str, float | int]] = []

            def GetMasterVolumeLevelScalar(self) -> float:
                return self.scalar

            def GetMute(self) -> int:
                return self.mute

            def SetMasterVolumeLevelScalar(self, value: float, _context) -> None:
                self.calls.append(("scalar", value))
                self.scalar = float(value)

            def SetMute(self, value: int, _context) -> None:
                self.calls.append(("mute", value))
                self.mute = int(value)

        fake = _FakeVolume(0.64, 1)
        with mock.patch.object(audio.sys, "platform", "win32"), mock.patch.object(
            audio,
            "_run_with_endpoint_volume",
            side_effect=lambda _flow, action: action(fake),
        ):
            ducker = audio.AudioDucker(0.8)
            ducker.apply()
            self.assertAlmostEqual(fake.scalar, 0.128, places=9)
            ducker.apply()
            self.assertAlmostEqual(fake.scalar, 0.128, places=9)
            ducker.restore()

        self.assertAlmostEqual(fake.scalar, 0.64, places=9)
        self.assertEqual(fake.mute, 1)
        scalar_calls = [value for kind, value in fake.calls if kind == "scalar"]
        self.assertEqual(len(scalar_calls), 2)
        self.assertAlmostEqual(float(scalar_calls[0]), 0.128, places=9)
        self.assertAlmostEqual(float(scalar_calls[1]), 0.64, places=9)


if __name__ == "__main__":
    unittest.main()
