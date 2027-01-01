import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ui_theme
from ui_theme import Theme


def _luminance(hex_color):
    value = hex_color.lstrip("#")
    channels = [int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]

    def linear(channel):
        if channel <= 0.04045:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel) for channel in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(foreground, background):
    lighter = max(_luminance(foreground), _luminance(background))
    darker = min(_luminance(foreground), _luminance(background))
    return (lighter + 0.05) / (darker + 0.05)


class ThemeTokensTest(unittest.TestCase):
    def test_radii_are_square(self):
        self.assertEqual(Theme.RADIUS_PANEL, 0)
        self.assertEqual(Theme.RADIUS_CONTROL, 0)

    def test_exact_palette_and_semantic_tokens(self):
        expected = {
            "BG_WINDOW": "#000000",
            "BG_SURFACE": "#000000",
            "BG_PANEL_RAISED": "#0A0A0A",
            "BG_ENTRY": "#000000",
            "DIVIDER": "#262626",
            "BORDER_STRONG": "#999999",
            "BTN_SURFACE": "#000000",
            "BTN_SURFACE_HOVER": "#141414",
            "GREY": "#0A0A0A",
            "GREY_HOVER": "#141414",
            "ACCENT_TINT": "#260707",
            "ACCENT_LINE": "#991B1B",
            "TEXT_BRIGHT": "#FFFFFF",
            "TEXT_SECONDARY": "#B8B8B8",
            "TEXT_DIM": "#949494",
            "TEXT_DISABLED": "#5C5C5C",
            "ACCENT": "#FF2D2D",
            "ACCENT_HOVER": "#FF5A5A",
            "FOCUS": "#FF2D2D",
            "ON_ACCENT": "#000000",
            "GREEN": "#6EE787",
            "AMBER": "#FFB000",
            "RED": "#FF2D2D",
            "RED_HOVER": "#FF5A5A",
        }
        for name, value in expected.items():
            with self.subTest(token=name):
                self.assertEqual(getattr(Theme, name), value)

    def test_required_new_tokens_and_helpers_exist(self):
        for name in (
            "ACCENT_TINT", "ACCENT_LINE", "BORDER_STRONG", "FOCUS",
            "ON_ACCENT", "TEXT_DISABLED", "FONT_LOG", "FONT_TIMER",
        ):
            with self.subTest(token=name):
                self.assertTrue(hasattr(Theme, name))
        for name in (
            "register_bundled_fonts", "resolve_font_families",
            "resolve_font_tokens", "attach_hover_text_color",
            "sync_tab_text_colors", "keyboard_control",
        ):
            with self.subTest(helper=name):
                self.assertTrue(callable(getattr(ui_theme, name)))

    def test_contrast_pairs(self):
        pairs = [
            ("white on black", Theme.TEXT_BRIGHT, Theme.BG_WINDOW),
            ("secondary on black", Theme.TEXT_SECONDARY, Theme.BG_WINDOW),
            ("dim on black", Theme.TEXT_DIM, Theme.BG_WINDOW),
            ("black on white", Theme.ON_ACCENT, Theme.TEXT_BRIGHT),
            ("black on accent", Theme.ON_ACCENT, Theme.ACCENT),
            ("black on accent hover", Theme.ON_ACCENT, Theme.ACCENT_HOVER),
            ("green on black", Theme.GREEN, Theme.BG_WINDOW),
            ("amber on black", Theme.AMBER, Theme.BG_WINDOW),
            ("red on black", Theme.RED, Theme.BG_WINDOW),
            ("white on accent tint", Theme.TEXT_BRIGHT, Theme.ACCENT_TINT),
            ("secondary on accent tint", Theme.TEXT_SECONDARY, Theme.ACCENT_TINT),
        ]
        for label, foreground, background in pairs:
            with self.subTest(pair=label):
                self.assertGreaterEqual(_contrast(foreground, background), 4.5)

    def test_font_tokens_match_roles(self):
        allowed = {"Inter", "DM Mono", "Segoe UI", "Consolas"}
        self.assertIn(Theme.FONT_FAMILY, {"Inter", "Segoe UI"})
        font_attrs = [name for name in dir(Theme) if name.startswith("FONT_")]
        self.assertIn("FONT_FAMILY", font_attrs)
        for name in font_attrs:
            if name == "FONT_FAMILY":
                continue
            value = getattr(Theme, name)
            with self.subTest(token=name):
                self.assertIsInstance(value, tuple)
                self.assertIn(value[0], allowed)

        inter = Theme.FONT_FAMILY
        mono = "DM Mono" if any(
            getattr(Theme, name)[0] == "DM Mono"
            for name in font_attrs if name != "FONT_FAMILY"
        ) else "Consolas"
        self.assertEqual(Theme.FONT_TITLE, (inter, 16, "bold"))
        self.assertEqual(Theme.FONT_SUBTITLE, (mono, 11, "bold"))
        self.assertEqual(Theme.FONT_SMALL, (mono, 10))
        self.assertEqual(Theme.FONT_BUTTON, (mono, 11, "bold"))
        self.assertEqual(Theme.FONT_BUTTON_SMALL, (mono, 10, "bold"))
        self.assertEqual(Theme.FONT_BODY, (inter, 12))
        self.assertEqual(Theme.FONT_ROW, (mono, 11))
        self.assertEqual(Theme.FONT_LOG, (mono, 11))
        self.assertEqual(Theme.FONT_TIMER, (mono, 20, "bold"))

    def test_bundled_font_registration_matches_assets(self):
        fonts_dir = ROOT / "assets" / "fonts"
        if not fonts_dir.is_dir():
            self.skipTest("bundled font assets not present")
        if ui_theme.FONT_REGISTRATION.get("inter"):
            self.assertEqual(Theme.FONT_FAMILY, "Inter")
            for name in dir(Theme):
                if name.startswith("FONT_") and name != "FONT_FAMILY":
                    self.assertIn(getattr(Theme, name)[0], {"Inter", "DM Mono"})
        if ui_theme.FONT_REGISTRATION.get("dm_mono"):
            for name in ("FONT_SUBTITLE", "FONT_SMALL", "FONT_BUTTON",
                         "FONT_BUTTON_SMALL", "FONT_ROW", "FONT_LOG", "FONT_TIMER"):
                self.assertEqual(getattr(Theme, name)[0], "DM Mono")

    def test_font_resolution_fallbacks(self):
        self.assertEqual(
            ui_theme.resolve_font_families(True, True), ("Inter", "DM Mono")
        )
        self.assertEqual(
            ui_theme.resolve_font_families(False, False), ("Segoe UI", "Consolas")
        )
        tokens = ui_theme.resolve_font_tokens(False, False)
        self.assertEqual(tokens["FONT_TITLE"], ("Segoe UI", 16, "bold"))
        self.assertEqual(tokens["FONT_SUBTITLE"], ("Consolas", 11, "bold"))
        self.assertEqual(tokens["FONT_BODY"], ("Segoe UI", 12))
        self.assertEqual(tokens["FONT_LOG"], ("Consolas", 11))
        self.assertEqual(tokens["FONT_TIMER"], ("Consolas", 20, "bold"))

    def test_register_missing_font_dir_does_not_crash(self):
        saved = dict(ui_theme.FONT_REGISTRATION)
        try:
            missing = ROOT / "tests" / "__no_such_fonts_directory__"
            result = ui_theme.register_bundled_fonts(missing)
            self.assertFalse(result)
            self.assertFalse(ui_theme.FONT_REGISTRATION["inter"])
            self.assertFalse(ui_theme.FONT_REGISTRATION["dm_mono"])
        finally:
            ui_theme.FONT_REGISTRATION.clear()
            ui_theme.FONT_REGISTRATION.update(saved)

    def test_import_without_assets_falls_back_safely(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "ui_theme.py"
            shutil.copy2(ROOT / "ui_theme.py", target)
            script = (
                "import sys; sys.path.insert(0, r'%s'); "
                "import ui_theme; T = ui_theme.Theme; "
                "families = {v[0] for k, v in vars(T).items() "
                "if k.startswith('FONT_') and isinstance(v, tuple)}; "
                "print(T.FONT_FAMILY + '|' + ','.join(sorted(families)))"
            ) % temp_dir
            completed = subprocess.run(
                [sys.executable, "-c", script],
                cwd=temp_dir,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            lines = completed.stdout.strip().splitlines()
            self.assertTrue(lines)
            family, families = lines[-1].split("|", 1)
            self.assertEqual(family, "Segoe UI")
            self.assertEqual(set(families.split(",")), {"Segoe UI", "Consolas"})
            self.assertNotIn("Traceback", completed.stderr)


if __name__ == "__main__":
    unittest.main()
