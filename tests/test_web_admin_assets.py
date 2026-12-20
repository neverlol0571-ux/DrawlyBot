"""Static security and syntax checks for the Control Center web shell."""

from html.parser import HTMLParser
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = ROOT / "web"
INDEX = WEB_ROOT / "index.html"
EDGE_FUNCTION = ROOT / "supabase" / "functions" / "drawlybot-web-admin" / "index.ts"


class InlineScriptParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self._active = False
        self._external = False
        self._parts = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "script":
            self._active = True
            self._external = any(key.lower() == "src" for key, _ in attrs)
            self._parts = []

    def handle_data(self, data):
        if self._active and not self._external:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._active:
            source = "".join(self._parts).strip()
            if source:
                self.scripts.append(source)
            self._active = False
            self._external = False
            self._parts = []


class WebAdminAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = INDEX.read_text(encoding="utf-8")
        cls.edge = EDGE_FUNCTION.read_text(encoding="utf-8")

    def test_browser_bundle_contains_no_server_credentials(self):
        forbidden = (
            "SUPABASE_SERVICE_ROLE_KEY",
            "SUPABASE_SECRET_KEYS",
            "TELEGRAM_BOT_TOKEN",
            "DRAWLYBOT_DEVELOPER_IDS",
            "DRAWLYBOT_CLIENT_IDS",
        )
        for marker in forbidden:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, self.html)

    def test_navigation_is_enabled_in_both_sidebar_groups(self):
        self.assertIn('document.querySelectorAll(".nav").forEach', self.html)
        self.assertIn("if(!p)return;", self.html)

    def test_live_diagnostics_use_only_returned_status_fields(self):
        self.assertIn("function renderSectionDetails(key)", self.html)
        self.assertIn("control.lease_expires_at", self.html)
        self.assertIn("d.is_online===true", self.html)
        self.assertIn("latestStatus=null", self.html)

    def test_only_read_only_status_action_is_requested(self):
        self.assertIn('action:"status"', self.html)
        self.assertNotIn('action:"start"', self.html)
        self.assertNotIn('action:"restart"', self.html)
        self.assertNotIn('action:"stop"', self.html)

    def test_private_status_is_not_written_to_browser_storage(self):
        self.assertNotIn("localStorage", self.html)
        self.assertNotIn("sessionStorage", self.html)
        self.assertIn('cache:"no-store"', self.html)

    def test_edge_function_audits_only_allowlisted_status_events(self):
        self.assertIn("drawlybot_web_audit_event", self.edge)
        self.assertIn('p_action: "status_viewed"', self.edge)
        self.assertIn('p_outcome: outcome', self.edge)
        self.assertIn('body.action !== "session" && body.action !== "status"', self.edge)
        self.assertNotIn("body.action === \"start\"", self.edge)

    @unittest.skipUnless(shutil.which("node"), "Node.js is unavailable")
    def test_inline_javascript_syntax(self):
        parser = InlineScriptParser()
        parser.feed(self.html)
        self.assertGreater(len(parser.scripts), 0)
        for index, source in enumerate(parser.scripts):
            with self.subTest(script=index):
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".js", encoding="utf-8", delete=False
                ) as handle:
                    handle.write(source)
                    filename = handle.name
                try:
                    result = subprocess.run(
                        ["node", "--check", filename],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                finally:
                    Path(filename).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
