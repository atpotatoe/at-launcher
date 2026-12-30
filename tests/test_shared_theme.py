"""Settings > Appearance: accent and tone validation, the tone table the page reads, and the saved settings."""

import unittest

from atlauncher_app.models import AppSettings
from atlauncher_shared.theme import (
    DEFAULT_ACCENT,
    DEFAULT_TONE,
    TONES,
    hex_to_channels,
    normalize_accent,
    normalize_tone,
    tone_table,
    window_background,
    window_background_hex,
)


class ThemeValidationTests(unittest.TestCase):
    def test_accent_hex_is_kept_in_upper_case(self):
        self.assertEqual(normalize_accent("#965fd4"), "#965FD4")
        self.assertEqual(normalize_accent("  #22C55E "), "#22C55E")

    def test_bad_accent_falls_back_to_blue(self):
        for bad in ("", None, "blue", "#12345", "#1234567", "#GGGGGG", "url(x)", "#123456;color:red"):
            self.assertEqual(normalize_accent(bad), DEFAULT_ACCENT, bad)

    def test_tone(self):
        self.assertEqual(normalize_tone("OLED"), "oled")
        self.assertEqual(normalize_tone("neon"), DEFAULT_TONE)
        self.assertEqual(normalize_tone(None), DEFAULT_TONE)


class ToneTableTests(unittest.TestCase):
    def test_every_tone_has_every_variable(self):
        table = tone_table()
        self.assertEqual(set(table), set(TONES))
        keys = set(table[DEFAULT_TONE])
        self.assertIn("--at-surface", keys)
        for name, vars_ in table.items():
            self.assertEqual(set(vars_), keys, name)

    def test_channels_format(self):
        self.assertEqual(hex_to_channels("#3B82F6"), "59 130 246")
        self.assertEqual(tone_table()["graphite"]["--at-surface"], "15 17 20")

    def test_graphite_matches_the_stylesheet_defaults(self):
        # packaging/tailwind.input.css puts these same values on :root
        self.assertEqual(TONES["graphite"]["surface-low"], "#16191E")
        self.assertEqual(TONES["graphite"]["surface-container"], "#1E2229")

    def test_window_background(self):
        self.assertEqual(window_background_hex("oled"), "#000000")
        self.assertEqual(window_background("oled"), (0.0, 0.0, 0.0))
        r, g, b = window_background("unknown")
        self.assertAlmostEqual(r, 15 / 255)


class SettingsTests(unittest.TestCase):
    def test_defaults_and_round_trip(self):
        s = AppSettings()
        self.assertEqual((s.theme_accent, s.theme_tone, s.games_dir), ("#3B82F6", "graphite", ""))
        back = AppSettings.from_dict({**s.to_dict(), "theme_accent": "#ec4899", "theme_tone": "warm", "games_dir": "/x"})
        self.assertEqual((back.theme_accent, back.theme_tone, back.games_dir), ("#EC4899", "warm", "/x"))

    def test_bad_saved_values_are_repaired(self):
        s = AppSettings.from_dict({"theme_accent": "red", "theme_tone": "neon"})
        self.assertEqual((s.theme_accent, s.theme_tone), (DEFAULT_ACCENT, DEFAULT_TONE))


if __name__ == "__main__":
    unittest.main()
