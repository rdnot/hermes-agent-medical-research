"""Upstream reports an anti-bot challenge page as "not read" in ``_dispatch_extract``. The fork's local
backend returns before that point, so ``web_extract_tool`` must apply the same check to local results:
a challenge page served with HTTP 200 is never page content."""
from __future__ import annotations

import json

import pytest

from agent import web_search_registry
from tools import web_tools as wt

URL = "https://journal.example/article"
NEXT = "https://journal.example/open"
FILLER = "<script>window._cf_opt={x:'" + "a" * 6000 + "'};</script>"
ARTICLE = ("<html><head><title>Septic shock</title></head><body><article><h1>Septic shock</h1><p>Give broad-spectrum "
           "antibiotics within one hour of recognition and measure lactate.</p></article></body></html>")
CLOUDFLARE = ("<html><head><title>Just a moment...</title></head><body><noscript><div class='h2'><span>Enable "
              "JavaScript and cookies to continue</span></div></noscript>" + FILLER + "</body></html>")
UNTITLED = ("<html><head></head><body><p>We've detected unusual activity from your computer network</p><p>To continue, "
            "please click the box below to let us know you're not a robot.</p></body></html>")
HELP = ("<html><head><title>Support</title></head><body><article><p>If you see \"Verifying you are human\" and "
        "\"example.com needs to review the security of your connection\", clear your cookies and reload.</p></article>"
        "</body></html>")


class _Cloud:
    name = "cloud"

    def supports_extract(self) -> bool:
        return True


@pytest.fixture
def serve(monkeypatch):
    """Serve ``pages`` from the local tiers (HTTP 200); returns (run, urls the cloud backend was given)."""
    sent: list[str] = []

    async def _safe(_url):
        return True

    async def _cloud(_provider, urls, _format):
        sent.extend(urls)
        return [{"url": u, "title": "Cloud", "content": "cloud text", "raw_content": "cloud text"} for u in urls]

    async def _run(pages: dict[str, str], *, cloud: bool = True) -> list[dict]:
        async def _raw(url, _timeout=60):
            return pages[url].encode(), {"content-type": "text/html"}, 200, "httpx", url

        monkeypatch.setattr(wt, "_fetch_raw", _raw)
        monkeypatch.setattr(web_search_registry, "get_active_extract_provider", lambda: _Cloud() if cloud else None)
        return json.loads(await wt.web_extract_tool(list(pages)))["results"]

    monkeypatch.setattr(wt, "HAS_SCRAPLING", False)
    monkeypatch.setattr("tools.web_tools_local_deps.ensure_local_fetcher_stack", lambda _globals: None)
    monkeypatch.setattr(wt, "_get_extract_backend", lambda: "local")
    monkeypatch.setattr(wt, "_load_web_config", dict)
    monkeypatch.setattr(wt, "_ensure_web_plugins_loaded", lambda: None)
    monkeypatch.setattr(wt, "check_website_access", lambda _url: None)
    monkeypatch.setattr(wt, "async_is_safe_url", _safe)
    monkeypatch.setattr(wt, "_dispatch_extract", _cloud)
    return _run, sent


@pytest.mark.asyncio
@pytest.mark.parametrize("page", [CLOUDFLARE, UNTITLED], ids=["cloudflare", "untitled"])
async def test_a_local_challenge_page_goes_to_the_cloud_backend_in_its_own_position(serve, page):
    run, sent = serve
    first, second = await run({URL: page, NEXT: ARTICLE})
    assert sent == [URL]
    assert first["content"] == "cloud text"
    assert "antibiotics within one hour" in second["content"]


@pytest.mark.asyncio
async def test_without_a_cloud_backend_the_error_names_the_challenge(serve):
    run, _sent = serve
    first, second = await run({URL: CLOUDFLARE, NEXT: ARTICLE}, cloud=False)
    assert "anti-bot" in first["error"]
    assert not first["content"]
    assert not second.get("error")


@pytest.mark.asyncio
@pytest.mark.parametrize(("page", "text"), [(ARTICLE, "lactate"), (HELP, "clear your cookies")],
                         ids=["article", "help"])
async def test_a_page_that_only_mentions_a_challenge_is_read_locally(serve, page, text):
    run, sent = serve
    (entry,) = await run({URL: page})
    assert sent == []
    assert text in entry["content"]
