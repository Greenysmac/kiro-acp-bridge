"""Offline unit tests for PermissionPolicy. No kiro-cli, no credits."""
import os
import tempfile
import unittest

_LOGS = tempfile.TemporaryDirectory()
os.environ["KIRO_BRIDGE_LOGS"] = _LOGS.name   # set before import: bridge never writes to the home folder

import bridge as B  # noqa: E402

OPTS = [{"optionId": "allow_once", "kind": "allow_once"},
        {"optionId": "reject_once", "kind": "reject_once"}]


def params(title="Write file", readonly=None, options=OPTS):
    p = {"toolCall": {"title": title}, "options": list(options)}
    if readonly is not None:
        p["_meta"] = {"mcpAnnotations": {"readOnlyHint": readonly}}
    return p


class PolicyTests(unittest.TestCase):
    def test_deny_all(self):
        self.assertEqual(B.PermissionPolicy("deny-all").decide(params(readonly=True)),
                         (False, "reject_once", "Write file"))

    def test_allow_all(self):
        self.assertEqual(B.PermissionPolicy("allow-all").decide(params()),
                         (True, "allow_once", "Write file"))

    def test_allow_readonly_only_when_hint_is_true(self):
        pol = B.PermissionPolicy("allow-readonly")
        self.assertTrue(pol.decide(params(readonly=True))[0])
        self.assertFalse(pol.decide(params(readonly=False))[0])
        self.assertFalse(pol.decide(params())[0])
        p = params(); p["_meta"] = {"mcpAnnotations": {"readOnlyHint": "true"}}
        self.assertFalse(pol.decide(p)[0])

    def test_allow_list_matches_substring_case_insensitively(self):
        pol = B.PermissionPolicy("allow-list", ["READ"])
        self.assertTrue(pol.decide(params(title="Reading file x"))[0])
        self.assertFalse(pol.decide(params(title="Write file"))[0])
        self.assertFalse(B.PermissionPolicy("allow-list").decide(params())[0])

    def test_allow_without_allow_option_becomes_deny(self):
        only_reject = [{"optionId": "reject_once", "kind": "reject_once"}]
        allow, option_id, _ = B.PermissionPolicy("allow-all").decide(params(options=only_reject))
        self.assertFalse(allow)
        self.assertEqual(option_id, "reject_once")

    def test_deny_without_reject_option_returns_none(self):
        only_allow = [{"optionId": "allow_once", "kind": "allow_once"}]
        allow, option_id, _ = B.PermissionPolicy("deny-all").decide(params(options=only_allow))
        self.assertFalse(allow)
        self.assertIsNone(option_id)

    def test_no_options_at_all(self):
        self.assertEqual(B.PermissionPolicy("allow-all").decide(params(options=[]))[:2], (False, None))

    def test_unknown_trust_mode_raises(self):
        with self.assertRaises(B.BridgeError):
            B.PermissionPolicy("yolo")


if __name__ == "__main__":
    unittest.main()
