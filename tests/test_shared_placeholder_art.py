"""Generated covers for games without artwork: layout, escaping and the Linux app's badges."""

import unittest
import xml.etree.ElementTree as ET

from atlauncher_app.core.artwork import ArtworkManager
from atlauncher_app.models import GameDef
from atlauncher_shared.placeholder_art import initials, placeholder_svg, wrap_title

SVG_NS = "{http://www.w3.org/2000/svg}"


def texts(svg: str) -> list[str]:
    root = ET.fromstring(svg)
    return [el.text or "" for el in root.iter(f"{SVG_NS}text")]


class WrapTitleTests(unittest.TestCase):
    def test_short_name_stays_on_one_line(self):
        self.assertEqual(wrap_title("Celeste"), ["Celeste"])

    def test_words_wrap_at_the_width(self):
        self.assertEqual(wrap_title("Friday Night Funkin Psych Engine"), ["Friday Night", "Funkin Psych", "Engine"])

    def test_long_single_word_is_cut(self):
        lines = wrap_title("Supercalifragilistic")
        self.assertEqual(lines[0], "Supercalifrag")
        self.assertTrue(all(len(line) <= 13 for line in lines))

    def test_too_many_lines_end_with_an_ellipsis(self):
        lines = wrap_title("one two three four five six seven eight nine ten eleven twelve")
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[-1].endswith("…"))

    def test_empty_name_has_a_fallback(self):
        self.assertEqual(wrap_title(""), ["Game"])

    def test_initials(self):
        self.assertEqual(initials("Hollow Knight"), "HK")
        self.assertEqual(initials("celeste"), "CE")


class PlaceholderSvgTests(unittest.TestCase):
    def test_cover_is_2_by_3_with_title_and_badges(self):
        svg = placeholder_svg("My Engine Build", "cover", "Proton 9", "Standalone")
        root = ET.fromstring(svg)
        self.assertEqual(root.get("viewBox"), "0 0 600 900")
        found = texts(svg)
        self.assertIn("My Engine", found)
        self.assertIn("Build", found)
        self.assertIn("Proton 9", found)
        self.assertIn("Standalone", found)

    def test_cover_without_badges(self):
        found = texts(placeholder_svg("Game", "cover"))
        self.assertEqual(found, ["Game"])

    def test_names_are_escaped(self):
        svg = placeholder_svg('Tom & "Jerry" <3', "cover", "Wine", "Steam")
        self.assertIn('Tom & "Jerry"', " ".join(texts(svg)))  # Parsed back, so the SVG stayed valid

    def test_hero_and_icon_sizes(self):
        self.assertEqual(ET.fromstring(placeholder_svg("Game", "hero")).get("viewBox"), "0 0 1920 620")
        icon = placeholder_svg("Hollow Knight", "icon")
        self.assertEqual(ET.fromstring(icon).get("viewBox"), "0 0 128 128")
        self.assertEqual(texts(icon), ["HK"])

    def test_same_name_same_art_and_names_differ(self):
        self.assertEqual(placeholder_svg("Alpha", "cover"), placeholder_svg("Alpha", "cover"))
        self.assertNotEqual(placeholder_svg("Alpha", "hero"), placeholder_svg("Omega Zeta", "hero"))

    def test_no_blue_accent(self):
        # Blue is reserved for Play and progress; generated art stays neutral
        self.assertNotIn("#3B82F6", placeholder_svg("Game", "cover", "Proton", "Steam").upper())


class LinuxBadgeTests(unittest.TestCase):
    def badges(self, **kw):
        game = GameDef(slug="x", name="Local Game", **kw)
        return texts(ArtworkManager._generate_placeholder_svg(game, "cover"))[-2:]

    def test_local_windows_game_runs_on_proton(self):
        self.assertEqual(self.badges(origin="local", is_windows_game=True), ["Proton", "Standalone"])

    def test_native_build(self):
        self.assertEqual(self.badges(origin="local", is_windows_game=False), ["Linux", "Standalone"])

    def test_wine_runner(self):
        self.assertEqual(self.badges(origin="local", runner="wine"), ["Wine", "Standalone"])

    def test_steam_game(self):
        self.assertEqual(self.badges(steam_appid="10"), ["Proton", "Steam"])


if __name__ == "__main__":
    unittest.main()
