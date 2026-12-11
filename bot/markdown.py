"""
TelePort2PI — Telegram MarkdownV2 rendering for model output.

LLMs emit GitHub-flavored markdown (**bold**, *italic*, `code`, lists).
Sending that as plain text leaks literal ** markers; sending it as
legacy Markdown breaks on stray _/*/[/` characters. This module tries
MarkdownV2 (with proper escaping) and falls back to plain text so a
message is never lost because of a parse error.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

# Characters Telegram requires escaping in MarkdownV2 (outside code spans)
_MD2_SPECIAL = r"_*[]()~`>#+-=|{}.!"


def escape_md2(text: str) -> str:
    """Escape Telegram MarkdownV2 specials in plain (non-markup) text."""
    # Backslash first so we don't double-escape our own inserts
    text = text.replace("\\", "\\\\")
    return re.sub(r"([_*\[\]()~`>#+\-=|{}.!])", r"\\\1", text)


def _code_span_escaper(match: "re.Match") -> str:
    inner = match.group(1)
    # Inside backticks only \ and ` need escaping
    inner = inner.replace("\\", "\\\\").replace("`", "\\`")
    return f"`{inner}`"


def _linkify(match: "re.Match") -> str:
    label, url = match.group(1), match.group(2)
    if url.startswith(("http://", "https://")):
        return f"[{escape_md2(label)}]({url})"
    return match.group(0)


def to_markdown_v2(text: str) -> str:
    """Convert common LLM markdown to Telegram MarkdownV2.

    Handles: **bold**, __bold__, *italic*, _italic_, `code spans`,
    ``` fenced blocks (kept, content escaped), [links](url), headings
    (# → bold), and bullet lists (- / * → •). Everything else gets
    escaped so stray characters can't break parsing.
    """
    if not text:
        return text

    # 1) Protect fenced code blocks and inline code spans by tokenizing
    code_blocks: list[str] = []

    def _stash_fence(m: "re.Match") -> str:
        code_blocks.append(m.group(0))
        return f"\x00FENCE{len(code_blocks) - 1}\x00"

    text = re.sub(r"```[^\n]*\n(.*?)```", _stash_fence, text, flags=re.DOTALL)

    code_spans: list[str] = []

    def _stash_span(m: "re.Match") -> str:
        code_spans.append(m.group(1))
        return f"\x00SPAN{len(code_spans) - 1}\x00"

    text = re.sub(r"`([^`\n]+)`", _stash_span, text)

    # 2) Headings → bold line
    text = re.sub(r"(?m)^#{1,6}\s+(.*)$", r"**\1**", text)
    # 3) Links [label](url) — keep as MarkdownV2 links, escape the label
    text = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", _linkify, text)
    # 4) Bold: **x** and __x__ → **x** (MarkdownV2 bold)
    text = re.sub(r"\*\*([^*]+)\*\*", r"**\1**", text)
    text = re.sub(r"__([^_]+)__", r"**\1**", text)
    # 5) Italic: *x* (single stars, not already bold) → _x_; leave _x_ as-is
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"_\1_", text)

    # 6) Bullet lists: leading "- " / "* " → "• " (before escaping, so the
    #    dash doesn't become \-)
    text = re.sub(r"(?m)^(\s*)[-*]\s+", r"\1• ", text)

    # 7) Protect intentional markup so the escape pass can't touch it.
    #    Order matters: links first (URLs may contain _ that the italic
    #    regex would otherwise pair across), then italics, then bold.
    links: list[str] = []

    def _stash_link(m: "re.Match") -> str:
        links.append(m.group(0))
        return f"\x00LINK{len(links) - 1}\x00"

    text = re.sub(r"\[[^\]]*\]\([^)]*\)", _stash_link, text)

    italics: list[str] = []

    def _stash_italic(m: "re.Match") -> str:
        italics.append(m.group(1))
        return f"\x00ITAL{len(italics) - 1}\x00"

    # Word-boundary italics only: "_word word_" — underscores glued inside
    # words (my_file.py) are literals, not emphasis.
    text = re.sub(r"(?<![\w])_([^_\n]+)_(?![\w])", _stash_italic, text)
    text = text.replace("**", "\x00BOLD\x00")

    # 8) Escape everything else (stray _ * [ ] . ! etc. become literal-safe)
    text = escape_md2(text)

    # 9) Restore protected markup
    text = text.replace("\x00BOLD\x00", "**")
    for i, link in enumerate(links):
        text = text.replace(f"\x00LINK{i}\x00", link)
    for i, inner in enumerate(italics):
        # Inner text was NOT escaped (it was stashed before the pass);
        # escape it now so stray specials inside italics stay literal.
        text = text.replace(f"\x00ITAL{i}\x00", f"_{escape_md2(inner)}_")

    # 7) Restore code spans (escape \ and ` inside)
    for i, span in enumerate(code_spans):
        esc = span.replace("\\", "\\\\").replace("`", "\\`")
        text = text.replace(f"\x00SPAN{i}\x00", f"`{esc}`")
    # 8) Restore fenced blocks: ```lang\n...\n``` with content escaped
    for i, fence in enumerate(code_blocks):
        m = re.match(r"```([^\n]*)\n(.*?)```", fence, flags=re.DOTALL)
        if m:
            lang, code = m.group(1).strip(), m.group(2)
            code = code.replace("\\", "\\\\").replace("`", "\\`")
            text = text.replace(f"\x00FENCE{i}\x00", f"```{lang}\n{code}```")
        else:
            text = text.replace(f"\x00FENCE{i}\x00", fence)
    return text


async def send_model_text(message, text: str) -> None:
    """Send model output as MarkdownV2, falling back to plain text.

    ``message`` is a telegram Message (anything with an awaitable
    ``reply_text(text, parse_mode=...)``).
    """
    from telegram.constants import ParseMode
    from telegram.error import BadRequest

    if not text:
        return
    rendered = to_markdown_v2(text)
    try:
        await message.reply_text(rendered, parse_mode=ParseMode.MARKDOWN_V2)
    except BadRequest as e:
        logger.debug("MarkdownV2 render rejected (%s) — sending plain text", e)
        await message.reply_text(text)
    except Exception as e:
        # Any other parse-ish failure: still deliver the text plainly
        logger.debug("MarkdownV2 send failed (%s) — sending plain text", e)
        await message.reply_text(text)
