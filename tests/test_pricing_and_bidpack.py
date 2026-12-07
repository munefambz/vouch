"""Tests for deterministic BOQ pricing, SME tender upload, and Bid Pack PDF export."""
from __future__ import annotations

import io
from decimal import Decimal

from vouch.services.pricing import calculate_line_usd, parse_cost_sheet


def test_parse_cost_sheet_skips_expired_quotes():
    csv_data = (
        "item_no,description,supplier_cost,currency,cost_unit,boq_units_per_cost_unit,markup_pct,notes\n"
        "1.02,Steel pole,96.65,USD,each,1,18,\n"
        "1.02,Steel pole,79.25,USD,each,1,18,OLD QUOTE - expired 30 June 2026. Do not use.\n"
    )
    active, skipped = parse_cost_sheet(csv_data)
    assert len(skipped) == 1
    assert active["1.02"]["supplier_cost"] == Decimal("96.65")


def test_calculate_line_usd_zig_and_unit_conversion():
    # ZiG conversion: 1249.98 / 26.5 = 47.16905... * 1.25 = 58.96
    rate_zig, amt_zig, missing = calculate_line_usd(
        quantity=Decimal("10"),
        supplier_cost=Decimal("1249.98"),
        currency="ZiG",
        boq_units_per_cost_unit=Decimal("1"),
        markup_pct=Decimal("25"),
        zig_usd_rate=Decimal("26.5"),
    )
    assert not missing
    assert rate_zig == Decimal("58.96")
    assert amt_zig == Decimal("589.60")

    # Unit conversion: 207.70 / 100 = 2.077 * 1.18 = 2.45086 -> 2.45 * 390 = 955.50
    rate_drum, amt_drum, missing2 = calculate_line_usd(
        quantity=Decimal("390"),
        supplier_cost=Decimal("207.70"),
        currency="USD",
        boq_units_per_cost_unit=Decimal("100"),
        markup_pct=Decimal("18"),
        zig_usd_rate=Decimal("26.5"),
    )
    assert not missing2
    assert rate_drum == Decimal("2.45")
    assert amt_drum == Decimal("955.50")

    # Missing price honesty
    r_miss, a_miss, is_miss = calculate_line_usd(
        quantity=Decimal("5"),
        supplier_cost=None,
        currency="USD",
        boq_units_per_cost_unit=Decimal("1"),
        markup_pct=Decimal("10"),
        zig_usd_rate=Decimal("26.5"),
    )
    assert is_miss is True
    assert r_miss is None and a_miss is None


def test_sme_upload_boq_and_bid_pack_pdf(demo_client):
    # 1. SME user can open & upload a tender TXT/PDF
    assert demo_client.get("/opportunities/upload").status_code == 200
    resp = demo_client.post(
        "/opportunities/upload",
        data={
            "title": "Solar Street Lights Test",
            "reference": "KCC/TEST/01",
            "file": (io.BytesIO(b"Supply 60W solar street lights.\n[R-01] (Mandatory) Valid ZIMRA tax clearance."), "tender.txt"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Solar Street Lights Test" in resp.data

    # 2. Open workspace for tender 1 and upload cost_sheet + boq_blank
    ws_resp = demo_client.get("/workspace/1")
    assert ws_resp.status_code == 200

    cost_csv = (
        "item_no,description,supplier_cost,currency,cost_unit,boq_units_per_cost_unit,markup_pct,notes\n"
        "1.01,Solar LED,100.00,USD,each,1,20,\n"
        "1.02,Old item,50.00,USD,each,1,10,OLD QUOTE - expired\n"
    ).encode()
    boq_csv = (
        "item_no,description,unit,quantity,unit_rate,amount\n"
        "1.01,Solar LED,No,2,,\n"
        "1.02,Unmatched item,No,1,,\n"
        "3.01,Provisional sum: permits,Sum,1,500.00,500.00\n"
    ).encode()
    up = demo_client.post(
        "/workspace/1/boq/upload",
        data={
            "cost_sheet": (io.BytesIO(cost_csv), "cost_sheet.csv"),
            "boq_blank": (io.BytesIO(boq_csv), "boq_blank.csv"),
            "zig_usd_rate": "26.5",
            "contingency_pct": "10",
            "vat_pct": "15",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert up.status_code == 200
    assert b"240.00" in up.data  # 2 * (100 * 1.20) = 240.00
    assert b"Unpriced" in up.data

    # 3. Bid Pack report & PDF export
    rep = demo_client.get("/workspace/1/report")
    assert rep.status_code == 200
    assert b"Complete Bid Pack" in rep.data

    pdf_resp = demo_client.get("/workspace/1/bid-pack.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"
    assert pdf_resp.data.startswith(b"%PDF")
