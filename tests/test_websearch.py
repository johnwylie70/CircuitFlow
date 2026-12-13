"""Web search/read: parsers, provider chain, keyed providers, URL guard."""
from __future__ import annotations

import json

import pytest

from circuitflow import websearch


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(websearch, "_GAP_SECONDS", 0.0)
    websearch._reset_state()
    yield
    websearch._reset_state()


DDG_HTML = """
<html><body>
<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa%3Fx%3D1&rut=abc">Example <b>A</b></a></h2><a class="result__snippet">The first snippet.</a></div>
<div class="result result--ad"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fads.example%2F">An ad</a></h2></div>
<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fb">Example B</a></h2><a class="result__snippet">Second.</a></div>
<div class="result"><h2><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa%3Fx%3D1">Duplicate of A</a></h2></div>
</body></html>
"""

DDG_LITE = """
<html><body><table>
<tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2F">Example</a></td></tr>
<tr><td class="result-snippet">Lite snippet.</td></tr>
</table></body></html>
"""

BING_HTML = """
<html><body><ol>
<li class="b_algo"><h2><a href="https://example.com/page">Bing result</a></h2><div class="b_caption"><p>Caption text.</p></div></li>
</ol></body></html>
"""

BRAVE_HTML = """
<html><body>
<div class="snippet" data-type="web"><a href="https://example.com/brave"><span class="title">Brave result</span></a><div class="generic-snippet"><div class="content">Brave snippet.</div></div></div>
</body></html>
"""


def _route(table):
    calls = []

    def fake_fetch(url, headers=None, method="GET", data=None, timeout=30.0):
        calls.append({"url": url, "headers": headers or {}, "method": method, "data": data})
        for needle, response in table:
            if needle in url:
                return response
        return 404, "", url

    return fake_fetch, calls


def test_engine_parsers(monkeypatch):
    fetch, _calls = _route([
        ("lite.duckduckgo", (200, DDG_LITE, "")),
        ("bing.com/search", (200, BING_HTML, "")),
        ("html.duckduckgo", (200, DDG_HTML, "")),
        ("search.brave.com", (200, BRAVE_HTML, "")),
    ])
    monkeypatch.setattr(websearch, "_fetch", fetch)
    out = websearch.web_search("anything", config={"search": {"providers": ["circuitry"]}})
    assert out["ok"] and out["results"][0]["title"] == "Example"
    assert out["results"][0]["snippet"] == "Lite snippet."


def test_ddg_html_and_brave_parsers_directly():
    results = websearch._parse_ddg_html(DDG_HTML, 6)
    assert [r["title"] for r in results] == ["Example A", "Example B"]
    assert results[0]["url"] == "https://example.com/a?x=1"
    brave = websearch._parse_brave_html(BRAVE_HTML, 6)
    assert brave[0]["title"] == "Brave result" and brave[0]["snippet"] == "Brave snippet."
    bing = websearch._parse_bing(BING_HTML, 6)
    assert bing[0]["url"] == "https://example.com/page"


def test_chain_skips_a_refusing_engine(monkeypatch):
    fetch, _calls = _route([
        ("lite.duckduckgo", (403, "blocked", "")),
        ("bing.com/search", (200, BING_HTML, "")),
    ])
    monkeypatch.setattr(websearch, "_fetch", fetch)
    out = websearch.web_search("anything")
    assert out["ok"] and out["engine"] == "circuitry"
    assert out["results"][0]["title"] == "Bing result"


def test_keyed_providers_parse_and_send_keys(monkeypatch):
    seen = {}

    def fake_fetch(url, headers=None, method="GET", data=None, timeout=30.0):
        seen[url.split("/")[2]] = {"headers": headers or {}, "data": data}
        if "brave" in url:
            return 200, json.dumps({"web": {"results": [
                {"title": "B", "url": "https://b.example", "description": "brave snip"}]}}), url
        if "tavily" in url:
            return 200, json.dumps({"results": [
                {"title": "T", "url": "https://t.example", "content": "tavily snip"}]}), url
        if "exa" in url:
            return 200, json.dumps({"results": [
                {"title": "E", "url": "https://e.example", "highlights": ["exa snip"]}]}), url
        if "serper" in url:
            return 200, json.dumps({"organic": [
                {"title": "S", "url": "https://s.example", "snippet": "serper snip"}]}), url
        if "bing.microsoft" in url:
            return 200, json.dumps({"webPages": {"value": [
                {"name": "MS", "url": "https://ms.example", "snippet": "bing api snip"}]}}), url
        if "custom.internal" in url:
            return 200, json.dumps({"results": [
                {"name": "C", "link": "https://c.example", "description": "custom snip"}]}), url
        return 404, "", url

    monkeypatch.setattr(websearch, "_fetch", fake_fetch)
    monkeypatch.setenv("BRAVE_API_KEY", "brave-key")
    monkeypatch.setenv("TAVILY_API_KEY", "tavily-key")
    monkeypatch.setenv("EXA_API_KEY", "exa-key")
    monkeypatch.setenv("SERPER_API_KEY", "serper-key")
    monkeypatch.setenv("BING_API_KEY", "bing-key")

    out = websearch.web_search("q", config={"search": {"providers": ["brave"]}})
    assert out["results"][0]["snippet"] == "brave snip"
    assert seen["api.search.brave.com"]["headers"]["X-Subscription-Token"] == "brave-key"

    out = websearch.web_search("q2", config={"search": {"providers": ["tavily"]}})
    assert out["results"][0]["title"] == "T"
    assert seen["api.tavily.com"]["headers"]["Authorization"] == "Bearer tavily-key"

    out = websearch.web_search("q3", config={"search": {"providers": ["exa"]}})
    assert out["results"][0]["snippet"] == "exa snip"
    assert seen["api.exa.ai"]["headers"]["x-api-key"] == "exa-key"

    out = websearch.web_search("q4", config={"search": {"providers": ["serper"]}})
    assert out["results"][0]["title"] == "S"

    out = websearch.web_search("q5", config={"search": {"providers": ["bing"]}})
    assert out["results"][0]["title"] == "MS"
    assert seen["api.bing.microsoft.com"]["headers"]["Ocp-Apim-Subscription-Key"] == "bing-key"

    out = websearch.web_search("q6", config={"search": {
        "providers": ["custom"], "url": "https://custom.internal/search"}})
    assert out["results"][0]["title"] == "C" and out["results"][0]["url"] == "https://c.example"


def test_failures_are_recorded_for_the_board_banner(monkeypatch):
    def refused(url, headers=None, method="GET", data=None, timeout=30.0):
        return 403, "blocked", url

    monkeypatch.setattr(websearch, "_fetch", refused)
    out = websearch.web_search("anything")
    assert out["ok"] is False
    failures = websearch.recent_failures()
    assert failures and failures[-1]["provider"] == "circuitry"
    assert "refused" in failures[-1]["error"]


def test_missing_key_falls_through_and_names_the_env(monkeypatch):
    for var in ("BRAVE_API_KEY", "TAVILY_API_KEY", "EXA_API_KEY", "SERPER_API_KEY",
                "BING_API_KEY", "CIRCUITFLOW_SEARCH_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    out = websearch.web_search("q", config={"search": {"providers": ["tavily"]}})
    assert out["ok"] is False and "TAVILY_API_KEY" in out["error"]


def test_resolve_search_config_precedence(monkeypatch):
    for var in ("BRAVE_API_KEY", "CIRCUITFLOW_SEARCH_API_KEY", "CIRCUITFLOW_SEARCH_PROVIDER"):
        monkeypatch.delenv(var, raising=False)
    assert websearch.resolve_search_config()["providers"] == ["circuitry"]
    monkeypatch.setenv("CIRCUITFLOW_SEARCH_PROVIDER", "brave")
    monkeypatch.setenv("BRAVE_API_KEY", "conventional")
    assert websearch.resolve_search_config()["keys"]["brave"] == "conventional"
    cfg = websearch.resolve_search_config(
        {"search": {"providers": ["tavily"], "keys": {"tavily": "MY_TAVILY_ENV"}}},
        environ={"MY_TAVILY_ENV": "from-config-env"})
    assert cfg["providers"] == ["tavily"] and cfg["keys"]["tavily"] == "from-config-env"


def test_web_read_guard_and_extraction(monkeypatch):
    assert websearch.web_read("http://localhost:8765/admin")["ok"] is False
    assert websearch.web_read("http://user:pw@example.com/")["ok"] is False
    assert websearch.web_read("ftp://example.com/x")["ok"] is False
    html = ("<html><head><title>Doc title</title></head><body>"
            "<nav>menu links</nav><main><h1>Heading</h1>"
            "<p>First paragraph with <a href='/other'>a link</a>.</p>"
            "<script>evil()</script><p>Second paragraph.</p></main></body></html>")

    def fake_fetch(url, headers=None, method="GET", data=None, timeout=30.0):
        return 200, html, url

    monkeypatch.setattr(websearch, "_fetch", fake_fetch)
    out = websearch.web_read("https://example.com/doc")
    assert out["ok"] and out["title"] == "Doc title"
    assert "First paragraph" in out["text"] and "evil" not in out["text"]
    assert "menu links" not in out["text"]
    assert out["links"] == [{"text": "a link", "url": "https://example.com/other"}]
    assert "UNTRUSTED" not in out["note"] and "web page" in out["note"]


def test_web_tools_grant_and_station_presets(tmp_path):
    from circuitflow.harness.tools import Workspace, build_tools, expand_grants
    from circuitflow.stations import ROLES

    assert expand_grants(["web"]) == ["web_search", "web_read"]
    tools = build_tools(Workspace(tmp_path), ["web"])
    assert set(tools) == {"web_search", "web_read"}
    assert "web" in ROLES["plan"]["tools"]
    assert "web" in ROLES["review"]["tools"]
