"""Assistant answers render as safe HTML with real tables."""


def test_markdown_tables_and_sanitization():
    from vouch.services.rich_text import render_markdown

    html = render_markdown(
        "| Requirement | Status |\n|---|---|\n| Tax clearance | Verified |\n\n"
        "**Ready**\n\n<script>alert('x')</script>"
    )
    assert "<table>" in html
    assert "<th>Requirement</th>" in html
    assert "<td>Verified</td>" in html
    assert "<strong>Ready</strong>" in html
    assert "<script" not in html


def test_markdown_keeps_safe_links():
    from vouch.services.rich_text import render_markdown

    html = render_markdown("[Open](https://vouch.2030.co.zw/tenders/1) and [bad](javascript:alert(1))")
    assert 'href="https://vouch.2030.co.zw/tenders/1"' in html
    assert "javascript:" not in html
