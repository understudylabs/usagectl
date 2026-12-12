import io
import unittest
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from usagectl import persona_card as card, persona_copy as words, persona_social as social


class LinksTest(unittest.TestCase):
    def test_post_text_adds_only_the_tags_supported_by_each_editor(self):
        instrument = "EPFM"
        base = social.post_text(instrument)
        self.assertEqual(social.post_text(instrument, "x"), base + " via @orchestradotai #whatinstrumentareyou")
        self.assertEqual(social.post_text(instrument, "linkedin"), base + " #whatinstrumentareyou")
        with patch.object(words, "ORCHESTRA_X_HANDLE", "@Example"), patch.object(words, "SHARE_HASHTAG", "#ExampleTag"):
            self.assertEqual(social.post_text(instrument, "x"), base + " via @Example #ExampleTag")
            self.assertEqual(social.post_text(instrument, "linkedin"), base + " #ExampleTag")
            self.assertEqual(social.post_text(instrument), base)
        with patch.object(words, "ORCHESTRA_X_HANDLE", ""), patch.object(words, "SHARE_HASHTAG", ""):
            self.assertEqual(social.post_text(instrument, "x"), base)
            self.assertEqual(social.post_text(instrument, "linkedin"), base)

    def test_public_link_contract_for_every_instrument_and_source(self):
        for code, (instrument, _) in card.TYPES.items():
            for source, expected in social.SOURCES.items():
                url = urlsplit(social.share_url(code, source))
                self.assertEqual((url.scheme, url.netloc), ("https", "instruments.orchestra.ai"))
                self.assertEqual(url.path, "/c")
                self.assertEqual(parse_qs(url.query), {"i": [social.slug(instrument)],
                                                      "t": [code], "from": [expected], "m": ["instrument-local-v4"]})
                self.assertEqual(url.fragment, "")

    def test_public_link_keeps_an_explicit_v3_method(self):
        url = social.share_url("EPFM", "codex", [34, 21, 13, 60], method=card.V3_METHOD)
        self.assertEqual(parse_qs(urlsplit(url).query)["m"], ["instrument-local-v3"])
        with self.assertRaises(ValueError):
            social.share_url("EPFM", "codex", method="unknown")

    def test_scores_are_optional_and_strict(self):
        self.assertEqual(parse_qs(urlsplit(social.share_url("BPCM", "local", [0, 100, 35, 8])).query)["s"],
                         ["0,100,35,8"])
        for scores in ([True, 0, 0, 0], [-1, 0, 0, 0], [101, 0, 0, 0], [0, 0, 0], ["0"] * 4):
            with self.assertRaises(ValueError):
                social.share_url("BPCM", "local", scores)
        for code, source in (("<script>", "local"), ("BPCM", "other")):
            with self.assertRaises(ValueError):
                social.share_url(code, source)

    def test_post_editor_encodes_text_and_nested_url(self):
        text = social.post_text("BPCM")
        self.assertEqual(text, "I'm the 🎻 Cello: long, patient bows with the agent until the tone is exactly right. Which instrument are you?")
        link = social.share_url("BPCM", "codex", [0, 100, 35, 8])
        query = parse_qs(urlsplit(social.editor_url("x", text, link)).query)
        self.assertEqual(query, {"text": [text], "url": [link]})
        self.assertEqual(parse_qs(urlsplit(social.editor_url("linkedin", text, link)).query),
                         {"shareActive": ["true"], "text": [link + "\n\n" + text]})
        self.assertEqual(parse_qs(urlsplit(social.editor_url("linkedin", text, link, linkedin_fallback=True)).query),
                         {"url": [link]})
        self.assertEqual(parse_qs(urlsplit(social.editor_url("x", text)).query), {"text": [text]})
        self.assertNotIn("url=", social.editor_url("linkedin", text))

    def test_each_post_uses_its_card_punchline_and_fits_x_with_a_link(self):
        for code, (instrument, punchline) in card.TYPES.items():
            text = social.post_text(code)
            self.assertEqual(text, f"I'm the {social.EMOJI[code]} {instrument}: {punchline.lower()} Which instrument are you?")
            # UTF-16 units conservatively count our emoji as two; X counts URLs as 23.
            self.assertLessEqual(len(social.post_text(code, "x").encode("utf-16-le")) // 2 + 1 + 23, 280)

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_linkedin_copies_text_and_opens_editor_without_posting(self, run):
        out = io.StringIO()
        social.open_editor("BPCM", "claude", "linkedin", Path("unused.png"), out, linkedin_fallback=True)
        self.assertEqual(run.call_args_list[0].args[0], ["pbcopy"])
        self.assertEqual(run.call_args_list[0].kwargs["input"].decode(), social.post_text("BPCM", "linkedin"))
        self.assertEqual(run.call_args_list[1].args[0][0], "open")
        self.assertIn("Post editor URL: " + run.call_args_list[1].args[0][1], out.getvalue())
        self.assertIn("nothing has been posted", out.getvalue())

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_linkedin_prefills_the_composer_without_changing_clipboard(self, run):
        out = io.StringIO()
        social.open_editor("BPCM", "claude", "linkedin", Path("unused.png"), out)
        self.assertEqual(run.call_count, 1)
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], "open")
        fields = parse_qs(urlsplit(argv[1]).query)
        self.assertEqual(fields["shareActive"], ["true"])
        self.assertEqual(fields["text"], [social.share_url("BPCM", "claude") + "\n\n" +
                                          social.post_text("BPCM") + " #whatinstrumentareyou"])
        self.assertIn(words.PNG_ATTACHMENT.format(path=card.png_path("BPCM", theme="blue")), out.getvalue())

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_linkedin_post_surfaces_selected_theme_png_path(self, run):
        for theme in card.THEMES:
            with self.subTest(theme=theme):
                out = io.StringIO()
                social.open_editor("BPCM", "claude", "linkedin", Path("unused.png"), out, theme=theme)
                self.assertIn(words.PNG_ATTACHMENT.format(path=card.png_path("BPCM", theme=theme)), out.getvalue())
                fallback_out = io.StringIO()
                social.open_editor("BPCM", "claude", "linkedin", Path("unused.png"), fallback_out,
                                   linkedin_fallback=True, theme=theme)
                self.assertIn(words.PNG_ATTACHMENT.format(path=card.png_path("BPCM", theme=theme)),
                              fallback_out.getvalue())

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_image_fallback_copies_png_without_a_link(self, run):
        out = io.StringIO()
        path = Path(__file__)
        social.open_editor("BPFS", "codex", "x", path, out, image_only=True)
        self.assertEqual(run.call_args_list[0].args[0][0], "osascript")
        self.assertNotEqual(run.call_args_list[0].args[0][-1], str(path))
        self.assertEqual(len(run.call_args_list), 1)
        self.assertIn("No browser opened", out.getvalue())
        self.assertIn("Cmd+V", out.getvalue())

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_x_copies_the_standard_card_and_keeps_the_published_link(self, run):
        out = io.StringIO()
        link = social.SHARE_BASE + "/tavok"
        social.open_editor("BPCM", "codex", "x", Path(__file__), out, share_link=link)
        self.assertEqual(run.call_args_list[0].args[0][0], "osascript")
        fields = parse_qs(urlsplit(run.call_args_list[1].args[0][1]).query)
        self.assertEqual(fields["url"], [link])
        self.assertEqual(fields["text"], [social.post_text("BPCM") + " via @orchestradotai #whatinstrumentareyou"])
        self.assertIn("Share link: " + link, out.getvalue())
        self.assertIn("Cmd+V", out.getvalue())

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    @patch.object(social, "copy_png", side_effect=OSError("unavailable clipboard"))
    def test_x_still_opens_the_editor_if_image_copy_fails(self, copy, run):
        out = io.StringIO()
        social.open_editor("BPCM", "codex", "x", Path(__file__), out)
        copy.assert_called_once_with("BPCM", theme="blue")
        self.assertEqual(run.call_args.args[0][0], "open")
        self.assertIn(words.PNG_ATTACHMENT.format(path=card.png_path("BPCM")), out.getvalue())
        self.assertNotIn(words.EDITOR_PNG_COPIED, out.getvalue())

    @patch.object(social.sys, "platform", "darwin")
    def test_replaced_or_symlinked_saved_png_is_never_copied(self):
        with tempfile.TemporaryDirectory() as folder:
            private = Path(folder) / "private.png"
            private.write_bytes(b"private screenshot")
            saved = Path(folder) / "card.png"
            saved.symlink_to(private)
            copied = []

            def capture(argv, **kwargs):
                if argv[0] == "osascript":
                    path = Path(argv[-1])
                    copied.append(path.read_bytes())
                    self.assertFalse(path.is_symlink())
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

            with patch.object(social.subprocess, "run", side_effect=capture):
                social.open_editor("BPCS", "local", "x", saved, io.StringIO())
                saved.unlink()
                saved.write_bytes(b"another private screenshot")
                social.open_editor("BPCS", "local", "x", saved, io.StringIO())
            self.assertEqual(copied, [card.png("BPCS")] * 2)
            self.assertEqual(private.read_bytes(), b"private screenshot")

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_packaged_asset_symlinks_are_rejected(self, run):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / "persona-cards" / "white").mkdir(parents=True)
            private = data / "private.png"
            private.write_bytes(b"private")
            (data / "persona-cards/BPCS.png").symlink_to(private)
            (data / "persona-cards/white/BPCS.png").symlink_to(private)
            with patch.object(card, "DATA", data):
                with self.assertRaises(ValueError):
                    social.copy_png("BPCS")
                with self.assertRaises(ValueError):
                    social.copy_png("BPCS", theme="white")
        run.assert_not_called()

    @patch.object(social.sys, "platform", "linux")
    @patch.object(social.subprocess, "run")
    def test_white_theme_uses_white_standard_asset_path(self, run):
        out = io.StringIO()
        social.local_card("EPCM", out, theme="white")
        self.assertIn(str(card.png_path("EPCM", theme="white")), out.getvalue())
        run.assert_not_called()

    @patch.object(social.sys, "platform", "linux")
    @patch.object(social.subprocess, "run")
    def test_linux_x_opens_editor_with_manual_standard_asset_path(self, run):
        out = io.StringIO()
        social.open_editor("BPCM", "local", "x", Path("untrusted.png"), out)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][0], "xdg-open")
        self.assertIn(str(card.png_path("BPCM")), out.getvalue())
        run.reset_mock()
        social.open_editor("BPCM", "local", "x", Path("untrusted.png"), out, image_only=True)
        run.assert_not_called()
        self.assertIn("No browser opened", out.getvalue())

    @patch.object(social.sys, "platform", "win32")
    @patch.object(social.os, "startfile", create=True)
    def test_windows_x_opens_default_browser_without_a_clipboard(self, start):
        out = io.StringIO()
        social.open_editor("BPCM", "local", "x", Path("untrusted.png"), out)
        self.assertTrue(start.call_args.args[0].startswith("https://x.com/intent/post?"))
        self.assertIn(str(card.png_path("BPCM")), out.getvalue())

    def test_null_controller_is_encoded_without_changing_other_raw_shares(self):
        self.assertEqual(parse_qs(urlsplit(social.share_url("BPCM", "local", [70, 20, None, 80])).query)["s"],
                         ["70,20,null,80"])
        for scores in ([None, 20, 30, 80], [70, None, 30, 80], [70, 20, 30, None]):
            with self.assertRaises(ValueError):
                social.share_url("BPCM", "local", scores)


if __name__ == "__main__":
    unittest.main()
