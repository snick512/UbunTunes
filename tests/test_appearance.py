from copy import deepcopy
import unittest

from ubuntunes_player.appearance import APPEARANCE_DEFAULTS, palette
from ubuntunes_player.config import normalize
from ubuntunes_player.gtk import Gtk
from ubuntunes_player.theme import css


class AppearanceTests(unittest.TestCase):
    def test_default_is_black_and_pink_with_a_working_light_mode(self):
        defaults = normalize({})
        self.assertEqual((defaults["theme"], defaults["accent"]), ("dark", "pink"))
        self.assertEqual(palette(defaults)["bg"], "#000000")
        self.assertEqual(palette(defaults)["accent"], "#f69bce")
        self.assertFalse(palette(defaults, system_light=True)["light"])
        self.assertTrue(palette(normalize({"theme": "light"}))["light"])
        self.assertEqual(normalize({"theme": "system", "accent": "green"})["accent"], "green")

    def test_custom_colors_override_theme_and_surfaces_follow_background_and_text(self):
        options = normalize({"theme": "dark", "background_color": "#231734", "surface_color": "#30203f",
            "text_color": "#f6dfff", "muted_text_color": "#be99ce", "accent_color": "#ee79bf"})
        colors = palette(options)
        self.assertEqual((colors["bg"], colors["panel"], colors["raised"], colors["ink"], colors["muted"], colors["accent"]),
                         ("#231734", "#30203f", "#30203f", "#f6dfff", "#be99ce", "#ee79bf"))
        light_background = palette(normalize({"background_color": "#ffffff"}))
        self.assertTrue(light_background["light"])
        self.assertEqual(light_background["ink"], "#202832")
        self.assertNotEqual(light_background["panel"], light_background["bg"])

    def test_font_size_scales_labels_headings_and_transport_while_escaping_family(self):
        stylesheet = css(normalize({"theme": "dark", "font_size": 21, "font_family": 'A "quoted" \\ font'}))
        self.assertIn("font-size: 21pt", stylesheet)
        self.assertIn("font-size: 48pt", stylesheet)
        self.assertIn('font-family: "A \\"quoted\\" \\\\ font"', stylesheet)
        provider = Gtk.CssProvider()
        provider.load_from_data(stylesheet.encode())

    def test_custom_styles_parse_in_both_modes_and_at_font_size_limits(self):
        for theme in ("dark", "light", "system"):
            for size in (6, 10.5, 18, 32):
                for system_light in (False, True):
                    options = normalize({"theme": theme, "font_size": size, "font_family": "DejaVu Sans",
                        "background_color": "#172131", "text_color": "#e0e7fd", "accent_color": "#f480c0"})
                    provider = Gtk.CssProvider()
                    provider.load_from_data(css(options, system_light).encode())

    def test_invalid_colors_and_fonts_are_rejected_without_css_injection(self):
        for change in ({"background_color": "red"}, {"text_color": "#abc"}, {"surface_color": "#ff00ff; color:red"},
                       {"font_family": "name\nrule"}, {"font_family": "name\fcontrol"}, {"font_size": 0},
                       {"font_size": True}, {"font_size": float("inf")}, {"font_size": 50}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize(change)
        self.assertEqual(normalize({"text_color": "#AbCdEf"})["text_color"], "#abcdef")

    def test_empty_overrides_restore_the_selected_theme(self):
        options = normalize({"theme": "light", "accent": "purple", "text_color": "#ff0000", "font_size": 22})
        options.update(deepcopy(APPEARANCE_DEFAULTS))
        defaults = normalize({"theme": "light", "accent": "purple"})
        self.assertEqual(css(options), css(defaults))
