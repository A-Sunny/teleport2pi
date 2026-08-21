"""
TelePort2PI — Web Tools
Provides: web_search, fetch_url

Disabled by default. Set WEB_SEARCH_ENABLED = True in config to enable.
If no search provider is configured, returns a helpful message.

fetch_url uses Python's standard urllib (no extra dependency).
web_search requires a configured provider (currently DuckDuckGo HTML scrape fallback).
"""

from __future__ import annotations

import html
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

logger = logging.getLogger(__name__)

# User agent to use for web requests
_USER_AGENT = "TelePort2PI/2.0 (local AI agent)"


def make_web_tools(max_output: int = 10000, timeout: int = 15) -> dict:
    """Return web tool handlers."""

    def fetch_url(url: str) -> dict:
        """Fetch the text content of a URL."""
        if not url.startswith(("http://", "https://")):
            return {"success": False, "error": "Only http:// and https:// URLs are supported."}

        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(max_output * 4)  # read extra to strip HTML
                charset = resp.headers.get_content_charset() or "utf-8"
                text = raw.decode(charset, errors="replace")
        except urllib.error.HTTPError as e:
            return {"success": False, "error": f"HTTP {e.code}: {e.reason} — {url}"}
        except urllib.error.URLError as e:
            return {"success": False, "error": f"URL error: {e.reason}"}
        except Exception as e:
            return {"success": False, "error": f"Failed to fetch URL: {e}"}

        # Strip HTML tags for readability
        text = _strip_html(text)
        if len(text) > max_output:
            text = text[:max_output] + f"\n... (truncated at {max_output} chars)"

        return {"success": True, "output": text}

    def web_search(query: str, max_results: int = 5) -> dict:
        """
        Search the web for a query using DuckDuckGo HTML interface.
        No API key required. Results may be limited compared to a full API.
        """
        max_results = min(max_results, 10)
        encoded = urllib.parse.urlencode({"q": query, "ia": "web"})
        url = f"https://html.duckduckgo.com/html/?{encoded}"

        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": _USER_AGENT,
                "Accept": "text/html",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read(200_000)
                text = raw.decode("utf-8", errors="replace")
        except urllib.error.URLError as e:
            return {
                "success": False,
                "error": (
                    f"Web search failed: {e.reason}. "
                    "Check network connectivity or disable web search."
                ),
            }
        except Exception as e:
            return {"success": False, "error": f"Web search error: {e}"}

        # Extract result snippets from DuckDuckGo HTML
        results = _parse_ddg_results(text, max_results)
        if not results:
            return {
                "success": True,
                "output": f"No results found for: {query}",
            }

        lines = [f"Search results for: {query}\n"]
        for i, r in enumerate(results, 1):
            lines.append(f"{i}. {r['title']}\n   {r['url']}\n   {r['snippet']}\n")

        output = "\n".join(lines)
        if len(output) > max_output:
            output = output[:max_output] + "\n... (truncated)"
        return {"success": True, "output": output}

    return {"fetch_url": fetch_url, "web_search": web_search}


def register_web_tools(registry, max_output: int = 10000, timeout: int = 15) -> None:
    """Register web tools into the given ToolRegistry."""
    from .registry import Tool, PermissionLevel

    handlers = make_web_tools(max_output=max_output, timeout=timeout)

    registry.register(Tool(
        name="web_search",
        description=(
            "Search the web for a query using DuckDuckGo. "
            "Returns titles, URLs, and snippets. "
            "Use this when you need current information not in the workspace."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query string",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of results to return (default: 5, max: 10)",
                },
            },
            "required": ["query"],
        },
        handler=handlers["web_search"],
        permission=PermissionLevel.SAFE,
        category="Web",
    ))

    registry.register(Tool(
        name="fetch_url",
        description=(
            "Fetch the text content of a web page or URL. "
            "Strips HTML tags and returns readable text. "
            "Use for reading documentation, articles, or APIs."
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Full URL to fetch (must start with http:// or https://)",
                },
            },
            "required": ["url"],
        },
        handler=handlers["fetch_url"],
        permission=PermissionLevel.SAFE,
        category="Web",
    ))


# ---------------------------------------------------------------------------
# HTML helpers
# ---------------------------------------------------------------------------

def _strip_html(text: str) -> str:
    """Remove HTML tags and decode entities."""
    text = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s{3,}", "\n\n", text)
    return text.strip()


def _parse_ddg_results(html_text: str, max_results: int) -> list[dict]:
    """Extract search results from DuckDuckGo HTML response."""
    results = []
    # Match result blocks
    blocks = re.findall(
        r'class="result__body".*?class="result__snippet"[^>]*>(.*?)</a>',
        html_text,
        re.DOTALL,
    )

    # Simpler approach: match title + url + snippet separately
    titles = re.findall(r'class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>', html_text, re.DOTALL)
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html_text, re.DOTALL)

    for i, (url, title) in enumerate(titles[:max_results]):
        snippet = snippets[i] if i < len(snippets) else ""
        # DuckDuckGo wraps URLs — decode them
        if url.startswith("//duckduckgo.com/l/?"):
            parsed = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            url = parsed.get("uddg", [url])[0]
        results.append({
            "title": _strip_html(title).strip(),
            "url": url,
            "snippet": _strip_html(snippet).strip(),
        })

    return results
