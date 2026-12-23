"""Offline tests: python3 scripts/test_build_readme.py"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("GH_TOKEN", "test-token")  # the script reads a token at import
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_readme as br  # noqa: E402


def repo(full, pushed="2026-01-01T00:00:00Z", **kw):
    return {"full_name": full, "private": False, "archived": False, "fork": False,
            "pushed_at": pushed, "description": "Text.", **kw}


def pr(full, title="fix: thing"):
    return {"repository_url": f"https://api.github.com/repos/{full}", "title": title, "state": "open",
            "pull_request": {"merged_at": None}, "created_at": "2026-01-01", "closed_at": None}


LISTED = {
    "me": [
        repo("me/old"),
        repo("me/new", "2026-02-01T00:00:00Z"),
        repo("me/no-text", "2025-01-01T00:00:00Z", description=None),
        repo("me/archived", archived=True),
        repo("me/fork", fork=True),
        repo("me/my-line", "2026-03-01T00:00:00Z", fork=True),
        repo("me/private", private=True),
        repo("me/excluded"),
        repo("me/page-404"),
    ],
    "org": [repo("org/tool", "2026-01-15T00:00:00Z")],
}
PROFILE = {
    "login": "me", "name": "Me", "tagline": "T", "links": {}, "own_orgs": ["me", "org"],
    "include": ["me/my-line"], "exclude": ["me/excluded"], "blurbs": {"org/tool": "Own words"},
    "link_overrides": {"x/site": {"url": "https://site.example", "name": "Site"},
                       "x/dead-site": {"url": "https://dead.example", "name": "Dead"}},
}
NOT_PUBLIC = {"https://github.com/me/page-404", "https://github.com/x/site", "https://github.com/x/gone",
              "https://github.com/x/dead-site", "https://dead.example"}
PRS = [pr("x/open"), pr("x/open"), pr("x/site"), pr("x/gone"), pr("x/dead-site")]


def fake_get(path, params=None):
    kind, rest = path.strip("/").split("/", 1)
    if kind == "users":
        page, size = params["page"], params["per_page"]
        return LISTED[rest.split("/")[0]][(page - 1) * size:page * size]
    return next(r for rs in LISTED.values() for r in rs if r["full_name"] == rest)


class BuildReadme(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, value in {"PROFILE": PROFILE, "ROOT": Path(tmp.name), "get": fake_get,
                            "search_all_prs": lambda q: PRS,
                            "public_ok": lambda url: url not in NOT_PUBLIC}.items():
            p = mock.patch.object(br, name, value)
            p.start()
            self.addCleanup(p.stop)

    def names(self):
        return [r["full_name"] for r in br.building_repos()]

    def test_discovers_newest_first_and_skips_the_rest(self):
        self.assertEqual(self.names(), ["me/my-line", "me/new", "org/tool", "me/old", "me/no-text"])

    def test_fork_needs_include(self):
        with mock.patch.dict(PROFILE, include=[]):
            self.assertNotIn("me/my-line", self.names())

    def test_reads_every_page(self):
        many = [repo(f"me/r{i}") for i in range(101)]
        with mock.patch.dict(LISTED, me=many), mock.patch.dict(PROFILE, include=[]):
            self.assertIn("me/r100", self.names())

    def test_building_text(self):
        text = "\n".join(br.building_section()[0])
        self.assertIn(" - Own words", text)
        line = next(x for x in text.splitlines() if "[no-text]" in x)
        self.assertTrue(line.endswith("(https://github.com/me/no-text)"), line)

    def test_closed_repo_uses_override_or_is_dropped_and_footer_matches(self):
        br.main()
        text = (br.ROOT / "README.md").read_text()
        self.assertIn("- **[Site](https://site.example)** - Thing\n", text)
        for hidden in ("x/site", "x/gone", "dead", "page-404"):
            self.assertNotIn(hidden, text)
        rows = text.split("#### Contributing to")[1].count("\n- ")
        self.assertEqual(rows, 2)
        self.assertIn(f"*3 pull requests across {rows} projects. ", text)


class PublicOk(unittest.TestCase):
    def probe(self, *answers):
        with mock.patch.object(br.time, "sleep"), \
                mock.patch.object(br.urllib.request, "urlopen", side_effect=answers) as opened:
            result = br.public_ok("https://github.com/a/b")
        self.assertFalse(opened.call_args[0][0].has_header("Authorization"))
        return result

    @staticmethod
    def http(code):
        return br.urllib.error.HTTPError("u", code, "m", {}, None)

    @staticmethod
    def ok():
        r = mock.MagicMock(status=200)
        r.__enter__.return_value = r
        return r

    def test_answers(self):
        self.assertTrue(self.probe(self.ok()))
        self.assertFalse(self.probe(self.http(404)))
        self.assertTrue(self.probe(self.http(429), TimeoutError(), self.ok()))

    def test_no_answer_aborts_instead_of_dropping_the_row(self):
        with self.assertRaises(SystemExit):
            self.probe(*[self.http(503)] * 4)


if __name__ == "__main__":
    unittest.main()
