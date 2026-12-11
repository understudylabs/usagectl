import io
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from usagectl import persona, persona_card as card, persona_social as social


class LinksTest(unittest.TestCase):
    def test_claim_is_omitted_until_configured(self):
        self.assertEqual(persona._hoodie_line("Cello", "local"), "")
        with patch.object(persona, "HOODIE_URL", ""):
            self.assertEqual(persona._hoodie_line("Cello", "local"), "")

    def test_claim_source_and_instrument_anchor(self):
        with patch.object(persona, "HOODIE_URL", "https://claim.example/hoodie"):
            for source, expected in social.SOURCES.items():
                for instrument, _ in card.TYPES.values():
                    line = persona._hoodie_line(instrument, source)
                    self.assertEqual(line, "Claim a limited edition anti ai ai club hoodie: "
                                     f"https://claim.example/hoodie?from={expected}#{social.slug(instrument)}\n")

    def test_public_link_contract_for_every_instrument_and_source(self):
        for code, (instrument, _) in card.TYPES.items():
            for source, expected in social.SOURCES.items():
                url = urlsplit(social.share_url(code, source))
                self.assertEqual(url.path, "/c")
                self.assertEqual(parse_qs(url.query), {"i": [social.slug(instrument)],
                                                      "t": [code], "from": [expected]})
                self.assertEqual(url.fragment, "")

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
        self.assertEqual(text, "I'm a 🎻 Cello in the band. Which instrument are you?")
        link = social.share_url("BPCM", "codex", [0, 100, 35, 8])
        query = parse_qs(urlsplit(social.editor_url("x", text, link)).query)
        self.assertEqual(query, {"text": [text], "url": [link]})
        self.assertEqual(parse_qs(urlsplit(social.editor_url("linkedin", text, link)).query),
                         {"shareActive": ["true"], "text": [text + " " + link]})
        self.assertEqual(parse_qs(urlsplit(social.editor_url("linkedin", text, link, linkedin_fallback=True)).query),
                         {"url": [link]})
        self.assertEqual(parse_qs(urlsplit(social.editor_url("x", text)).query), {"text": [text]})
        self.assertNotIn("url=", social.editor_url("linkedin", text))

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_linkedin_copies_text_and_opens_editor_without_posting(self, run):
        out = io.StringIO()
        social.open_editor("BPCM", "claude", "linkedin", Path("unused.png"), out, linkedin_fallback=True)
        self.assertEqual(run.call_args_list[0].args[0], ["pbcopy"])
        self.assertEqual(run.call_args_list[0].kwargs["input"].decode(), social.post_text("BPCM"))
        self.assertEqual(run.call_args_list[1].args[0][0], "open")
        self.assertIn("nothing has been posted", out.getvalue())

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_linkedin_prefills_the_composer_without_changing_clipboard(self, run):
        social.open_editor("BPCM", "claude", "linkedin", Path("unused.png"), io.StringIO())
        self.assertEqual(run.call_count, 1)
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], "open")
        fields = parse_qs(urlsplit(argv[1]).query)
        self.assertEqual(fields["shareActive"], ["true"])
        self.assertIn(social.post_text("BPCM"), fields["text"][0])

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_image_fallback_copies_png_without_a_link(self, run):
        out = io.StringIO()
        path = Path(__file__)
        social.open_editor("BPFS", "codex", "x", path, out, image_only=True)
        self.assertEqual(run.call_args_list[0].args[0][0], "osascript")
        self.assertEqual(run.call_args_list[0].args[0][-1], str(path))
        self.assertEqual(len(run.call_args_list), 2)
        self.assertNotIn("url", parse_qs(urlsplit(run.call_args_list[1].args[0][1]).query))
        self.assertIn("Cmd+V", out.getvalue())

    @patch.object(social.sys, "platform", "darwin")
    @patch.object(social.subprocess, "run")
    def test_x_copies_the_standard_card_and_keeps_the_published_link(self, run):
        out = io.StringIO()
        link = social.SHARE_BASE + "/p/random-card"
        social.open_editor("BPCM", "codex", "x", Path(__file__), out, share_link=link)
        self.assertEqual(run.call_args_list[0].args[0][0], "osascript")
        self.assertEqual(parse_qs(urlsplit(run.call_args_list[1].args[0][1]).query)["url"], [link])
        self.assertIn("Share link: " + link, out.getvalue())
        self.assertIn("Cmd+V", out.getvalue())


if __name__ == "__main__":
    unittest.main()
