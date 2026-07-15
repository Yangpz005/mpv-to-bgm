"""Unit tests for src.parser.parse_filename."""

import os
import sys
import unittest

# Ensure we can import from the plugin directory
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.join(os.path.dirname(_TEST_DIR), "scripts", "mpv-to-bgm")
sys.path.insert(0, _PLUGIN_DIR)
os.chdir(_PLUGIN_DIR)

from src.parser import parse_filename


class TestParseFilenameStandard(unittest.TestCase):
    """Standard filename parsing (with subtitle group tags, resolutions, etc.)."""

    def test_kirara_dungeon_meshi_s1_ep12(self):
        result = parse_filename("[Kirara] Dungeon Meshi S1 - 12 [1080p].mkv")
        self.assertEqual(result, ("Dungeon Meshi", "12", 1))

    def test_lowpower_kimetsu_s2_ep01(self):
        result = parse_filename("[LowPower] Kimetsu no Yaiba S2 - 01.mkv")
        self.assertEqual(result, ("Kimetsu no Yaiba", "01", 2))

    def test_mabors_frieren(self):
        result = parse_filename("[Mabors] Sousou no Frieren - 12 [1080p].mkv")
        self.assertEqual(result, ("Sousou no Frieren", "12", 1))

    def test_anime_name_dash_episode(self):
        result = parse_filename("[SubGroup] Anime Name - 12.5 [720p].mkv")
        self.assertEqual(result, ("Anime Name", "12.5", 1))

    def test_chinese_title(self):
        result = parse_filename("[xxx] 葬送的芙莉莲 - 12 [1080p].mkv")
        self.assertEqual(result, ("葬送的芙莉莲", "12", 1))

    def test_path_including_directory(self):
        """Full path should work — only the bare filename matters."""
        result = parse_filename("/some/path/[Tag] Show - 05 [1080p].mkv")
        self.assertEqual(result, ("Show", "05", 1))

    def test_bare_filename_no_extension(self):
        result = parse_filename("My Anime - 03")
        self.assertEqual(result, ("My Anime", "03", 1))


class TestSeasonDetection(unittest.TestCase):
    """Test season detection across different formats."""

    def test_s_prefix_single_digit(self):
        result = parse_filename("[Tag] Anime S1 - 01.mkv")
        self.assertEqual(result[2], 1)

    def test_s_prefix_two_digits(self):
        result = parse_filename("[Tag] Anime S02 - 05.mkv")
        self.assertEqual(result[2], 2)

    def test_s_suffix_after_english_title(self):
        result = parse_filename("Dungeon Meshi S2 EP03.mkv")
        self.assertEqual(result, ("Dungeon Meshi", "03", 2))

    def test_season_keyword(self):
        result = parse_filename("Some Anime Season 3 Ep01.mkv")
        self.assertEqual(result[2], 3)

    def test_nth_season(self):
        result = parse_filename("Another Anime 2nd Season - 10.mkv")
        self.assertEqual(result[2], 2)

    def test_japanese_season_marker(self):
        result = parse_filename("[Tag] Anime 第二季 - 04.mkv")
        self.assertEqual(result[2], 2)

    def test_default_season_when_absent(self):
        result = parse_filename("[Tag] Anime - 01.mkv")
        self.assertEqual(result[2], 1)


class TestEpisodeFormats(unittest.TestCase):
    """Test various episode number patterns."""

    def test_japanese_episode_话(self):
        result = parse_filename("[SubGroup] Anime Name 第12话.mkv")
        self.assertEqual(result, ("Anime Name", "12", 1))

    def test_japanese_episode_話(self):
        result = parse_filename("Anime Name 第12話.mkv")
        self.assertEqual(result, ("Anime Name", "12", 1))

    def test_japanese_episode_集(self):
        result = parse_filename("Anime Name 第05集.mkv")
        self.assertEqual(result, ("Anime Name", "05", 1))

    def test_ep_prefix(self):
        result = parse_filename("Dungeon Meshi S2 EP03.mkv")
        self.assertEqual(result[1], "03")

    def test_e_prefix_no_p(self):
        result = parse_filename("Show E01.mkv")
        self.assertEqual(result[1], "01")

    def test_hashtag(self):
        result = parse_filename("Anime #07.mkv")
        self.assertEqual(result[1], "07")

    def test_decimal_episode(self):
        result = parse_filename("[Tag] Anime - 12.5.mkv")
        self.assertEqual(result[1], "12.5")

    def test_dash_episode(self):
        result = parse_filename("[Tag] Anime - 23.mkv")
        self.assertEqual(result[1], "23")

    def test_standalone_two_digit(self):
        result = parse_filename("Anime 04.mkv")
        self.assertEqual(result[1], "04")

    def test_standalone_three_digit(self):
        """3-digit standalone numbers are valid episodes."""
        result = parse_filename("Anime 123.mkv")
        self.assertEqual(result[1], "123")


class TestIgnoreKeywords(unittest.TestCase):
    """Test that ignored keywords cause None return."""

    def setUp(self):
        self.keywords = ["NCED", "NCOP", "PV", "Menu", "总集篇", "SP"]

    def test_nced(self):
        self.assertIsNone(parse_filename("Anime NCED.mkv", self.keywords))

    def test_ncop_lowercase(self):
        self.assertIsNone(parse_filename("anime ncop.mkv", self.keywords))

    def test_pv(self):
        self.assertIsNone(parse_filename("Anime PV.mp4", self.keywords))

    def test_menu(self):
        self.assertIsNone(parse_filename("Menu - Main Menu.mkv", self.keywords))

    def test_chinese_ignore(self):
        self.assertIsNone(parse_filename("Anime 总集篇.mkv", self.keywords))

    def test_sp(self):
        self.assertIsNone(parse_filename("Anime SP.mkv", self.keywords))

    def test_no_ignore_keyword(self):
        result = parse_filename("Anime Normal Episode.mkv", self.keywords)
        self.assertIsNotNone(result)

    def test_sp_does_not_match_special(self):
        """'SP' keyword should NOT false-positive on 'Special'."""
        result = parse_filename("Anime Special.mkv", self.keywords)
        self.assertIsNotNone(result)
        self.assertEqual(result[1], "Special")

    def test_sp_as_word_only(self):
        """'SP' matched as a whole word only."""
        result = parse_filename("My SP Episode.mkv", self.keywords)
        self.assertIsNone(result)


class TestSpecialEpisodes(unittest.TestCase):
    """Test OVA, OAD, Special as episode identifiers."""

    def test_ova(self):
        result = parse_filename("[Tag] Anime OVA.mkv")
        self.assertEqual(result[1], "OVA")

    def test_oad(self):
        result = parse_filename("Anime OAD - Vol.1.mkv")
        self.assertEqual(result[1], "OAD")

    def test_special(self):
        result = parse_filename("Anime Special.mkv")
        self.assertEqual(result[1], "Special")

    def test_ova_uppercase_normalized(self):
        """Lowercase 'ova' should normalize to 'OVA'."""
        result = parse_filename("Anime ova.mkv")
        self.assertEqual(result[1], "OVA")


class TestTitleCleanup(unittest.TestCase):
    """Test that extracted titles are cleanly formatted."""

    def test_no_extra_spaces(self):
        """Multiple internal spaces should be collapsed."""
        result = parse_filename("[Tag]   Anime   Name   - 01.mkv")
        self.assertEqual(result[0], "Anime Name")

    def test_no_trailing_hyphen(self):
        """Trailing dash after title removal is stripped."""
        result = parse_filename("[Tag] Anime Name- 01.mkv")
        self.assertFalse(result[0].endswith("-"))

    def test_no_leading_underscore(self):
        result = parse_filename("_Anime Name - 01.mkv")
        self.assertFalse(result[0].startswith("_"))

    def test_cleanup_resolutions(self):
        """Resolution info should not appear in the title."""
        result = parse_filename("[Tag] Anime 1080p x264 BD - 01.mkv")
        self.assertNotIn("1080p", result[0])
        self.assertNotIn("x264", result[0])
        self.assertNotIn("BD", result[0])

    def test_cleanup_brackets(self):
        """Brackets and their content should be fully removed."""
        result = parse_filename("[SubGroup] [Inner] Anime - 01.mkv")
        self.assertNotIn("[", result[0])
        self.assertNotIn("]", result[0])


class TestEdgeCases(unittest.TestCase):
    """Boundary conditions and unusual inputs."""

    def test_no_episode_number(self):
        """No episode found — episode should be None."""
        result = parse_filename("Just a Title.mkv")
        self.assertIsNone(result[1])

    def test_empty_string(self):
        result = parse_filename("")
        self.assertEqual(result[0], "")
        self.assertIsNone(result[1])

    def test_numeric_only_filename(self):
        result = parse_filename("01.mkv")
        self.assertEqual(result[1], "01")

    def test_unicode_brackets(self):
        """Chinese-style brackets 【】 should also be removed."""
        result = parse_filename("【字幕组】Anime - 05.mkv")
        self.assertNotIn("【", result[0])
        self.assertNotIn("】", result[0])

    def test_webdl_source_tag(self):
        result = parse_filename("[Tag] Anime WEB-DL - 03.mkv")
        self.assertEqual(result[0], "Anime")

    def test_bdrip_source_tag(self):
        result = parse_filename("[Tag] Anime BDRip - 09.mkv")
        self.assertEqual(result[0], "Anime")

    def test_hevc_codec(self):
        result = parse_filename("[Tag] Anime x265 HEVC - 02.mkv")
        self.assertNotIn("HEVC", result[0])
        self.assertNotIn("x265", result[0])

    def test_custom_ignore_keywords(self):
        """User-supplied ignore list should be respected."""
        result = parse_filename("My Anime Episode.mkv", ignore_keywords=["Episode"])
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
