"""Offline verification of the public PRAZ bulletin-board parser."""

LISTING_HTML = """
<html><body><table>
<tr>
  <td data-label="Tender Id"><a href="https://egp.praz.org.zw/Indexes/viewLiveTenderDetails/99129">99129</a></td>
  <td data-label="Control Number"><span>ZPWMA.RQF.MTB20.2026</span></td>
  <td data-label="Tender Reference Number"><span>Supply and delivery of Corporate wear</span></td>
  <td data-label="Required Supplier Categories Code"><span>GC009</span></td>
  <td data-label="Required Supplier Categories Name"><span>Corporate Wear</span></td>
  <td data-label="Procuring Entity"><span>ZIMBABWE PARKS AND WILDLIFE MANAGEMENT AUTHORITY</span></td>
  <td data-label="Procuring Entity"><span>Open</span></td>
  <td data-label="Publish Date"><span>26-Nov-2026 10:30 AM</span></td>
  <td data-label="Closing date"><span>03-Dec-2026 06:00 AM</span></td>
</tr>
</table></body></html>
"""

DETAIL_HTML = """
<html><body><div id="block_content">
<label>Tender Id :99129</label>
<label>Tender Reference Number: </label></br>ZPWMA.RQF.MTB20.2026</br></br>
<label>Class of Procurement: </label></br>Goods</br></br>
<label>Procurement Method: </label></br>Competitive Bidding Method</br></br>
<label>Delivery/Project Location: </label></br>HARARE</br></br>
<label>Procuring Entity: </label></br>ZIMBABWE PARKS AND WILDLIFE MANAGEMENT AUTHORITY</br></br>
<table><tr><td><b>Project Name:</b> </br>Supply and delivery of Corporate wear </td></tr></table>
<table><tr><td><b>Description:</b></br><p>Corporate wear for staff.</p></td></tr></table>
</div></body></html>
"""


def test_parse_listing(app, monkeypatch):
    from vouch.sources.praz import PrazAdapter

    with app.test_request_context():
        adapter = PrazAdapter()
    monkeypatch.setattr(adapter, "_get", lambda url: LISTING_HTML)
    adapter.max_pages = 1
    rows = adapter.fetch_listings(1)
    assert len(rows) == 1
    row = rows[0]
    assert row["external_id"] == "99129"
    assert row["reference"] == "ZPWMA.RQF.MTB20.2026"
    assert row["title"].startswith("Supply and delivery")
    assert row["status"] == "Open"
    assert row["closing_date"] is not None
    assert row["detail_url"].endswith("/99129")


def test_parse_detail(app, monkeypatch):
    from vouch.sources.praz import PrazAdapter

    with app.test_request_context():
        adapter = PrazAdapter()
    monkeypatch.setattr(adapter, "_get", lambda url: DETAIL_HTML)
    detail = adapter.fetch_detail("99129")
    assert detail["reference"] == "ZPWMA.RQF.MTB20.2026"
    assert detail["title"].startswith("Supply and delivery")
    assert detail["procurement_class"] == "Goods"
    assert "PARKS AND WILDLIFE" in detail["procuring_entity"]


def test_default_ca_bundle_includes_root_and_intermediate(app):
    """The default bundle must be self-contained: root + the intermediate PRAZ omits."""
    from pathlib import Path

    from vouch.sources.praz import PrazAdapter, praz_ca_bundle

    certs = Path(__file__).resolve().parents[1] / "vouch" / "sources" / "certs"
    bundle = Path(praz_ca_bundle())
    content = bundle.read_text()
    assert bundle.exists()
    assert content.count("BEGIN CERTIFICATE") == 2
    assert (certs / "SectigoPublicServerAuthenticationCADVR36.pem").read_text().strip() in content

    with app.test_request_context():
        assert PrazAdapter().ca_bundle == str(bundle)


def test_curl_fallback_uses_ca_bundle_and_stays_verified(app, monkeypatch):
    import requests

    from vouch.sources.praz import PrazAdapter

    with app.test_request_context():
        adapter = PrazAdapter()
    adapter.delay = 0

    calls = []

    class Result:
        returncode = 0
        stdout = "<html>ok</html>"
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return Result()

    def fake_get(*args, **kwargs):
        raise requests.exceptions.SSLError("unable to get local issuer certificate")

    monkeypatch.setattr("vouch.sources.praz.subprocess.run", fake_run)
    monkeypatch.setattr(adapter.session, "get", fake_get)

    assert adapter._get("https://egp.praz.org.zw/Indexes/index") == "<html>ok</html>"
    assert calls[0][calls[0].index("--cacert") + 1] == adapter.ca_bundle
    assert "-k" not in calls[0] and "--insecure" not in calls[0]
