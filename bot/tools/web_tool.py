"""
TelePort2PI — Web Tools
Provides: web_search, fetch_url

Enabled by default (WEB_SEARCH_ENABLED = True); otherwise set it to False.
fetch_url refuses loopback, private, link-local and reserved IPs
(SSRF protection): the agent must never reach Ollama, the router, or
other LAN services. Redirects are followed manually and re-validated.

web_search uses the maintained `ddgs` metasearch library (Bing/Brave/
DuckDuckGo/Google), falling back to a direct DuckDuckGo HTML scrape if
ddgs is unavailable or errors. No API key required.
"""

from __future__ import annotations

import html
import ipaddress
import logging
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

logger = logging.getLogger(__name__)

# User agent to use for web requests
_USER_AGENT = "TelePort2PI/2.0 (local AI agent)"

_MAX_REDIRECTS = 5


def _is_public_url(url: str) -> bool:
    """True only if *url* resolves exclusively to public (routable) IPs.

    Blocks SSRF against loopback (Ollama on :11434), private/LAN,
    link-local (cloud metadata 169.254.169.254) and reserved ranges.
    Unresolvable hosts and mixed public+private answers are rejected.
    """
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    # Credentials in the authority ("https://user@host") are a classic
    # confusion trick and never legitimate for this tool.
    if parsed.username or parsed.password:
        return False
    host = parsed.hostname
    if not host:
        return False

    # Literal IP hosts: classify directly, no DNS involved.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        return not (
            literal.is_private
            or literal.is_loopback
            or literal.is_link_local
            or literal.is_multicast
            or literal.is_reserved
            or literal.is_unspecified
        )

    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    if not infos:
        return False
    for info in infos:
        sockaddr = info[4]
        ip_str = sockaddr[0] if sockaddr else ""
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return True


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse automatic redirects — the caller re-validates each hop."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def _fetch_public(url: str, timeout: int, max_bytes: int):
    """Fetch *url* following redirects manually, re-validating each hop.

    Returns ``(final_url, raw_bytes, charset)``.
    Raises ValueError for blocked URLs / too many redirects; lets
    urllib/http.client/socket errors propagate for the caller to map.
    """
    opener = urllib.request.build_opener(_NoRedirectHandler())
    current = url
    for _ in range(_MAX_REDIRECTS + 1):
        if not _is_public_url(current):
            raise ValueError(f"Blocked non-public URL: {current}")
        req = urllib.request.Request(current, headers={"User-Agent": _USER_AGENT})
        # urlopen raises HTTPError for 3xx when redirects are disabled;
        # HTTPError doubles as the response object.
        try:
            resp = opener.open(req, timeout=timeout)  # noqa: S310 (validated above)
        except urllib.error.HTTPError as e:
            resp = e
            if e.code not in (301, 302, 303, 307, 308):
                raise
        try:
            if getattr(resp, "status", getattr(resp, "code", 200)) in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location") if resp.headers else None
                if not location:
                    raise ValueError("Redirect without Location header")
                current = urllib.parse.urljoin(current, location)
                continue
            charset = "utf-8"
            try:
                charset = resp.headers.get_content_charset() or "utf-8"
            except Exception:
                pass
            raw = resp.read(max_bytes) if hasattr(resp, "read") else b""
            return current, raw, charset
        finally:
            try:
                resp.close()
            except Exception:
                pass
    raise ValueError("Too many redirects")


def _search_via_ddgs(query: str, max_results: int, timeout: int) -> Optional[list[dict]]:
    """Search via the maintained `ddgs` metasearch library.

    Returns a list of {title, url, snippet}, [] for a genuine no-hit, or
    None when ddgs is unavailable/errors (caller falls back to the HTML
    scrape). ddgs aggregates Bing/Brave/DuckDuckGo/Google/... and handles
    the bot-wall/evasion dance upstream — far more reliable than scraping.
    """
    try:
        from ddgs import DDGS
    except ImportError:
        logger.debug("ddgs not installed — falling back to DuckDuckGo HTML scrape")
        return None
    try:
        raw_results = DDGS(timeout=timeout).text(
            query, max_results=max_results, backend="auto"
        )
    except TypeError:
        # Older/newer ddgs signatures vary; retry with the minimal form.
        try:
            raw_results = DDGS(timeout=timeout).text(query, max_results=max_results)
        except Exception as e:
            logger.warning("ddgs search failed (%s) — falling back to HTML scrape", e)
            return None
    except Exception as e:
        logger.warning("ddgs search failed (%s) — falling back to HTML scrape", e)
        return None

    results = []
    for r in raw_results or []:
        if not isinstance(r, dict):
            continue
        url = r.get("href") or r.get("url") or ""
        if not url:
            continue
        results.append({
            "title": _strip_html(str(r.get("title", ""))).strip() or url,
            "url": url,
            "snippet": _strip_html(str(r.get("body") or r.get("snippet") or "")).strip(),
        })
    return results[:max_results]


def _search_via_ddg_html(query: str, max_results: int, timeout: int) -> list[dict]:
    """Last-resort direct DuckDuckGo HTML scrape (legacy path).

    DDG increasingly serves an anomaly/bot wall to scrapers, so this may
    return [] — callers treat that as "no results", same as before.
    """
    encoded = urllib.parse.urlencode({"q": query, "ia": "web"})
    url = f"https://html.duckduckgo.com/html/?{encoded}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _USER_AGENT, "Accept": "text/html"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed DDG host)
            raw = resp.read(200_000)
            text = raw.decode("utf-8", errors="replace")
    except Exception as e:
        logger.warning("DuckDuckGo HTML scrape fallback failed: %s", e)
        return []
    return _parse_ddg_results(text, max_results)


def make_web_tools(max_output: int = 10000, timeout: int = 15) -> dict:
    """Return web tool handlers."""

    def fetch_url(url: str) -> dict:
        """Fetch the text content of a URL (public IPs only — SSRF-safe)."""
        if not url.startswith(("http://", "https://")):
            return {"success": False, "error": "Only http:// and https:// URLs are supported."}
        if not _is_public_url(url):
            return {
                "success": False,
                "error": "Blocked: URL resolves to a non-public address "
                "(loopback/private/link-local). Only public URLs can be fetched.",
            }

        try:
            _final_url, raw, charset = _fetch_public(url, timeout, max_output * 4)
            text = raw.decode(charset, errors="replace")
        except ValueError as e:
            return {"success": False, "error": str(e)}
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
        Search the web via the `ddgs` metasearch library (Bing/Brave/
        DuckDuckGo/Google, maintained upstream). Falls back to a direct
        DuckDuckGo HTML scrape if ddgs is missing or errors. No API key.
        """
        max_results = min(max_results, 10)
        results = _search_via_ddgs(query, max_results, timeout)
        if results is None:
            results = _search_via_ddg_html(query, max_results, timeout)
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
            "Search the web for a query (metasearch across Bing/Brave/DuckDuckGo/Google). "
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
