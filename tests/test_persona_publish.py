import io
import json
import os
import re
import socket
import stat
import tempfile
import unittest
from http.client import BadStatusLine, IncompleteRead
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from tests.test_persona import NOW, Terminal, write_sessions
from usagectl import __version__, cli, persona, persona_card as card, persona_copy as words
from usagectl import persona_publish as publisher, persona_social as social


class PublishTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.env = {"HOME": str(self.home)}
        write_sessions(self.home, 20)
        self.assertEqual(self.command("persona", stdin="yes\n", terminal=True)[0], 0)

    def command(self, *args, stdin="", terminal=False):
        out, err = io.StringIO(), io.StringIO()
        status = cli.main(list(args), env=self.env, now=NOW, out=out, err=err,
                          stdin=Terminal(stdin) if terminal else io.StringIO(stdin))
        return status, out.getvalue(), err.getvalue()

    def confirm(self, *options):
        status, preview, error = self.command("persona", "publish", *options, "--preview")
        self.assertEqual((status, error), (0, ""))
        receipt = re.search(r"Preview receipt: (\w+)", preview)[1]
        return self.command("persona", "publish", *options, "--confirm", receipt)

    def published_response(self, opener, identifier, url, status=201):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = status

        def read(_):
            request = opener.return_value.open.call_args.args[0]
            if request.get_method() == "DELETE":
                return b""
            return json.dumps({"id": identifier, "url": url,
                               "delete_token": json.loads(request.data)["delete_token"]}).encode()

        response.read.side_effect = read
        return response

    def test_payload_is_only_approved_public_fields(self):
        self.assertEqual(publisher.payload("BPCS", "claude", name="  QA\x00 Name  ", location=" Paris "),
                         {"instrument": "violin", "type": "BPCS", "from": "claude-code",
                          "method": "instrument-local-v4", "name": "QA Name", "location": "Paris"})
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
            fields, consumed = json.JSONDecoder().raw_decode(preview, preview.index("{"))
            self.assertEqual(fields,
                             {"instrument": "violin", "type": "BPCS", "from": "terminal",
                              "method": "instrument-local-v4", "scores": [100, 0, 100, 0], "name": "QA", "midturn": 100})
            self.assertIn("sent to https://instruments.orchestra.ai:", preview)
            self.assertEqual(preview[consumed:].strip(),
                             "Stepped in or typed while the agent worked: 100% of multi-message sessions "
                             "(stored to set a future line, never shown on your card).")
            self.assertNotIn("delete_token", preview)
            self.assertNotIn("request_id", preview)
            result = self.command("persona", "publish", stdin="yes\n")
            self.assertIn("piped consent is not accepted", result[2])
            self.assertIn("Nothing published", result[1])
        opener.assert_not_called()

    @patch.object(publisher, "build_opener")
    def test_terminal_publish_asks_whether_to_add_a_name(self, opener):
        self.published_response(opener, "tavok", social.SHARE_BASE + "/tavok")
        status, output, error = self.command("persona", "publish", stdin="3\n", terminal=True)
        self.assertEqual(status, 0)
        self.assertIn("Publish your card?", error)
        self.assertIn("Nothing published", output)
        opener.assert_not_called()
        status, output, error = self.command("persona", "publish", stdin="2\nAvery Example, Paris\n1\n",
                                             terminal=True)
        self.assertEqual(status, 0)
        self.assertIn(words.PROFILE_QUESTION, error)
        body = json.loads(opener.return_value.open.call_args.args[0].data)
        self.assertEqual((body["name"], body["location"]), ("Avery Example", "Paris"))
        self.assertIn("Published card: https://instruments.orchestra.ai/tavok", output)

    @patch.object(publisher, "build_opener")
    def test_publish_receipt_is_private_and_never_prints_token(self, opener):
        response = self.published_response(opener, "tavok", social.SHARE_BASE + "/tavok")
        status, output, error = self.confirm()
        self.assertEqual((status, error), (0, ""))
        self.assertIn("Published card: https://instruments.orchestra.ai/tavok", output)
        self.assertIn(f"Remove it with: uvx usagectl@{__version__} persona unpublish -- tavok", output)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "https://instruments.orchestra.ai/api/publish")
        body = json.loads(request.data)
        token = body.pop("delete_token")
        self.assertRegex(token, r"^[A-Za-z0-9._~-]{43,128}$")
        self.assertRegex(body.pop("request_id"), r"^[A-Za-z0-9_-]{22,64}$")
        self.assertEqual(body, {"instrument": "violin", "type": "BPCS", "from": "terminal",
                                "method": "instrument-local-v4", "scores": [100, 0, 100, 0], "midturn": 100})
        self.assertNotIn(token, output + error)
        path = self.home / ".usagectl-persona/published/tavok.json"
        self.assertEqual(json.loads(path.read_text())["delete_token"], token)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(list(path.parent.glob("*.pending")), [])
        opener.assert_called_with(publisher._NoRedirect)
        issued = social.SHARE_BASE
        with patch.object(social, "SHARE_BASE", "https://next.example.invalid"):
            with patch.object(social, "open_editor", return_value=0) as editor:
                self.assertEqual(self.command("persona", "post", "--to", "x", "--published", "tavok")[0], 0)
                self.assertEqual(editor.call_args.kwargs["share_link"], issued + "/tavok")
            response.status = 204
            response.geturl.return_value = issued + "/api/publish/tavok"
            self.assertEqual(self.command("persona", "unpublish")[0], 0)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_method(), "DELETE")
        self.assertEqual(request.full_url, issued + "/api/publish/tavok")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + token)
        self.assertFalse(path.exists())

    @patch.object(publisher, "build_opener")
    def test_preview_addresses_keep_working_for_publication_sharing_and_removal(self, opener):
        origin = "https://orchestra-instrument-preview.vercel.app"
        for identifier in ("mizel", "ABcdEF12_34-567890Test"):
            with self.subTest(identifier=identifier):
                url = origin + "/p/" + identifier
                response = self.published_response(opener, identifier, url)
                status, output, error = self.confirm()
                self.assertEqual((status, error), (0, ""))
                self.assertIn("Published card: " + url, output)
                with patch.object(social, "open_editor", return_value=0) as editor:
                    self.assertEqual(self.command("persona", "post", "--to", "x", "--published", identifier)[0], 0)
                    self.assertEqual(editor.call_args.kwargs["share_link"], url)
                response.status = 204
                response.geturl.return_value = origin + "/api/publish/" + identifier
                self.assertEqual(self.command("persona", "unpublish", identifier)[0], 0)
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual((request.get_method(), request.full_url), ("DELETE", response.geturl.return_value))
                self.assertFalse(persona._publication_path(self.home, identifier).exists())

    @patch.object(publisher, "build_opener")
    def test_publication_response_addresses(self, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 201
        fields = publisher.payload("BPCS", "local")
        pending = publisher.pending_receipt()
        for identifier, url, valid in (("a2b3c", social.SHARE_BASE + "/a2b3c", True),
                                       ("tavok", "https://Instruments.Orchestra.AI/tavok/", True),
                                       ("mizel", "https://ORCHESTRA-INSTRUMENT-PREVIEW.VERCEL.APP/p/mizel/", True),
                                       ("abcd", social.SHARE_BASE + "/abcd", False),
                                       ("abcdef", social.SHARE_BASE + "/abcdef", False),
                                       ("ab_cd", social.SHARE_BASE + "/ab_cd", False),
                                       ("tavok", social.SHARE_BASE + "/p/tavok", False),
                                       ("tavok", social.SHARE_BASE + "/tavok?ref=test", False),
                                       ("tavok", social.SHARE_BASE + "/tavok#start", False),
                                       ("tavok", social.SHARE_BASE + "/TAVOK", False),
                                       ("tavok", social.SHARE_BASE + "/tavok//", False),
                                       ("tavok", social.SHARE_BASE + ":443/tavok", False),
                                       ("tavok", "http://instruments.orchestra.ai/tavok", False),
                                       ("tavok", "https://demo@instruments.orchestra.ai/tavok", False),
                                       ("tavok", "https://instruments.orchestra.ai.example/tavok", False),
                                       ("tavok", "\thttps://instruments.orchestra.ai/tavok", False),
                                       ("tavok", social.SHARE_BASE + "/mizel", False)):
            with self.subTest(identifier=identifier, url=url):
                response.read.return_value = json.dumps({"id": identifier, "url": url,
                                                         "delete_token": pending["delete_token"]}).encode()
                if valid:
                    self.assertEqual(publisher.publish(fields, pending)["url"], url)
                else:
                    with self.assertRaisesRegex(ValueError, "Could not confirm publication"):
                        publisher.publish(fields, pending)

    def save_deletion_receipt(self, url):
        receipt = {"id": "test-card", "url": url, "delete_token": "made-up-delete-token-for-tests"}
        path = self.home / ".usagectl-persona/published/test-card.json"
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.write_text(json.dumps(receipt))
        return path

    def save_pending_receipt(self):
        receipt = publisher.pending_receipt()
        path = persona._pending_publication_path(self.home, receipt["request_id"])
        path.parent.mkdir(mode=0o700, exist_ok=True)
        persona._save(path, receipt)
        return path, receipt["origin"] + "/api/publish/by-request/" + receipt["request_id"]

    @patch.object(publisher, "build_opener")
    def test_only_a_not_found_response_from_the_issuing_origin_removes_the_receipt(self, opener):
        origin = "https://issued.example.invalid:8443"
        for response_origin, code, success in ((origin, 404, True), ("https://issued.example.invalid", 404, False),
                                               ("https://other.example.invalid:8443", 404, False), (origin, 302, False)):
            with self.subTest(response_origin=response_origin, code=code):
                path = self.save_deletion_receipt(origin + "/p/test-card")
                opener.return_value.open.side_effect = HTTPError(response_origin + "/api/publish/test-card",
                                                                code, "response", {}, None)
                status, out, err = self.command("persona", "unpublish", "test-card")
                self.assertEqual((status, path.exists()), (0, False) if success else (1, True))
                if not success:
                    self.assertNotIn("Removed published card", out)
                    self.assertIn("deletion receipt is still saved", err)
                self.assertEqual(opener.return_value.open.call_args.args[0].full_url, origin + "/api/publish/test-card")
                opener.assert_called_with(publisher._NoRedirect)

    @patch.object(publisher, "build_opener")
    def test_unpublish_reports_a_missing_receipt_without_a_request(self, opener):
        status, out, err = self.command("persona", "unpublish", "--", "test-card")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("No saved deletion receipt exists for publication ID test-card", err)
        opener.assert_not_called()

    @patch.object(publisher, "build_opener")
    def test_non_https_receipt_is_retained_without_a_request(self, opener):
        path = self.save_deletion_receipt("http://issued.example.invalid/p/test-card")
        status, out, err = self.command("persona", "unpublish", "test-card")
        self.assertEqual((status, out, path.exists()), (1, "", True))
        self.assertIn("must use HTTPS", err)
        self.assertIn("deletion receipt is still saved", err)
        opener.assert_not_called()

    @patch.object(social, "open_editor")
    @patch.object(publisher, "build_opener")
    def test_post_and_unpublish_reject_invalid_saved_addresses(self, opener, editor):
        for url, message in (("http://issued.example.invalid/p/test-card", "must use HTTPS"),
                             ("https://demo:example-secret@issued.example.invalid/p/test-card", "user information"),
                             ("https://issued.example.invalid:not-a-port/p/test-card", "invalid port"),
                             ("https://issued.example.invalid:65536/p/test-card", "invalid port"),
                             ("https://issued.example.invalid:/p/test-card", "invalid port")):
            with self.subTest(message=message):
                path = self.save_deletion_receipt(url)
                receipt = json.loads(path.read_text())
                receipt["card"] = publisher.payload("BPCS", "local", [100, 0, 100, 0])
                path.write_text(json.dumps(receipt))
                for args in (("post", "--to", "x", "--published", "test-card"), ("unpublish", "test-card")):
                    status, out, err = self.command("persona", *args)
                    self.assertEqual((status, out, path.exists()), (1, "", True))
                    self.assertIn(message, err)
                    self.assertIn("deletion receipt is still saved", err)
                    self.assertNotIn(url, err)
                    self.assertNotIn("example-secret", err)
        opener.assert_not_called()
        editor.assert_not_called()

    @patch.object(publisher, "build_opener")
    def test_failed_removal_preserves_the_receipt(self, opener):
        path = self.save_deletion_receipt("https://issued.example.invalid/p/test-card")
        opener.return_value.open.side_effect = URLError("offline")
        result = self.command("persona", "unpublish", "test-card")
        self.assertEqual(result[0], 1)
        self.assertIn("deletion receipt is still saved", result[2])
        self.assertTrue(path.exists())
        self.assertEqual(opener.return_value.open.call_count, 1)

    @patch.object(publisher, "build_opener")
    def test_invalid_receipt_and_rate_limit_fail_without_echoing_server_content(self, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 201
        for result in ([], {"id": "../escape", "delete_token": "token", "url": "https://other.example"}):
            response.read.return_value = json.dumps(result).encode()
            self.assertEqual(self.confirm()[0], 1)
        opener.return_value.open.side_effect = HTTPError("https://example.invalid", 429, "private server content", {}, None)
        result = self.confirm()
        self.assertEqual(result[0], 1)
        self.assertIn("HTTP 429", result[2])
        self.assertNotIn("private server content", result[2])
        self.assertIsNone(publisher._NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere.example"))

    @patch.object(publisher, "build_opener")
    def test_reported_receipt_requires_the_original_removal_key(self, opener):
        pending = publisher.pending_receipt()
        token = pending["delete_token"]
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 201
        short_card = {"id": "tavok", "url": social.SHARE_BASE + "/tavok"}
        for result in (short_card, dict(short_card, delete_token="a" * 43),
                       {"id": token, "url": publisher.PREVIEW_BASE + "/p/" + token, "delete_token": token}):
            response.read.return_value = json.dumps(result).encode()
            with self.assertRaises(publisher.Unconfirmed) as raised:
                publisher.publish(publisher.payload("BPCS", "local"), pending)
            self.assertNotIn(token, str(raised.exception))

    @patch.object(publisher, "build_opener")
    def test_inconsistent_saved_type_cannot_be_published(self, opener):
        _, preview, _ = self.command("persona", "publish", "--preview")
        token = re.search(r"Preview receipt: (\w+)", preview)[1]
        path = self.home / ".usagectl-persona/local/card.json"
        result = json.loads(path.read_text())
        result["type"] = "BPCM"
        path.write_text(json.dumps(result))
        for action in (("--preview",), ("--confirm", token)):
            status, out, err = self.command("persona", "publish", *action)
            self.assertEqual((status, out), (1, ""))
            self.assertIn("type does not match its scores", err)
        opener.assert_not_called()

    @patch.object(social, "open_editor", return_value=0)
    @patch.object(publisher, "build_opener")
    def test_saved_v3_card_keeps_its_type_lines_and_method(self, opener, editor):
        path = self.home / ".usagectl-persona/local/card.json"
        saved = json.loads(path.read_text())
        saved.update(method=card.V3_METHOD, lines=[55, 25, 35, 55], type="EPCS", seconds=6)
        saved["shares"][0] = [7, 20]
        path.write_text(json.dumps(saved))

        status, output, error = self.command("persona", "finish")
        self.assertEqual((status, error), (0, ""))
        self.assertIn("EPCS", output)
        self.assertIn("\n  Explorer\n", output)
        self.assertIn("A typical developer: 55%.", output)
        self.assertNotIn("in 6 s", output)

        html = self.home / "report.html"
        self.assertEqual(self.command("persona", "report", "--html", str(html))[0], 0)
        page = html.read_text()
        self.assertIn("--line:55%", page)
        self.assertNotIn("in 6 s", page)

        status, preview, error = self.command("persona", "publish", "--preview")
        self.assertEqual((status, error), (0, ""))
        fields, _ = json.JSONDecoder().raw_decode(preview[preview.index("{"):])
        self.assertEqual((fields["type"], fields["method"], fields["scores"]), ("EPCS", card.V3_METHOD, [35, 0, 100, 0]))
        self.assertEqual(self.command("persona", "post", "--to", "x")[0], 0)
        self.assertEqual(editor.call_args.kwargs["method"], card.V3_METHOD)

        saved["lines"] = list(card.REFERENCE_LINES)
        path.write_text(json.dumps(saved))
        self.assertEqual(self.command("persona", "finish")[0], 1)
        opener.assert_not_called()

    @patch.object(publisher, "build_opener")
    def test_confirmation_is_bound_to_preview_and_is_one_time(self, opener):
        _, preview, _ = self.command("persona", "publish", "--name", " QA ", "--preview")
        token = re.search(r"Preview receipt: (\w+)", preview)[1]
        path = self.home / ".usagectl-persona/local/card.json"
        original = path.read_text()
        shares = json.loads(original)["shares"]
        shares[0][0] -= 1
        for field, value in (("shares", shares), ("midturn", 99)):
            with self.subTest(field=field):
                changed = json.loads(original)
                changed[field] = value
                path.write_text(json.dumps(changed))
                result = self.command("persona", "publish", "--name", "QA", "--confirm", token)
                self.assertEqual(result[0], 1)
                self.assertIn("changed", result[2])
        opener.assert_not_called()
        path.write_text(original)
        self.published_response(opener, "navel", social.SHARE_BASE + "/navel")
        self.assertEqual(self.command("persona", "publish", "--name", "QA", "--confirm", token)[0], 0)
        self.assertEqual(self.command("persona", "publish", "--name", "QA", "--confirm", token)[0], 1)
        self.assertEqual(opener.return_value.open.call_count, 1)

    @patch.object(publisher, "build_opener")
    def test_missing_wrong_or_expired_preview_never_publishes(self, opener):
        self.assertEqual(self.command("persona", "publish", "--confirm", "missing")[0], 1)
        _, preview, _ = self.command("persona", "publish", "--preview")
        code = re.search(r"Preview receipt: (\w+)", preview)[1]
        self.assertEqual(self.command("persona", "publish", "--confirm", "wrong")[0], 1)
        with patch.object(persona.time, "time", return_value=persona.time.time() + 601):
            self.assertEqual(self.command("persona", "publish", "--confirm", code)[0], 1)
        opener.assert_not_called()

    def test_publication_requires_a_saved_pending_receipt(self):
        _, preview, _ = self.command("persona", "publish", "--preview")
        code = re.search(r"Preview receipt: (\w+)", preview)[1]
        with patch.object(publisher, "build_opener") as opener, patch.object(persona, "_save", side_effect=OSError("disk full")):
            self.assertEqual(self.command("persona", "publish", "--confirm", code)[0], 1)
        opener.assert_not_called()

    @patch.object(publisher, "build_opener")
    def test_finalization_failure_keeps_a_removable_receipt(self, opener):
        response = self.published_response(opener, "tavok", social.SHARE_BASE + "/tavok")
        save = persona._save

        def save_pending_only(path, document):
            if "card" in document:
                raise OSError("disk full")
            return save(path, document)

        with patch.object(persona, "_save", side_effect=save_pending_only):
            status, output, error = self.confirm()
        self.assertEqual(status, 1)
        self.assertIn("receipt could not be finalized", error)
        path, = persona._publication_folder(self.home).glob("*.pending")
        pending = json.loads(path.read_text())
        self.assertNotIn(pending["delete_token"], output + error)
        self.assertIn(f"persona unpublish -- {pending['request_id']}", error)
        response.status = 204
        response.geturl.return_value = pending["origin"] + "/api/publish/by-request/" + pending["request_id"]
        self.assertEqual(self.command("persona", "unpublish", "--", pending["request_id"])[0], 0)
        self.assertFalse(path.exists())

    def test_id_validation_is_shared_with_receipt_paths_and_delete(self):
        for identifier in ("---", "abc_123-XYZ"):
            self.assertEqual(social.publication_id(identifier), identifier)
            self.assertEqual(persona._publication_path(self.home, identifier).stem, identifier)
        for identifier in ("../secret", "a/b", "", "x" * 129, None):
            with self.assertRaises(ValueError):
                persona._publication_path(self.home, identifier)
            with self.assertRaises(ValueError):
                publisher.unpublish({"id": identifier})

    def test_twenty_session_payload_contains_raw_shares(self):
        _, preview, _ = self.command("persona", "publish", "--preview")
        fields, _ = json.JSONDecoder().raw_decode(preview, preview.index("{"))
        self.assertEqual(fields["scores"], [100, 0, 100, 0])
        self.assertEqual(publisher.payload("BPCM", "local", [70, 20, None, 80])["scores"], [70, 20, None, 80])

    def test_midturn_preview_counts_each_multi_message_session_once(self):
        solo = {"turns": 1, "interrupts": 1, "redirected": 0, "mid_turns": 1, "linked_build": True,
                "tools": {"write": 1}, "active_seconds": 30}
        paired = dict(solo, turns=2, interrupts=0, mid_turns=0)
        for rows, expected, controller in (
                ([solo] * 20, None, None),
                ([paired] * 2 + [solo] * 18, 0, 0),
                ([dict(paired, mid_turns=2), paired, paired] + [solo] * 17, 33, 0),
                ([dict(paired, redirected=1), dict(paired, interrupts=1, mid_turns=2), paired] + [solo] * 17, 67, 67)):
            with self.subTest(midturn=expected), patch.object(persona.sessions, "collect", return_value=(rows, {})):
                self.assertEqual(self.command("persona", stdin="yes\n", terminal=True)[0], 0)
                status, preview, error = self.command("persona", "publish", "--preview")
                self.assertEqual((status, error), (0, ""))
                fields, consumed = json.JSONDecoder().raw_decode(preview, preview.index("{"))
                self.assertEqual(fields["midturn"], expected)
                self.assertEqual(fields["scores"][2], controller)
                note = words.MIDTURN_UNMEASURABLE if expected is None else words.MIDTURN_NOTE.format(percent=expected)
                self.assertEqual(preview[consumed:].strip(), note)

    def test_saved_card_without_calibration_can_still_be_previewed(self):
        path = self.home / ".usagectl-persona/local/card.json"
        saved = json.loads(path.read_text())
        del saved["midturn"]
        path.write_text(json.dumps(saved))
        status, preview, error = self.command("persona", "publish", "--preview")
        self.assertEqual((status, error), (0, ""))
        self.assertNotIn("midturn", json.loads(preview[preview.index("{"):]))
        self.assertNotIn("Stepped in or typed while the agent worked:", preview)

    @patch.object(publisher, "build_opener")
    def test_rate_limit_explains_retry_after_without_echoing_server_text(self, opener):
        for retry, expected in (("61", "in 2 minutes"), ("3600", "in 60 minutes"),
                                ("0", "in 1 minute"), (None, "later"),
                                ("private server content", "later")):
            with self.subTest(retry=retry):
                headers = {} if retry is None else {"Retry-After": retry}
                opener.return_value.open.side_effect = HTTPError("https://example.invalid", 429, "private server content", headers, None)
                with self.assertRaises(publisher.RateLimited) as raised:
                    publisher.publish(publisher.payload("BPCM", "codex"), publisher.pending_receipt())
                self.assertEqual(str(raised.exception), "Too many cards were published from this network in the last hour. "
                                 f"Try again {expected}. (HTTP 429)")

    @patch.object(publisher, "build_opener")
    def test_rate_limit_keeps_only_the_same_unexpired_preview_for_retry(self, opener):
        _, preview, _ = self.command("persona", "publish", "--preview")
        code = re.search(r"Preview receipt: (\w+)", preview)[1]
        path = self.home / ".usagectl-persona/local/publish-preview.json"
        saved = path.read_bytes()
        opener.return_value.open.side_effect = HTTPError("https://example.invalid", 429, "", {"Retry-After": "61"}, None)
        result = self.command("persona", "publish", "--confirm", code)
        self.assertEqual(result[0], 1)
        self.assertIn("Try again in 2 minutes", result[2])
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual(list(persona._publication_folder(self.home).glob("*.pending")), [])
        self.assertEqual(self.command("persona", "publish", "--name", "Changed", "--confirm", code)[0], 1)
        self.assertEqual(opener.return_value.open.call_count, 1)
        with patch.object(persona.time, "time", return_value=persona.time.time() + 601):
            self.assertEqual(self.command("persona", "publish", "--confirm", code)[0], 1)
        self.assertEqual(opener.return_value.open.call_count, 1)
        opener.return_value.open.side_effect = None
        self.published_response(opener, "mavok", social.SHARE_BASE + "/mavok")
        self.assertEqual(self.command("persona", "publish", "--confirm", code)[0], 0)
        self.assertFalse(path.exists())
        self.assertEqual(self.command("persona", "publish", "--confirm", code)[0], 1)

    @patch.object(publisher, "build_opener")
    def test_other_publish_errors_give_status_and_a_plain_next_step(self, opener):
        for status, action in ((400, "Check the previewed fields"), (422, "Check the previewed fields"),
                               (403, "try again later"), (503, "using the saved receipt")):
            with self.subTest(status=status):
                opener.return_value.open.side_effect = HTTPError("https://example.invalid", status, "private response", {}, None)
                with self.assertRaises(ValueError) as raised:
                    publisher.publish(publisher.payload("BPCM", "codex"), publisher.pending_receipt())
                self.assertIn(f"HTTP {status}", str(raised.exception))
                self.assertIn(action, str(raised.exception))
                self.assertNotIn("private response", str(raised.exception))
        opener.return_value.open.side_effect = URLError("private connection detail")
        with self.assertRaises(ValueError) as raised:
            publisher.publish(publisher.payload("BPCM", "codex"), publisher.pending_receipt())
        self.assertIn("no HTTP response", str(raised.exception))
        self.assertIn("using the saved receipt", str(raised.exception))
        self.assertNotIn("private connection detail", str(raised.exception))

    @patch.object(publisher, "build_opener")
    def test_unreadable_success_is_uncertain_and_consumes_approval_without_a_traceback(self, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        failures = (IncompleteRead(b"private partial response", 100), BadStatusLine("private protocol detail"),
                    ConnectionResetError("private connection detail"), EOFError("private stream detail"),
                    b'{"private incomplete JSON":', b'\xff')
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                _, preview, _ = self.command("persona", "publish", "--preview")
                code = re.search(r"Preview receipt: (\w+)", preview)[1]
                path = self.home / ".usagectl-persona/local/publish-preview.json"
                response.read.side_effect = failure if isinstance(failure, Exception) else None
                response.read.return_value = failure if isinstance(failure, bytes) else b""
                calls = opener.return_value.open.call_count
                status, output, error = self.command("persona", "publish", "--confirm", code)
                self.assertEqual(status, 1)
                self.assertIn("HTTP 200", error)
                self.assertIn("Your card may already be public", error)
                self.assertIn("Do not publish it again", error)
                self.assertIn(f"uvx usagectl@{__version__} persona unpublish", error)
                self.assertNotIn("Traceback", output + error)
                self.assertNotIn("private", output + error)
                self.assertFalse(path.exists())
                self.assertEqual(list((self.home / ".usagectl-persona/published").glob("*.json")), [])
                self.assertEqual(self.command("persona", "publish", "--confirm", code)[0], 1)
                self.assertEqual(opener.return_value.open.call_count, calls + 2)
        self.assertEqual(len(list(persona._publication_folder(self.home).glob("*.pending"))), len(failures))

    @patch.object(publisher, "build_opener")
    def test_retry_uses_the_same_saved_request_and_finalizes_the_receipt(self, opener):
        self.published_response(opener, "tavok", social.SHARE_BASE + "/tavok", status=200)
        connection = opener.return_value.open.return_value
        bodies = []

        def open_request(request, timeout):
            body = json.loads(request.data)
            path = persona._pending_publication_path(self.home, body["request_id"])
            self.assertEqual(json.loads(path.read_text()), {"origin": social.SHARE_BASE, "request_id": body["request_id"],
                                                            "delete_token": body["delete_token"]})
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            bodies.append(request.data)
            if len(bodies) == 1:
                raise URLError("connection lost")
            self.assertEqual(bodies[0], bodies[1])
            return connection

        opener.return_value.open.side_effect = open_request
        status, output, error = self.confirm()
        self.assertEqual((status, error), (0, ""))
        self.assertEqual(len(bodies), 2)
        self.assertNotIn(json.loads(bodies[0])["delete_token"], output)
        folder = persona._publication_folder(self.home)
        self.assertEqual(list(folder.glob("*.pending")), [])
        self.assertEqual(json.loads((folder / "tavok.json").read_text())["delete_token"], json.loads(bodies[0])["delete_token"])

    @patch.object(publisher, "build_opener")
    def test_unconfirmed_publication_can_be_removed_at_its_saved_origin(self, opener):
        open_request = opener.return_value.open
        open_request.side_effect = [URLError("connection lost"), HTTPError(social.SHARE_BASE + "/api/publish", 429, "", {}, None)]
        status, output, error = self.confirm()
        self.assertEqual(status, 1)
        self.assertIn("Could not confirm publication", error)
        path, = persona._publication_folder(self.home).glob("*.pending")
        pending = json.loads(path.read_text())
        self.assertNotIn(pending["delete_token"], output + error)
        target = social.SHARE_BASE + "/api/publish/by-request/" + pending["request_id"]
        with patch.object(social, "SHARE_BASE", "https://next.example.invalid"):
            open_request.side_effect = HTTPError(target, 404, "not found", {}, None)
            self.assertEqual(self.command("persona", "unpublish")[0], 1)
            self.assertTrue(path.exists())
            open_request.side_effect = None
            response = open_request.return_value.__enter__.return_value
            response.status = 204
            response.geturl.return_value = target
            self.assertEqual(self.command("persona", "unpublish"), (0, "Removed pending publication.\n", ""))
        request = open_request.call_args.args[0]
        self.assertEqual((request.get_method(), request.full_url), ("DELETE", target))
        self.assertEqual(request.get_header("Authorization"), "Bearer " + pending["delete_token"])
        self.assertFalse(path.exists())

    @patch.object(publisher, "build_opener")
    def test_pending_not_found_is_cleared_only_after_the_grace_period(self, opener):
        path, target = self.save_pending_receipt()
        older = self.save_deletion_receipt(social.SHARE_BASE + "/p/test-card")
        for age, response_url, cleared in ((599, target, False), (600, target, False),
                                            (601, "https://other.example.invalid", False), (601, target, True)):
            with self.subTest(age=age, response_url=response_url), patch.object(persona.time, "time", return_value=NOW):
                os.utime(path, (NOW - age, NOW - age))
                opener.return_value.open.side_effect = HTTPError(response_url, 404, "not found", {}, None)
                status, output, error = self.command("persona", "unpublish", "--", path.stem)
                self.assertEqual((status, path.exists()), (0, False) if cleared else (1, True))
                if cleared:
                    self.assertIn("Cleared a pending publication receipt", output)
                else:
                    self.assertIn("deletion receipt is still saved", error)
                self.assertTrue(older.exists())
        self.assertEqual(opener.return_value.open.call_count, 4)

    @patch.object(publisher, "build_opener")
    def test_unpublish_keeps_earlier_cards_when_no_card_is_found(self, opener):
        pending, pending_target = self.save_pending_receipt()
        url = social.SHARE_BASE + "/p/test-card"
        published = self.save_deletion_receipt(url)
        for path, age in ((pending, 601), (published, 602)):
            os.utime(path, (NOW - age, NOW - age))
        request = opener.return_value.open
        request.side_effect = HTTPError(pending_target, 404, "not found", {}, None)
        with patch.object(persona.time, "time", return_value=NOW):
            status, output, error = self.command("persona", "unpublish")
        self.assertEqual((status, error), (0, ""))
        self.assertIn("No card was found for the last publication. Nothing else was removed.", output)
        self.assertIn(f"uvx usagectl@{__version__} persona unpublish -- <id>", output)
        self.assertEqual([call.args[0].full_url for call in request.call_args_list], [pending_target])
        self.assertFalse(pending.exists())
        self.assertTrue(published.exists())


if __name__ == "__main__":
    unittest.main()
