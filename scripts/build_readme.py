#!/usr/bin/env python3
"""Generate README.md for the Kyzcreig profile from live GitHub data.

Sections: one-liner · Building (every public, non-archived, non-fork repo of own_orgs, newest
push first; profile.json `include` adds forks, `exclude` hides repos, `blurbs` overrides text)
· Contributing to (every third-party repo with a PR authored by the login, merged first,
honest merged/open counts, up to N PR titles) · Last updated footer.

Auth: GH_TOKEN / GITHUB_TOKEN env, else `gh auth token`. Only public data is read.
A repo the public cannot open is never linked: see public_ok() and `link_overrides`.
Exit 0 and write README.md; exit 1 on any API failure (never write a half-empty README).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE = json.loads((ROOT / "profile.json").read_text())
API = "https://api.github.com"


def token() -> str:
    for k in ("GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(k):
            return os.environ[k]
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    except Exception as e:  # noqa: BLE001
        sys.exit(f"no GitHub token available: {e}")


TOKEN = token()


def get(path: str, params: dict | None = None) -> dict | list:
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "kyzcreig-profile-builder",
    })
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (403, 429) and attempt < 3:
                time.sleep(15 * (attempt + 1))
                continue
            sys.exit(f"GitHub API {e.code} on {path}: {e.read()[:200]!r}")
    sys.exit(f"GitHub API gave up on {path}")


def public_ok(url: str) -> bool:
    """True if url answers 200 WITHOUT our token (which also sees private repos).

    Uses the web page, not the API: the anonymous API allows only 60 requests/h per IP.
    A rate limit, 5xx or network error is not an answer: retry, then abort the run.
    """
    req = urllib.request.Request(url, headers={"User-Agent": "kyzcreig-profile-builder"})
    err: object = None
    for attempt in range(4):
        if attempt:
            time.sleep(15 * attempt)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status == 200
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                return False
            err = e
        except OSError as e:
            err = e
    sys.exit(f"public check gave up on {url}: {err}")


def search_all_prs(q: str) -> list[dict]:
    items: list[dict] = []
    page = 1
    while True:
        data = get("/search/issues", {"q": q, "per_page": 100, "page": page})
        items.extend(data["items"])
        if len(items) >= data["total_count"] or not data["items"] or page >= 10:
            break
        page += 1
        time.sleep(2)  # search API: 30 req/min authenticated
    return items


def star_badge(full: str) -> str:
    return (f"[![GitHub stars](https://img.shields.io/github/stars/{full}"
            f"?style=flat&color=gold)](https://github.com/{full})")


CONV_PREFIX = re.compile(r"^(feat|fix|perf|docs|test|chore|refactor|ci|build|style)(\([^)]*\))?!?:\s*", re.I)
BRACKET_PREFIX = re.compile(r"^\[[^\]]+\]\s*")


def clean_title(t: str) -> str:
    t = BRACKET_PREFIX.sub("", CONV_PREFIX.sub("", t.strip()))
    return t[0].upper() + t[1:] if t else t


def display_name(full: str) -> str:
    names = PROFILE.get("display_names", {})
    if full in names:
        return names[full]
    return full.split("/", 1)[1]


def row(name: str, url: str, badge: str, text: str) -> str:
    return f"- **[{name}]({url})**" + (f" {badge}" if badge else "") + (f" - {text}" if text else "")


def building_repos() -> list[dict]:
    found: dict[str, dict] = {}
    for owner in PROFILE["own_orgs"]:
        page = 1
        while True:
            batch = get(f"/users/{owner}/repos", {"type": "owner", "per_page": 100, "page": page})
            found.update({r["full_name"]: r for r in batch if not r["fork"]})
            if len(batch) < 100:
                break
            page += 1
    for full in PROFILE.get("include", []):
        if full not in found and public_ok(f"https://github.com/{full}"):
            found[full] = get(f"/repos/{full}")
    exclude = PROFILE.get("exclude", [])
    repos = [r for full, r in found.items()
             if full not in exclude and not r["private"] and not r["archived"]
             and public_ok(f"https://github.com/{full}")]
    return sorted(repos, key=lambda r: r["pushed_at"] or "", reverse=True)


def building_section() -> tuple[list[str], int]:
    lines = ["#### Building", ""]
    repos = building_repos()
    for repo in repos:
        full = repo["full_name"]
        blurb = PROFILE.get("blurbs", {}).get(full) or (repo.get("description") or "").strip().rstrip(".")
        lines.append(row(display_name(full), f"https://github.com/{full}", star_badge(full), blurb))
    return lines, len(repos)


def contributing_section() -> tuple[list[str], int, int, int]:
    login = PROFILE["login"]
    excl = " ".join(f"-user:{o}" if o == login else f"-org:{o}" for o in PROFILE["own_orgs"])
    prs = search_all_prs(f"author:{login} is:pr {excl}")
    by_repo: dict[str, dict] = defaultdict(lambda: {"merged": [], "open": [], "closed": 0})
    for it in prs:
        full = it["repository_url"].rsplit("/repos/", 1)[1]
        if full in PROFILE.get("contrib_exclude", []):
            continue
        b = by_repo[full]
        if it["pull_request"].get("merged_at"):
            b["merged"].append(it)
        elif it["state"] == "open":
            b["open"].append(it)
        else:
            b["closed"] += 1
    # drop repos where nothing is merged and nothing is open (only closed-unmerged)
    rows = {k: v for k, v in by_repo.items() if v["merged"] or v["open"]}
    ordered = sorted(rows.items(), key=lambda kv: (-len(kv[1]["merged"]), -len(kv[1]["open"]), kv[0].lower()))
    n_max = PROFILE.get("contrib_max_titles", 3)
    lines = ["#### Contributing to", ""]
    written = []
    for full, b in ordered:
        name, url, badge = display_name(full), f"https://github.com/{full}", star_badge(full)
        if not public_ok(url):
            override = PROFILE.get("link_overrides", {}).get(full)
            if not override or not public_ok(override["url"]):
                continue
            name, url, badge = override["name"], override["url"], ""
        written.append(b)
        picks = sorted(b["merged"], key=lambda x: x["closed_at"] or "", reverse=True)[:n_max]
        if len(picks) < n_max:
            picks += sorted(b["open"], key=lambda x: x["created_at"], reverse=True)[: n_max - len(picks)]
        titles = ", ".join(clean_title(p["title"]) for p in picks)
        lines.append(row(name, url, badge, titles))
    total_m = sum(len(v["merged"]) for v in written)
    total_o = sum(len(v["open"]) for v in written)
    return lines, total_m, total_o, len(written)


def main() -> None:
    name = PROFILE["name"]
    links = " ".join(
        f"[![{k} {v['handle']}](https://img.shields.io/badge/{urllib.parse.quote(k)}-{urllib.parse.quote(v['handle'], safe='')}"
        f"-000?style=flat{'&logo=x' if k == 'X' else ''})]({v['url']})"
        for k, v in PROFILE["links"].items())
    building, nbuilding = building_section()
    contrib, tm, to, nrepos = contributing_section()
    out = [
        f"### Hey, I'm {name}", "", links, "",
        PROFILE["tagline"], "",
        *building, "",
        *contrib, "",
        f"*{tm + to} pull requests across {nrepos} projects. "
        f"Last updated: {datetime.now(timezone.utc).strftime('%Y-%m-%d')} (auto-generated weekly by "
        f"[`scripts/build_readme.py`](scripts/build_readme.py)).*", "",
    ]
    (ROOT / "README.md").write_text("\n".join(out))
    print(f"README.md written: {nbuilding} building, {nrepos} contributing ({tm} merged / {to} open)")


if __name__ == "__main__":
    main()
