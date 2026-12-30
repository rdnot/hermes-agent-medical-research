"""Fork: what the local fetcher's tiers do on a refusal, and what the log says about it.

Contracts: one INFO line per URL names the outcome of every tier (the last tier's name alone reads as
if the others never ran); a Cloudflare challenge first met by the browser gets one try with the solver.
"""
from __future__ import annotations

import logging
import types

import pytest

from tools import web_tools as wt

URL = "https://a.example/page"
ARTICLE = b"<html><body>" + b"word " * 2000 + b"</body></html>"
CHALLENGE = b"<html><head><title>Just a moment...</title></head><body></body></html>"
BLOCKED = b"<html><head><title>Forbidden</title></head><body>Access denied</body></html>"


def _tiers(monkeypatch, *, curl=None, browser=None, httpx_status=403):
    """Each tier answers from a script; returns the solver setting of every browser launch."""
    launches = []

    def _get(url, **_kw):
        if isinstance(curl, Exception):
            raise curl
        return types.SimpleNamespace(status_code=curl[0], headers={}, content=curl[1])

    class _Session:
        def __init__(self, *, solve_cloudflare, **_kw):
            launches.append(solve_cloudflare)

        async def start(self):
            pass

        async def close(self):
            pass

        async def fetch(self, url, **_kw):
            answer = browser(launches[-1])
            if isinstance(answer, Exception):
                raise answer
            return types.SimpleNamespace(status=answer[0], headers={}, url=url, body=answer[1])

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def get(self, url, **_kw):
            return types.SimpleNamespace(url=url, content=BLOCKED, headers={}, status_code=httpx_status)

    monkeypatch.setattr(wt, "HAS_CURL_CPERF", curl is not None)
    monkeypatch.setattr(wt, "HAS_SCRAPLING", browser is not None)
    monkeypatch.setattr(wt, "curl_requests", types.SimpleNamespace(get=_get), raising=False)
    monkeypatch.setattr(wt, "AsyncStealthySession", _Session, raising=False)
    monkeypatch.setattr(wt, "_curl_pinned_dns", lambda _url: None)
    monkeypatch.setattr(wt, "create_ssrf_safe_async_client", lambda **_kw: _Client())
    return launches


def _trail(caplog):
    [line] = [r.getMessage() for r in caplog.records
              if r.levelno == logging.INFO and r.getMessage().startswith(f"Local fetch of {URL}: ")]
    return line


@pytest.mark.asyncio
@pytest.mark.parametrize("curl", [ConnectionError("reset"), (403, BLOCKED)], ids=["curl-failed", "curl-other-page"])
async def test_challenge_first_met_by_the_browser_is_retried_with_the_solver(monkeypatch, caplog, curl):
    launches = _tiers(monkeypatch, curl=curl, browser=lambda solve: (200, ARTICLE) if solve else (403, CHALLENGE))
    caplog.set_level(logging.INFO, "tools.web_tools")
    content, _h, status, fetcher, _u = await wt._fetch_raw(URL, timeout=5)
    assert (content, status, fetcher) == (ARTICLE, 200, "scrapling")
    assert launches == [False, True]


@pytest.mark.asyncio
@pytest.mark.parametrize(("curl_page", "browser_page", "launches"), [
    (BLOCKED, BLOCKED, [False]),       # nothing to solve: a second launch only wastes time
    (CHALLENGE, CHALLENGE, [True]),    # the solver was already on and lost
])
async def test_a_refusal_the_solver_cannot_change_is_not_retried(monkeypatch, caplog, curl_page, browser_page, launches):
    seen = _tiers(monkeypatch, curl=(403, curl_page), browser=lambda solve: (403, browser_page))
    caplog.set_level(logging.INFO, "tools.web_tools")
    assert await wt._fetch_and_process_locally(URL) is None
    assert seen == launches
    assert "curl_cffi HTTP 403, then Scrapling HTTP 403, then httpx HTTP 403" in _trail(caplog)


@pytest.mark.asyncio
async def test_log_tells_a_crashed_browser_and_an_unloaded_tier_from_a_refusal(monkeypatch, caplog):
    crash = RuntimeError("Executable doesn't exist at chrome.exe\nCall log:\n  - <launching> ...")
    _tiers(monkeypatch, browser=lambda solve: crash)
    caplog.set_level(logging.INFO, "tools.web_tools")
    assert await wt._fetch_and_process_locally(URL) is None
    line = _trail(caplog)
    assert "curl_cffi not loaded, then Scrapling failed (RuntimeError: Executable doesn't exist" in line
    assert "Call log" not in line

    caplog.clear()
    _tiers(monkeypatch, curl=(200, ARTICLE))
    assert (await wt._fetch_raw(URL, timeout=5))[3] == "curl_cffi"
    assert "curl_cffi HTTP 200 (" in _trail(caplog) and "Scrapling" not in _trail(caplog)
