#!/usr/bin/env python3
"""Finds the newest release on GitHub and checks a download against its SHA-256 list. Installs nothing by itself."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import ssl
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

REPO_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
VER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-(\d+))?$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
SCRIPT_ASSET = "setup-android-emu-macos.sh"
SUMS_ASSET = "SHA256SUMS.txt"
NOTES_MAX = 20_000   # characters of release notes the page gets


def ver_tuple(v: str) -> tuple[int, int, int, int] | None:
    m = VER_RE.match(v.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4) or 0))


def _is_safe_github_api_url(url: str) -> bool:
    p = urlparse(url)
    if p.scheme != "https" or p.netloc != "api.github.com":
        return False
    if ".." in p.path.split("/") or ".." in unquote(p.path).split("/"):
        return False
    return True


class SafeGitHubRedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        resolved = urljoin(req.full_url, newurl)
        if not _is_safe_github_api_url(resolved):
            raise URLError(f"Refused redirect outside GitHub API: {resolved}")
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def gh_json(url: str, version: str, timeout: int = 15) -> tuple[dict[str, Any] | None, str | None]:
    if not _is_safe_github_api_url(url):
        return None, "Refused non-GitHub API URL."
    req = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"android-emu-setup/{version}",
        },
    )
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    opener = build_opener(SafeGitHubRedirectHandler(), HTTPSHandler(context=ctx))
    try:
        with opener.open(req, timeout=timeout) as resp:  # nosec B310 (scheme, host, and redirects checked above)
            raw = resp.read(2 * 1024 * 1024)
        data = json.loads(raw.decode("utf-8"))
        return (data if isinstance(data, dict) else None), None
    except HTTPError as e:
        if e.code == 404:
            return None, "No public release published yet."
        if e.code in (403, 429):
            return None, "GitHub API rate limit reached; try again later."
        return None, f"GitHub API returned HTTP {e.code}."
    except (URLError, TimeoutError, OSError, ValueError) as e:
        return None, f"Couldn't reach GitHub: {e}"


def parse_repo(repo_url: str) -> tuple[str, str] | None:
    m = REPO_RE.match(repo_url.strip())
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    if owner in (".", "..") or repo in (".", ".."):
        return None
    return owner, repo


def extract_release_assets(
    data: dict[str, Any], owner: str, repo: str
) -> tuple[str | None, str | None]:
    prefix = f"https://github.com/{owner}/{repo}/releases/download/"
    script_url: str | None = None
    sums_url: str | None = None
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        dl = str(asset.get("browser_download_url") or "")
        if not dl.startswith(prefix):
            continue
        if name == SCRIPT_ASSET:
            script_url = dl
        elif name == SUMS_ASSET:
            sums_url = dl
    return script_url, sums_url


def check_app(version: str, repo_url: str) -> dict[str, Any]:
    parsed = parse_repo(repo_url)
    res: dict[str, Any] = {
        "current": version,
        "latest": None,
        "available": False,
        "verifiable": False,
        "url": None,
        "published_at": None,
        "notes": "",
        "error": None,
    }
    if not parsed:
        res["error"] = "Unsupported repository URL."
        return res
    owner, repo = parsed
    data, err = gh_json(f"https://api.github.com/repos/{owner}/{repo}/releases/latest", version)
    if err or not data:
        res["error"] = err or "Empty release response."
        return res
    tag = str(data.get("tag_name") or "").strip()
    latest = tag[1:] if tag.startswith("v") else tag
    cur_t, lat_t = ver_tuple(version), ver_tuple(latest)
    if not lat_t:
        res["error"] = f"Unexpected release tag '{tag}'."
        return res
    html_url = str(data.get("html_url") or "")
    if not html_url.startswith(f"https://github.com/{owner}/{repo}/"):
        html_url = f"https://github.com/{owner}/{repo}/releases/tag/{tag}"
    script_url, sums_url = extract_release_assets(data, owner, repo)
    verifiable = bool(script_url and sums_url)
    newer = bool(cur_t and lat_t > cur_t)
    res.update(
        latest=latest,
        verifiable=verifiable,
        available=newer and verifiable,
        url=html_url,
        published_at=str(data.get("published_at") or "") or None,
        notes=str(data.get("body") or "")[:NOTES_MAX],   # the page shows it as text, never as HTML
    )
    if newer and not verifiable:
        res["error"] = f"Release v{latest} is missing {SCRIPT_ASSET} or {SUMS_ASSET}; refusing unverified update."
    return res


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sum(sums_file: str, target_file: str, asset_name: str) -> int:
    expected: str | None = None
    pat = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(?:\./)?" + re.escape(asset_name) + r"$")
    try:
        for line in Path(sums_file).read_text(encoding="utf-8").splitlines():
            m = pat.match(line.strip())
            if m:
                expected = m.group(1).lower()
                break
    except OSError as e:
        print(f"Could not read checksum file: {e}", file=sys.stderr)
        return 1
    if not expected or not HEX64_RE.match(expected):
        print(f"No valid SHA-256 entry for {asset_name} in {SUMS_ASSET}.", file=sys.stderr)
        return 1
    try:
        actual = sha256_file(Path(target_file))
    except OSError as e:
        print(f"Could not read target file: {e}", file=sys.stderr)
        return 1
    if not hmac.compare_digest(actual, expected):
        print(f"Checksum mismatch for {asset_name}: expected {expected}, got {actual}.", file=sys.stderr)
        return 1
    print(f"Verified SHA-256 for {asset_name}: {actual}")
    return 0
