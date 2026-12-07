"""Deterministic Bill of Quantities (BOQ) and cost-sheet pricing engine.

All arithmetic uses Decimal with ROUND_HALF_UP to cents — never LLM math.
Expired quotes are rejected and missing cost items are flagged, never invented.
"""
from __future__ import annotations

import csv
import io
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from ..extensions import db
from ..models import BidWorkspace, BoqItem

CENT = Decimal("0.01")


def _dec(val, default: str | None = None) -> Decimal | None:
    if val is None:
        return Decimal(default) if default is not None else None
    raw = str(val).strip().replace(",", "")
    if not raw:
        return Decimal(default) if default is not None else None
    try:
        return Decimal(raw)
    except InvalidOperation:
        return Decimal(default) if default is not None else None


def _is_expired_quote(notes: str) -> bool:
    low = (notes or "").lower()
    return any(tok in low for tok in ("old quote", "expired", "do not use", "invalid"))


def _is_provisional_row(item_no: str, description: str, unit: str, prefilled_rate: Decimal | None) -> bool:
    low_desc = (description or "").lower()
    low_unit = (unit or "").lower()
    if "provisional sum" in low_desc or low_unit == "sum":
        return True
    if (item_no or "").startswith("3.") and prefilled_rate is not None:
        return True
    return False


def parse_cost_sheet(csv_text: str) -> tuple[dict[str, dict], list[str]]:
    """Parse cost_sheet.csv into active item_no -> row dict, skipping expired quotes."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    active: dict[str, dict] = {}
    skipped: list[str] = []
    for row in reader:
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        item_no = norm.get("item_no", "")
        if not item_no:
            continue
        notes = norm.get("notes", "")
        if _is_expired_quote(notes):
            skipped.append(f"{item_no}: {notes}")
            continue
        active[item_no] = {
            "item_no": item_no,
            "description": norm.get("description", ""),
            "supplier_cost": _dec(norm.get("supplier_cost")),
            "currency": (norm.get("currency") or "USD").upper(),
            "cost_unit": norm.get("cost_unit") or "each",
            "boq_units_per_cost_unit": _dec(norm.get("boq_units_per_cost_unit"), "1") or Decimal("1"),
            "markup_pct": _dec(norm.get("markup_pct"), "0") or Decimal("0"),
            "notes": notes,
        }
    return active, skipped


def parse_boq_blank(csv_text: str) -> list[dict]:
    """Parse boq_blank.csv into a list of BOQ line dicts."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    rows: list[dict] = []
    for row in reader:
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        desc = norm.get("description", "")
        if not desc:
            continue
        rows.append({
            "item_no": norm.get("item_no", ""),
            "description": desc,
            "unit": norm.get("unit") or "No",
            "quantity": _dec(norm.get("quantity"), "1") or Decimal("1"),
            "unit_rate": _dec(norm.get("unit_rate")),
            "amount": _dec(norm.get("amount")),
        })
    return rows


def calculate_line_usd(
    *,
    quantity: Decimal,
    supplier_cost: Decimal | None,
    currency: str,
    boq_units_per_cost_unit: Decimal,
    markup_pct: Decimal,
    zig_usd_rate: Decimal,
    is_provisional: bool = False,
    prefilled_rate: Decimal | None = None,
) -> tuple[Decimal | None, Decimal | None, bool]:
    """Return (unit_rate_usd, amount_usd, is_missing_price)."""
    if is_provisional and prefilled_rate is not None:
        rate = prefilled_rate.quantize(CENT, rounding=ROUND_HALF_UP)
        amt = (quantity * rate).quantize(CENT, rounding=ROUND_HALF_UP)
        return rate, amt, False

    if supplier_cost is None:
        if prefilled_rate is not None:
            rate = prefilled_rate.quantize(CENT, rounding=ROUND_HALF_UP)
            amt = (quantity * rate).quantize(CENT, rounding=ROUND_HALF_UP)
            return rate, amt, False
        return None, None, True

    cur = (currency or "USD").upper()
    if cur in {"ZIG", "ZWG"}:
        if zig_usd_rate <= 0:
            return None, None, True
        cost_usd = supplier_cost / zig_usd_rate
    else:
        cost_usd = supplier_cost

    divisor = boq_units_per_cost_unit if boq_units_per_cost_unit > 0 else Decimal("1")
    unit_cost_usd = cost_usd / divisor
    rate = (unit_cost_usd * (Decimal("1") + markup_pct / Decimal("100"))).quantize(
        CENT, rounding=ROUND_HALF_UP
    )
    amt = (quantity * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    return rate, amt, False


def build_workspace_boq(
    workspace: BidWorkspace,
    *,
    cost_csv: str | None = None,
    boq_csv: str | None = None,
    zig_usd_rate: float | None = None,
) -> dict:
    """Populate or reprice workspace.boq_items deterministically."""
    if zig_usd_rate is not None and zig_usd_rate > 0:
        workspace.zig_usd_rate = float(zig_usd_rate)
    rate_dec = Decimal(str(workspace.zig_usd_rate or 26.5))

    costs: dict[str, dict] = {}
    skipped: list[str] = []
    if cost_csv:
        costs, skipped = parse_cost_sheet(cost_csv)

    if boq_csv:
        boq_rows = parse_boq_blank(boq_csv)
    elif workspace.boq_items:
        boq_rows = [
            {
                "item_no": it.item_no,
                "description": it.description,
                "unit": it.unit,
                "quantity": Decimal(str(it.quantity)),
                "unit_rate": Decimal(str(it.unit_rate_usd)) if it.is_provisional and it.unit_rate_usd is not None else None,
                "existing_cost": Decimal(str(it.supplier_cost)) if it.supplier_cost is not None else None,
                "existing_currency": it.currency,
                "existing_cost_unit": it.cost_unit,
                "existing_divisor": Decimal(str(it.boq_units_per_cost_unit or 1)),
                "existing_markup": Decimal(str(it.markup_pct or 0)),
                "is_provisional": it.is_provisional,
            }
            for it in workspace.boq_items
        ]
    else:
        boq_rows = [
            {
                "item_no": c["item_no"],
                "description": c["description"],
                "unit": c["cost_unit"],
                "quantity": Decimal("1"),
                "unit_rate": None,
            }
            for c in costs.values()
        ]

    db.session.query(BoqItem).filter_by(workspace_id=workspace.id).delete()
    for row in boq_rows:
        item_no = row["item_no"]
        desc = row["description"]
        unit = row["unit"]
        qty = row["quantity"]
        prefilled = row.get("unit_rate")
        is_prov = row.get("is_provisional") or _is_provisional_row(item_no, desc, unit, prefilled)

        c = costs.get(item_no)
        if c:
            sup_cost = c["supplier_cost"]
            cur = c["currency"]
            c_unit = c["cost_unit"]
            divisor = c["boq_units_per_cost_unit"]
            markup = c["markup_pct"]
            note = c["notes"]
        else:
            sup_cost = row.get("existing_cost")
            cur = row.get("existing_currency", "USD")
            c_unit = row.get("existing_cost_unit", unit)
            divisor = row.get("existing_divisor", Decimal("1"))
            markup = row.get("existing_markup", Decimal("0"))
            note = "Provisional sum (fixed)" if is_prov else ("" if sup_cost is not None else "No matching cost_sheet row")

        unit_rate, amt, missing = calculate_line_usd(
            quantity=qty,
            supplier_cost=sup_cost,
            currency=cur,
            boq_units_per_cost_unit=divisor,
            markup_pct=markup,
            zig_usd_rate=rate_dec,
            is_provisional=is_prov,
            prefilled_rate=prefilled,
        )

        db.session.add(BoqItem(
            workspace_id=workspace.id,
            item_no=item_no[:32],
            description=desc,
            unit=unit[:32],
            quantity=float(qty),
            supplier_cost=float(sup_cost) if sup_cost is not None else None,
            currency=cur[:12],
            cost_unit=c_unit[:64],
            boq_units_per_cost_unit=float(divisor),
            markup_pct=float(markup),
            unit_rate_usd=float(unit_rate) if unit_rate is not None else None,
            amount_usd=float(amt) if amt is not None else None,
            is_provisional=is_prov,
            is_missing_price=missing,
            source_note=note[:255],
        ))
    db.session.commit()
    return {"items": len(boq_rows), "skipped_expired": skipped}


def compute_boq_totals(workspace: BidWorkspace) -> dict:
    """Compute exact BOQ summary totals using Decimal."""
    items = workspace.boq_items or []
    sub_measured = Decimal("0.00")
    provisional = Decimal("0.00")
    unpriced = 0

    for it in items:
        if it.is_missing_price or it.amount_usd is None:
            unpriced += 1
            continue
        amt = Decimal(str(it.amount_usd)).quantize(CENT, rounding=ROUND_HALF_UP)
        if it.is_provisional:
            provisional += amt
        else:
            sub_measured += amt

    cont_pct = Decimal(str(workspace.contingency_pct if workspace.contingency_pct is not None else 10.0))
    vat_pct = Decimal(str(workspace.vat_pct if workspace.vat_pct is not None else 15.0))
    contingency = (sub_measured * cont_pct / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    total_excl_vat = (sub_measured + contingency + provisional).quantize(CENT, rounding=ROUND_HALF_UP)
    vat = (total_excl_vat * vat_pct / Decimal("100")).quantize(CENT, rounding=ROUND_HALF_UP)
    total_incl_vat = (total_excl_vat + vat).quantize(CENT, rounding=ROUND_HALF_UP)

    return {
        "subtotal_measured": float(sub_measured),
        "contingency_pct": float(cont_pct),
        "contingency": float(contingency),
        "provisional_sums": float(provisional),
        "total_excl_vat": float(total_excl_vat),
        "vat_pct": float(vat_pct),
        "vat": float(vat),
        "total_incl_vat": float(total_incl_vat),
        "unpriced_count": unpriced,
        "item_count": len(items),
    }
