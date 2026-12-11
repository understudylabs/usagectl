import io
import json
import socket
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from tests.test_persona import NOW, Terminal, write_sessions
from usagectl import cli, persona_card as card, persona_publish as publisher, persona_social as social


class PublishTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.env = {"HOME": str(self.home)}
        write_sessions(self.home, 20)
        with patch.object(card, "open_local"):
            self.assertEqual(self.command("persona", stdin="yes\n", terminal=True)[0], 0)

    def command(self, *args, stdin="", terminal=False):
        out, err = io.StringIO(), io.StringIO()
        status = cli.main(list(args), env=self.env, now=NOW, out=out, err=err,
                          stdin=Terminal(stdin) if terminal else io.StringIO(stdin))
        return status, out.getvalue(), err.getvalue()

    def test_payload_is_only_approved_public_fields(self):
        self.assertEqual(publisher.payload("BPCS", "claude", name="  QA\x00 Name  ", location=" Paris "),
                         {"instrument": "violin", "type": "BPCS", "from": "claude-code",
                          "name": "QA Name", "location": "Paris"})
        self.assertEqual(publisher.payload("BPCM", "codex", [0, 100, 35, 8])["scores"], [0, 100, 35, 8])
        for value in ("x" * 41, "https://example.com", "www.example.com", "example.com", "<b>Alice</b>"):
            with self.assertRaises(ValueError):
                publisher.payload("BPCM", "local", name=value)
        self.assertNotIn("name", publisher.payload("BPCM", "local", name="   "))

    @patch.object(publisher, "build_opener")
    def test_preview_and_piped_consent_make_no_request(self, opener):
        with patch.object(socket, "socket", side_effect=AssertionError("network")):
            status, preview, error = self.command("persona", "publish", "--name", "QA", "--preview")
            self.assertEqual((status, error), (0, ""))
            self.assertEqual(json.loads(preview[preview.index("{"):]),
                             {"instrument": "violin", "type": "BPCS", "from": "terminal", "name": "QA"})
            result = self.command("persona", "publish", stdin="yes\n")
            self.assertIn("piped consent is not accepted", result[2])
            self.assertIn("Nothing published", result[1])
        opener.assert_not_called()

    @patch.object(publisher, "build_opener")
    def test_publish_receipt_is_private_and_never_prints_token(self, opener):
        token = "made-up-delete-token-for-tests"
        response = opener.return_value.open.return_value.__enter__.return_value
        response.read.return_value = json.dumps({"id": "test-card", "url": social.SHARE_BASE + "/p/test-card",
                                               "delete_token": token}).encode()
        status, output, error = self.command("persona", "publish", "--confirm")
        self.assertEqual((status, error), (0, ""))
        self.assertIn("/p/test-card", output)
        self.assertNotIn(token, output)
        path = self.home / ".usagectl-persona/published/test-card.json"
        self.assertEqual(json.loads(path.read_text())["delete_token"], token)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(json.loads(request.data), {"instrument": "violin", "type": "BPCS", "from": "terminal"})
        with patch.object(social, "open_editor", return_value=0) as editor:
            self.assertEqual(self.command("persona", "post", "--to", "x", "--published", "test-card")[0], 0)
            self.assertEqual(editor.call_args.kwargs["share_link"], social.SHARE_BASE + "/p/test-card")
        self.assertEqual(self.command("persona", "unpublish")[0], 0)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_method(), "DELETE")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + token)
        self.assertFalse(path.exists())

    @patch.object(publisher, "build_opener")
    def test_failure_preserves_deletion_receipt_and_does_not_retry_publish(self, opener):
        receipt = {"id": "test-card", "url": social.SHARE_BASE + "/p/test-card",
                   "delete_token": "made-up-delete-token-for-tests"}
        path = self.home / ".usagectl-persona/published/test-card.json"
        path.parent.mkdir(mode=0o700)
        path.write_text(json.dumps(receipt))
        opener.return_value.open.side_effect = URLError("offline")
        result = self.command("persona", "unpublish", "test-card")
        self.assertEqual(result[0], 1)
        self.assertTrue(path.exists())
        result = self.command("persona", "publish", "--confirm")
        self.assertEqual(result[0], 1)
        self.assertIn("do not retry automatically", result[2])
        self.assertEqual(opener.return_value.open.call_count, 2)

    @patch.object(publisher, "build_opener")
    def test_invalid_receipt_and_rate_limit_fail_without_echoing_server_content(self, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        for result in ([], {"id": "../escape", "delete_token": "token", "url": "https://other.example"}):
            response.read.return_value = json.dumps(result).encode()
            self.assertEqual(self.command("persona", "publish", "--confirm")[0], 1)
        opener.return_value.open.side_effect = HTTPError("https://example.invalid", 429, "private server content", {}, None)
        result = self.command("persona", "publish", "--confirm")
        self.assertEqual(result[0], 1)
        self.assertIn("HTTP 429", result[2])
        self.assertNotIn("private server content", result[2])
        self.assertIsNone(publisher._NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere.example"))


if __name__ == "__main__":
    unittest.main()
