"""Safe markdown rendering for AI answers (tables, lists, headings, links)."""
from __future__ import annotations

import bleach
import markdown

ALLOWED_TAGS = {
    "p", "br", "strong", "em", "b", "i", "code", "pre",
    "ul", "ol", "li", "blockquote",
    "h1", "h2", "h3", "h4",
    "table", "thead", "tbody", "tr", "th", "td",
    "a", "hr",
}
ALLOWED_ATTRIBUTES = {"a": ["href", "title", "target", "rel"]}


def render_markdown(text: str | None) -> str:
    """Convert assistant markdown to sanitized HTML safe for the browser."""
    html = markdown.markdown(
        text or "", extensions=["tables", "sane_lists", "fenced_code"]
    )
    return bleach.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        protocols=["http", "https", "mailto"],
        strip=True,
    )
