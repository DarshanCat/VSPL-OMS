"""Sales order status report: what is still to be delivered, by delivery month, with value.

Read-only. Three sources, never counted twice:
  OAR       accepted orders (OARs) with pieces still to dispatch
  PO_LINE   PO lines whose quantity is not yet covered by an OAR
  SCHEDULE  customer schedules with no OAR and no PO yet
Value = pending pieces x unit price. The price comes from the OAR's PO line, else the PO line with the
same PO number, customer and part, else the schedule. With no price found the order is counted but valued 0
and reported as "no price".
"""
import io
from collections import defaultdict
from datetime import date, datetime
from typing import Dict, List, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.dispatch import Dispatch
from app.models.master_data import POLine, POMaster, POStatus, ScheduleMaster, ScheduleStatus
from app.models.order import Order, OrderStatus
from app.models.work_order import WorkOrder, WorkOrderOARAllocation

SOURCES = ("OAR", "PO_LINE", "SCHEDULE")
TILE_COLOURS = ["C00000", "E36C09", "BF9000", "2E7D32", "1F4E78", "595959"]


def _month_label(d: date) -> str:
    return d.strftime("%b-%Y")


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def buckets_for(today: date) -> List[Dict]:
    """Due up to this month (overdue included), the next three months, then beyond; plus orders without a date."""
    m0 = date(today.year, today.month, 1)
    names = [m0] + [_add_months(m0, i) for i in (1, 2, 3)]
    return [
        {"key": "DUE", "label": f"Due up to {_month_label(m0)}", "end": _add_months(m0, 1)},
        {"key": "M1", "label": f"{_month_label(names[1])} Delivery", "end": _add_months(m0, 2)},
        {"key": "M2", "label": f"{_month_label(names[2])} Delivery", "end": _add_months(m0, 3)},
        {"key": "M3", "label": f"{_month_label(names[3])} Delivery", "end": _add_months(m0, 4)},
        {"key": "BEYOND", "label": f"Beyond {_month_label(names[3])}", "end": None},
    ]


def _bucket_key(d: Optional[date], buckets: List[Dict]) -> str:
    if d is None:
        return "NODATE"
    for b in buckets:
        if b["end"] is None or d < b["end"]:
            return b["key"]
    return "BEYOND"


def _price_target(line, schedule, order=None):
    """What a price edit on a dashboard row changes: the PO line when there is one, else the schedule, else (for an
    order with neither) the order itself, which gets its PO line recorded. Read only: the dashboards use it to show
    an Edit price action; the edit itself goes through the masters API."""
    if line is not None:
        return {"type": "PO_LINE", "po_id": str(line.po_id), "line_id": str(line.id)}
    if schedule is not None:
        return {"type": "SCHEDULE", "id": str(schedule.id)}
    if order is not None:
        return {"type": "ORDER", "order_id": str(order.id)}
    return None


def collect_items(db: Session, include: Optional[List[str]] = None, flow: Optional[List[Dict]] = None) -> List[Dict]:
    """`flow`, when given, also receives one row per accepted OAR (open or fully delivered) for the OAR generated / delivered totals."""
    include = [s.upper() for s in (include or SOURCES)]
    items: List[Dict] = []

    # prices and PO-line coverage
    pos = {str(p.id): p for p in db.query(POMaster).all() if p.status not in (POStatus.CANCELLED, POStatus.CLOSED)}
    lines_by_key: Dict[tuple, POLine] = {}
    lines = [l for l in db.query(POLine).all() if str(l.po_id) in pos]
    for l in lines:
        p = pos[str(l.po_id)]
        lines_by_key[((p.po_number or "").strip().upper(), str(p.customer_id), str(l.part_id))] = l
    all_lines = {str(l.id): l for l in db.query(POLine).all()}
    schedules = {str(s.id): s for s in db.query(ScheduleMaster).all()}
    # "line 1, 2, 3..." of each PO, in the order the lines were entered (PO lines carry no number of their own)
    line_no: Dict[str, int] = {}
    _by_po: Dict[str, list] = defaultdict(list)
    for l in all_lines.values():
        _by_po[str(l.po_id)].append(l)
    for ls in _by_po.values():
        ls.sort(key=lambda x: (x.created_at.replace(tzinfo=None) if x.created_at else datetime.min, str(x.id)))
        for n, l in enumerate(ls, start=1):
            line_no[str(l.id)] = n

    # dispatched per order
    disp: Dict[str, int] = defaultdict(int)
    wo_order = {str(w.id): str(w.order_id) for w in db.query(WorkOrder.id, WorkOrder.order_id).all()}
    wo_dispatched: Dict[str, int] = defaultdict(int)
    for d in db.query(Dispatch.work_order_id, Dispatch.dispatched_qty).all():
        wo_dispatched[str(d[0])] += d[1] or 0

    # A merged work order covers several OARs: split its dispatches across them oldest-due first (same rule as
    # work_order_service.get_wo_qty_share_for_order), instead of crediting all of it to the primary OAR.
    all_orders = {str(x.id): x for x in db.query(Order).all()}
    allocs_by_wo: Dict[str, list] = defaultdict(list)
    for a in db.query(WorkOrderOARAllocation).all():
        allocs_by_wo[str(a.work_order_id)].append(a)
    for wid, qty in wo_dispatched.items():
        allocs = allocs_by_wo.get(wid)
        if not allocs:
            disp[wo_order.get(wid, "")] += qty
            continue

        def _fifo(a):
            od = all_orders.get(str(a.order_id))
            return (
                od.delivery_date if (od and od.delivery_date) else date.max,
                od.created_at.replace(tzinfo=None) if (od and od.created_at) else datetime.min,
                str(a.order_id),
            )

        allocs.sort(key=_fifo)
        remaining = qty
        for idx, a in enumerate(allocs):
            take = remaining if idx == len(allocs) - 1 else min(remaining, max(a.allocated_qty or 0, 0))
            remaining -= take
            disp[str(a.order_id)] += take

    covered: Dict[str, int] = defaultdict(int)        # po_line id -> pieces already in OARs
    sched_has_oar = set()
    for o in db.query(Order).all():
        key = ((o.customer_po or "").strip().upper(), str(o.customer_id), str(o.part_id))
        line = all_lines.get(str(o.po_line_id)) if o.po_line_id else lines_by_key.get(key)
        if line is not None:
            covered[str(line.id)] += o.po_qty or 0
        if o.schedule_id:
            sched_has_oar.add(str(o.schedule_id))
        if "OAR" not in include or o.status == OrderStatus.REJECT:
            continue
        pending = max((o.po_qty or 0) - disp.get(str(o.id), 0) - (o.fulfilled_from_stock_qty or 0), 0)
        price = line.unit_price if line is not None and line.unit_price else None
        if price is None and o.schedule_id and schedules.get(str(o.schedule_id)) and schedules[str(o.schedule_id)].unit_price:
            price = schedules[str(o.schedule_id)].unit_price
        if flow is not None:
            qty = o.po_qty or 0
            flow.append({"customer": o.customer.name if o.customer else "", "qty": qty, "pending": min(pending, qty),
                         "delivered": max(qty - pending, 0), "price": price or 0.0,
                         "created": o.created_at.date() if o.created_at else None})
        if pending <= 0:
            continue
        items.append({
            "source": "OAR", "ref": o.oar_number or "", "customer": o.customer.name if o.customer else "",
            "po": o.customer_po, "part": o.part.part_number if o.part else "", "description": (o.part.description if o.part else "") or "", "pending_qty": pending,
            "unit_price": price, "value": round(pending * price, 2) if price else 0.0, "has_price": bool(price),
            "date": o.delivery_date or o.commitment_date,
            "line_no": line_no.get(str(line.id)) if line is not None else None,
            "commitment_date": o.commitment_date, "revised_commitment_date": o.revised_commitment_date,
            "total_qty": o.po_qty or 0, "oar_done_qty": o.po_qty or 0,          # an accepted order is an OAR that is done
            "price_target": _price_target(line, schedules.get(str(o.schedule_id)) if o.schedule_id else None, o),
        })

    if "PO_LINE" in include:
        for l in lines:
            p = pos[str(l.po_id)]
            remaining = max((l.po_qty or 0) - covered.get(str(l.id), 0), 0)
            if remaining <= 0:
                continue
            price = l.unit_price or None
            items.append({
                "source": "PO_LINE", "ref": p.po_number, "customer": p.customer.name if p.customer else "",
                "po": p.po_number, "part": l.part.part_number if l.part else "", "description": (l.part.description if l.part else "") or "", "pending_qty": remaining,
                "unit_price": price, "value": round(remaining * price, 2) if price else 0.0, "has_price": bool(price),
                "date": l.required_date,
                "line_no": line_no.get(str(l.id)),
                "total_qty": l.po_qty or 0, "oar_done_qty": covered.get(str(l.id), 0),   # pieces of the line already in OARs
                "price_target": _price_target(l, None),
            })

    if "SCHEDULE" in include:
        for s in schedules.values():
            if str(s.id) in sched_has_oar or s.po_status not in (ScheduleStatus.SCHEDULED, ScheduleStatus.AWAITING_PO):
                continue
            price = s.unit_price or None
            value = s.total_value if s.total_value else (round((s.scheduled_qty or 0) * price, 2) if price else 0.0)
            items.append({
                "source": "SCHEDULE", "ref": s.schedule_number, "customer": s.customer.name if s.customer else "",
                "po": s.customer_schedule_ref or "", "part": s.part.part_number if s.part else "",
                "description": (s.part.description if s.part else "") or "",
                "pending_qty": s.scheduled_qty or 0, "unit_price": price, "value": float(value or 0),
                "has_price": bool(value), "date": s.required_date,
                "line_no": None, "total_qty": s.scheduled_qty or 0, "oar_done_qty": 0,
                "price_target": _price_target(None, s),
            })
    return items


def _oar_summary(by_source: Dict) -> Dict:
    """Pending pieces split by whether an OAR has been generated for them.
    done      accepted orders (OARs) still to dispatch
    not_done  pieces with no OAR yet: PO lines not covered by an OAR, plus schedules with no OAR and no PO"""
    def pack(*srcs):
        return {"count": sum(by_source[x]["count"] for x in srcs), "qty": sum(by_source[x]["qty"] for x in srcs),
                "value": round(sum(by_source[x]["value"] for x in srcs), 2)}
    return {"done": pack("OAR"), "not_done": pack("PO_LINE", "SCHEDULE"),
            "not_done_split": {"PO_LINE": pack("PO_LINE"), "SCHEDULE": pack("SCHEDULE")}}


def _oar_flow(flow: List[Dict], today: date) -> Dict:
    """Every accepted OAR: how many pieces / how much value was generated, how much has gone out, how much is still to go.
    generated = delivered + to_deliver, so a dispatch moves pieces and value from the second to the first."""
    def tot(rows, key):
        return {"count": len(rows), "qty": sum(r["qty"] if key == "generated" else r[key] for r in rows),
                "value": round(sum((r["qty"] if key == "generated" else r[key]) * r["price"] for r in rows), 2)}
    month = [r for r in flow if r["created"] and (r["created"].year, r["created"].month) == (today.year, today.month)]
    return {"generated": tot(flow, "generated"), "delivered": tot([r for r in flow if r["delivered"] > 0], "delivered"),
            "to_deliver": tot([r for r in flow if r["pending"] > 0], "pending"), "generated_this_month": tot(month, "generated")}


def _pct(part: float, whole: float) -> float:
    return round(part * 100.0 / whole, 1) if whole else 0.0


def customer_oar_breakdown(items: List[Dict], as_of: date) -> Dict:
    """Per customer, the pending value split by OAR status. Uses exactly the meaning of the "OAR" column:
    Done      the row is an accepted order (OAR) with pieces still to dispatch (source OAR)
    Pending   the row is a PO line or schedule whose pieces have no OAR yet (the sheet's "Not done" / "Partly")
    Percentages are of that customer's pending value (of the pending pieces when nothing is priced)."""
    def blank():
        return {"count": 0, "qty": 0, "value": 0.0, "overdue_count": 0, "overdue_value": 0.0}
    rows: Dict[str, Dict] = {}
    total = {"all": blank(), "done": blank(), "not_done": blank()}
    for it in items:
        name = it["customer"] or "(no customer)"
        r = rows.setdefault(name, {"customer": name, "all": blank(), "done": blank(), "not_done": blank(), "oars": set()})
        kind = "done" if it["source"] == "OAR" else "not_done"
        late = bool(it["date"]) and it["date"] < as_of
        for tgt in (r["all"], r[kind], total["all"], total[kind]):
            tgt["count"] += 1
            tgt["qty"] += it["pending_qty"]
            tgt["value"] += it["value"]
            if late:
                tgt["overdue_count"] += 1
                tgt["overdue_value"] += it["value"]
        if kind == "done":
            r["oars"].add(it["ref"])

    def fin(b):
        out = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in b.items()}
        return out

    def finish(row_all, row_done, row_nd):
        for b in (row_done, row_nd):
            b["pct_value"] = _pct(b["value"], row_all["value"]) if row_all["value"] else _pct(b["qty"], row_all["qty"])
        return fin(row_all), fin(row_done), fin(row_nd)

    out_rows = []
    for name in sorted(rows, key=str.lower):
        r = rows[name]
        a, d, n = finish(r["all"], r["done"], r["not_done"])
        out_rows.append({"customer": name, "total": a, "done": d, "not_done": n, "oar_count": len(r["oars"])})
    a, d, n = finish(total["all"], total["done"], total["not_done"])
    return {"rows": out_rows, "total": {"customer": "All customers", "total": a, "done": d, "not_done": n,
                                        "oar_count": sum(len(r["oars"]) for r in rows.values())}}


def _plan_date(it: Dict) -> Optional[date]:
    """The date a line is planned for: the OAR's revised commitment date, else the commitment date the team assigned
    when the OAR was made, else the line's delivery / required date (PO lines and schedules have no commitment date)."""
    return it.get("revised_commitment_date") or it.get("commitment_date") or it["date"]


def month_breakdown(items: List[Dict], as_of: date) -> List[Dict]:
    """One row per customer and plan month (plus an all-customers row per month): how many OARs are done and how many
    lines are pending, with pieces and value. Months run oldest first; lines with no date are last."""
    def blank():
        return {"count": 0, "qty": 0, "value": 0.0}
    cells: Dict[tuple, Dict] = {}
    for it in items:
        d = _plan_date(it)
        mk = d.strftime("%Y-%m") if d else "NODATE"
        for cust in (it["customer"] or "(no customer)", None):
            c = cells.setdefault((cust, mk), {"customer": cust, "month": mk, "label": _month_label(d) if d else "No date",
                                              "total": blank(), "done": blank(), "not_done": blank(), "overdue_count": 0})
            for b in (c["total"], c["done" if it["source"] == "OAR" else "not_done"]):
                b["count"] += 1
                b["qty"] += it["pending_qty"]
                b["value"] += it["value"]
            if it["date"] and it["date"] < as_of:
                c["overdue_count"] += 1
    out = []
    for (cust, mk), c in cells.items():
        for k in ("total", "done", "not_done"):
            c[k]["value"] = round(c[k]["value"], 2)
        c["done"]["pct_value"] = _pct(c["done"]["value"], c["total"]["value"]) if c["total"]["value"] else _pct(c["done"]["qty"], c["total"]["qty"])
        c["not_done"]["pct_value"] = _pct(c["not_done"]["value"], c["total"]["value"]) if c["total"]["value"] else _pct(c["not_done"]["qty"], c["total"]["qty"])
        out.append(c)
    out.sort(key=lambda c: ((c["customer"] is None), (c["customer"] or "").lower(), c["month"] == "NODATE", c["month"]))
    return out


def build_report(db: Session, include: Optional[List[str]] = None, today: Optional[date] = None, customer: Optional[str] = None) -> Dict:
    today = today or date.today()
    bks = buckets_for(today)
    flow: List[Dict] = []
    items = collect_items(db, include, flow)
    # every customer with open orders (for the picker), before the one-customer filter
    cust_totals: Dict[str, Dict] = {}
    for it in items:
        c = cust_totals.setdefault(it["customer"], {"customer": it["customer"], "count": 0, "value": 0.0, "qty": 0,
                                                    "allocated_qty": 0, "unallocated_qty": 0})
        c["count"] += 1
        c["value"] += it["value"]
        c["qty"] += it["pending_qty"]
        # allocated = pieces already in an accepted order (OAR); the rest still has no OAR
        c["allocated_qty" if it["source"] == "OAR" else "unallocated_qty"] += it["pending_qty"]
    if customer:
        want = customer.strip().lower()
        items = [it for it in items if (it["customer"] or "").strip().lower() == want]
        flow = [f for f in flow if (f["customer"] or "").strip().lower() == want]
    def _new(key, label):
        return {"key": key, "label": label, "count": 0, "value": 0.0, "qty": 0,
                "by_source": {src: {"count": 0, "value": 0.0} for src in SOURCES}}
    agg: Dict[str, Dict] = {b["key"]: _new(b["key"], b["label"]) for b in bks}
    agg["NODATE"] = _new("NODATE", "No delivery date")
    for it in items:
        k = _bucket_key(it["date"], bks)
        it["bucket"] = k
        a = agg[k]
        a["count"] += 1
        a["value"] += it["value"]
        a["qty"] += it["pending_qty"]
        a["by_source"][it["source"]]["count"] += 1
        a["by_source"][it["source"]]["value"] += it["value"]
    rows = [agg[b["key"]] for b in bks] + ([agg["NODATE"]] if agg["NODATE"]["count"] else [])
    for r in rows:
        r["value"] = round(r["value"], 2)
        for v in r["by_source"].values():
            v["value"] = round(v["value"], 2)
    by_source = {s: {"count": 0, "value": 0.0, "qty": 0} for s in SOURCES}
    by_customer: Dict[str, Dict] = {}
    for it in items:
        by_source[it["source"]]["count"] += 1
        by_source[it["source"]]["value"] += it["value"]
        by_source[it["source"]]["qty"] += it["pending_qty"]
        c = by_customer.setdefault(it["customer"], {"customer": it["customer"], "count": 0, "value": 0.0})
        c["count"] += 1
        c["value"] += it["value"]
    top = sorted(by_customer.values(), key=lambda c: -c["value"])[:5]
    overdue = [it for it in items if it["date"] and it["date"] < today]
    return {
        "as_of": today.isoformat(),
        "buckets": rows,
        "total": {"count": len(items), "value": round(sum(r["value"] for r in rows), 2), "qty": sum(r["qty"] for r in rows)},
        "by_source": {k: {"count": v["count"], "value": round(v["value"], 2), "qty": v["qty"]} for k, v in by_source.items()},
        "oar": _oar_summary(by_source),
        "oar_flow": _oar_flow(flow, today),
        "top_customers": [{**c, "value": round(c["value"], 2)} for c in top],
        "overdue": {"count": len(overdue), "value": round(sum(i["value"] for i in overdue), 2)},
        "no_price_count": sum(1 for i in items if not i["has_price"]),
        "customer": customer or None,
        "customers": [{**c, "value": round(c["value"], 2)} for c in sorted(cust_totals.values(), key=lambda c: (c["customer"] or "").lower())],
        "oar_by_customer": customer_oar_breakdown(items, today),
        "oar_by_month": month_breakdown(items, today),
        "items": [{**i, "date": i["date"].isoformat() if i["date"] else None, "oar_status": _oar_label(i),
                   "oar_number": i["ref"] if i["source"] == "OAR" else "", "oar_done": i["source"] == "OAR",
                   "overdue": bool(i["date"]) and i["date"] < today,
                   "commitment_date": i["commitment_date"].isoformat() if i.get("commitment_date") else None,
                   "revised_commitment_date": i["revised_commitment_date"].isoformat() if i.get("revised_commitment_date") else None,
                   "plan_month": (_plan_date(i).strftime("%Y-%m") if _plan_date(i) else "NODATE"),
                   "plan_month_label": (_month_label(_plan_date(i)) if _plan_date(i) else "No date")}
                  for i in sorted(items, key=lambda x: (x["date"] or date.max, x["ref"]))],
    }


def _inr(n: float) -> str:
    """Indian digit grouping, e.g. 10,35,09,629."""
    s = f"{int(round(n)):d}"
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


INR_FORMAT = '[>=10000000]"₹"##\\,##\\,##\\,##0;[>=100000]"₹"##\\,##\\,##0;"₹"##,##0'
NAVY, SLATE, LIGHT, ZEBRA = "1F3A5F", "475569", "F1F5F9", "F8FAFC"


def _style_header(ws, row: int, cols: int, fill: str = NAVY):
    for c in range(1, cols + 1):
        cell = ws.cell(row, c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=fill)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 24


def _kpi(ws, row: int, col: int, title: str, value, fmt: Optional[str] = None, span: int = 2):
    from openpyxl.styles import Border, Side
    ws.merge_cells(start_row=row, start_column=col, end_row=row, end_column=col + span - 1)
    ws.merge_cells(start_row=row + 1, start_column=col, end_row=row + 1, end_column=col + span - 1)
    t, v = ws.cell(row, col, title), ws.cell(row + 1, col, value)
    t.font, v.font = Font(size=9, color=SLATE, bold=True), Font(size=16, bold=True, color=NAVY)
    t.alignment = v.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    if fmt:
        v.number_format = fmt
    for r in (row, row + 1):
        for c in range(col, col + span):
            ws.cell(r, c).fill = PatternFill("solid", fgColor=LIGHT)
            ws.cell(r, c).border = Border(left=Side(style="thick", color=NAVY) if c == col else None)
    ws.row_dimensions[row + 1].height = 28


def _build_workbook(title: str, subtitle: str, kpis: List[tuple], period_rows: List[Dict], period_head: List[str],
                    detail_heads: List[str], detail_rows: List[List], detail_widths: List[int], detail_formats: Dict[int, str],
                    chart_title: str) -> bytes:
    from openpyxl.chart import BarChart, Reference
    wb = Workbook()
    ws = wb.active
    ws.title = "Dashboard"
    ws.sheet_view.showGridLines = False
    ws.merge_cells("A1:H1")
    ws["A1"] = title
    ws["A1"].font = Font(size=18, bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor=NAVY)
    ws["A1"].alignment = Alignment(vertical="center", indent=1)
    ws.row_dimensions[1].height = 34
    ws.merge_cells("A2:H2")
    ws["A2"] = subtitle
    ws["A2"].font = Font(italic=True, color=SLATE)
    ws["A2"].alignment = Alignment(indent=1)
    for i, (t, v, f) in enumerate(kpis):
        _kpi(ws, 4, 1 + (i % 4) * 2, t, v, f)
        if i == 3 and len(kpis) > 4:
            pass
    row = 7 if len(kpis) <= 4 else 7
    r0 = row + 1
    for j, h in enumerate(period_head, start=1):
        ws.cell(r0, j, h)
    _style_header(ws, r0, len(period_head))
    for k, pr in enumerate(period_rows, start=1):
        for j, v in enumerate(pr["cells"], start=1):
            c = ws.cell(r0 + k, j, v)
            if k % 2 == 0:
                c.fill = PatternFill("solid", fgColor=ZEBRA)
            if j in pr.get("money", ()):
                c.number_format = INR_FORMAT
    tr = r0 + len(period_rows) + 1
    ws.cell(tr, 1, "TOTAL").font = Font(bold=True)
    for j in range(2, len(period_head) + 1):
        col = get_column_letter(j)
        c = ws.cell(tr, j, f"=SUM({col}{r0 + 1}:{col}{tr - 1})")
        c.font = Font(bold=True)
        if (j in period_rows[0].get("money", ())) if period_rows else False:
            c.number_format = INR_FORMAT
    for c in range(1, len(period_head) + 1):
        ws.cell(tr, c).fill = PatternFill("solid", fgColor=LIGHT)
    for i, w in enumerate([28, 18, 22, 18, 18, 18, 18, 18], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    if period_rows:
        ch = BarChart()
        ch.type = "col"
        ch.title = chart_title
        ch.style = 10
        vcol = next(iter(period_rows[0].get("money", (3,))))
        ch.add_data(Reference(ws, min_col=vcol, min_row=r0, max_row=r0 + len(period_rows)), titles_from_data=True)
        ch.set_categories(Reference(ws, min_col=1, min_row=r0 + 1, max_row=r0 + len(period_rows)))
        ch.legend = None
        ch.height, ch.width = 7.5, 17
        ws.add_chart(ch, f"A{tr + 3}")
    dt = wb.create_sheet("Details")
    dt.append(detail_heads)
    _style_header(dt, 1, len(detail_heads))
    for r in detail_rows:
        dt.append(r)
    for i, w in enumerate(detail_widths, start=1):
        dt.column_dimensions[get_column_letter(i)].width = w
    for col, fmt in detail_formats.items():
        for r in range(2, len(detail_rows) + 2):
            dt.cell(r, col).number_format = fmt
    dt.freeze_panes = "A2"
    dt.auto_filter.ref = f"A1:{get_column_letter(len(detail_heads))}{max(len(detail_rows) + 1, 2)}"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _oar_label(it: Dict) -> str:
    """Whether an OAR has been generated for a pending row: Done / Not done / Partly (x of y pcs)."""
    if it["source"] == "OAR":
        return "Done"
    done, total = it.get("oar_done_qty") or 0, it.get("total_qty") or 0
    return f"Partly ({done:,} of {total:,} pcs)" if done > 0 else "Not done"


def export_report(db: Session, include: Optional[List[str]] = None, today: Optional[date] = None, customer: Optional[str] = None) -> bytes:
    rep = build_report(db, include, today, customer)
    d = date.fromisoformat(rep["as_of"])
    label = {b["key"]: b["label"] for b in rep["buckets"]}
    label["NODATE"] = "No delivery date"
    src_name = {"OAR": "Accepted order", "PO_LINE": "PO line (no OAR)", "SCHEDULE": "Schedule (no OAR/PO)"}
    kpis = [("OPEN ORDERS", rep["total"]["count"], None), ("PENDING VALUE", rep["total"]["value"], INR_FORMAT),
            ("OVERDUE ORDERS", rep["overdue"]["count"], None), ("OVERDUE VALUE", rep["overdue"]["value"], INR_FORMAT)]
    periods = [{"cells": [b["label"], b["count"], b["value"], b["qty"]], "money": (3,)} for b in rep["buckets"]]
    heads = ["Period", "Source", "Reference", "Customer", "PO / Schedule ref", "PO line", "Part", "Part Description", "Pending Qty", "Unit Price",
             "Pending Value", "Delivery Date", "Commitment Date", "Revised Commitment", "Plan Month", "Overdue", "OAR"]

    def _iso(v):
        return date.fromisoformat(v) if v else None
    rows = [[label.get(it["bucket"], ""), src_name[it["source"]], it["ref"], it["customer"], it["po"], it["line_no"], it["part"], it.get("description", ""),
             it["pending_qty"], it["unit_price"], it["value"], _iso(it["date"]), _iso(it["commitment_date"]), _iso(it["revised_commitment_date"]),
             it["plan_month_label"], "Overdue" if it["overdue"] else "", _oar_label(it)] for it in rep["items"]]
    who = f" - {customer}" if customer else ""
    return _build_workbook("Sales Order Status" + who, f"As of {d.strftime('%d %b %Y')}  |  open pending orders by delivery month" + (f"  |  customer: {customer}" if customer else ""),
                           kpis, periods, ["Period", "Open Orders", "Pending Value", "Pending Qty"], heads, rows,
                           [22, 20, 16, 30, 20, 8, 18, 34, 12, 14, 16, 14, 16, 16, 12, 10, 22],
                           {10: INR_FORMAT, 11: INR_FORMAT, 12: "DD-MMM-YYYY", 13: "DD-MMM-YYYY", 14: "DD-MMM-YYYY"},
                           "Pending value by delivery month")


def export_by_customer(db: Session, include: Optional[List[str]] = None, today: Optional[date] = None) -> bytes:
    """One workbook for Sales, the same numbers as the PO Master "BDA open orders" screen:
    Summary          every customer: pending value split into OAR done / OAR pending (orders, pieces, value, %)
    All open lines   one row per open line of every customer (filterable), with OAR number, status and overdue flag
    By month         every customer by plan month: OARs done / pending with pieces and value
    <customer>       the open lines of that customer"""
    rep = build_report(db, include, today)
    d = date.fromisoformat(rep["as_of"])
    src_name = {"OAR": "Accepted order", "PO_LINE": "PO line (no OAR)", "SCHEDULE": "Schedule (no OAR/PO)"}
    wb = Workbook()
    sm = wb.active
    sm.title = "Summary"
    sm["A1"] = "Open orders by customer: OAR done vs pending"
    sm["A1"].font = Font(size=16, bold=True)
    sm["A2"] = (f"As of {d.strftime('%d %b %Y')}  |  OAR done = accepted order still to dispatch;  "
                "OAR pending = PO line / schedule pieces with no OAR yet")
    sm["A2"].font = Font(italic=True, color=SLATE)
    heads = ["Customer", "Open lines", "Pending qty", "Pending value",
             "OARs done (orders)", "OAR done value", "OAR done %",
             "OAR pending (lines)", "OAR pending value", "OAR pending %",
             "Overdue lines", "Overdue value"]
    sm.append([])
    sm.append(heads)
    _style_header(sm, 4, len(heads))
    sm.row_dimensions[4].height = 34
    by_c: Dict[str, List[Dict]] = defaultdict(list)
    for it in rep["items"]:
        by_c[it["customer"] or "(no customer)"].append(it)
    ob = rep["oar_by_customer"]

    def line(r):
        return [r["customer"], r["total"]["count"], r["total"]["qty"], r["total"]["value"],
                r["done"]["count"], r["done"]["value"], r["done"]["pct_value"] / 100.0,
                r["not_done"]["count"], r["not_done"]["value"], r["not_done"]["pct_value"] / 100.0,
                r["total"]["overdue_count"], r["total"]["overdue_value"]]
    for r in ob["rows"]:
        sm.append(line(r))
    sm.append(line(ob["total"]))
    last = sm.max_row
    for c in range(1, len(heads) + 1):
        sm.cell(last, c).font = Font(bold=True)
        sm.cell(last, c).fill = PatternFill("solid", fgColor=LIGHT)
    for r in range(5, last + 1):
        for col in (4, 6, 9, 12):
            sm.cell(r, col).number_format = INR_FORMAT
        for col in (7, 10):
            sm.cell(r, col).number_format = "0.0%"
    for i, w in enumerate([36, 11, 12, 18, 14, 18, 11, 14, 18, 12, 11, 18], start=1):
        sm.column_dimensions[get_column_letter(i)].width = w
    sm.freeze_panes = "B5"

    dh = ["Customer", "PO", "PO line", "Part", "Part Description", "Pending Qty", "Unit Price", "Pending Value",
          "Delivery Date", "Commitment Date", "Revised Commitment", "Plan Month", "OAR No.", "OAR", "Overdue", "Source"]
    widths_all = [34, 18, 8, 18, 36, 12, 14, 16, 14, 16, 16, 12, 18, 22, 10, 20]

    def _d(iso):
        return date.fromisoformat(iso) if iso else None

    def detail_row(it, with_customer=True):
        row = [it["customer"], it["po"], it["line_no"], it["part"], it.get("description", ""), it["pending_qty"], it["unit_price"],
               it["value"], _d(it["date"]), _d(it["commitment_date"]), _d(it["revised_commitment_date"]), it["plan_month_label"],
               it["oar_number"] or "", _oar_label(it), "Overdue" if it["overdue"] else "", src_name[it["source"]]]
        return row if with_customer else row[1:]

    def fill_detail(ws, rows, with_customer=True):
        heads_ = dh if with_customer else dh[1:]
        ws.append(heads_)
        _style_header(ws, 1, len(heads_))
        for it in rows:
            ws.append(detail_row(it, with_customer))
        fmt = {"Unit Price": INR_FORMAT, "Pending Value": INR_FORMAT, "Delivery Date": "DD-MMM-YYYY",
               "Commitment Date": "DD-MMM-YYYY", "Revised Commitment": "DD-MMM-YYYY"}
        for ci, h in enumerate(heads_, start=1):
            if h in fmt:
                for r in range(2, ws.max_row + 1):
                    ws.cell(r, ci).number_format = fmt[h]
        for i, w in enumerate(widths_all[0 if with_customer else 1:], start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(heads_))}{max(ws.max_row, 2)}"

    # month-wise: for every customer, how many OARs are done / pending in each plan month
    mh = ["Customer", "Plan Month", "Open lines", "Pending qty", "Pending value",
          "OARs done", "OAR done qty", "OAR done value", "OAR done %",
          "OAR pending (lines)", "OAR pending qty", "OAR pending value", "OAR pending %", "Overdue lines"]
    mw = wb.create_sheet("By month")
    mw["A1"] = "OARs by plan month (revised commitment date, else commitment date; PO lines / schedules use their required date)"
    mw["A1"].font = Font(bold=True, color=SLATE)
    mw.append(mh)
    _style_header(mw, 2, len(mh))
    mw.row_dimensions[2].height = 34
    for c in rep["oar_by_month"]:
        mw.append([c["customer"] or "All customers", c["label"], c["total"]["count"], c["total"]["qty"], c["total"]["value"],
                   c["done"]["count"], c["done"]["qty"], c["done"]["value"], c["done"]["pct_value"] / 100.0,
                   c["not_done"]["count"], c["not_done"]["qty"], c["not_done"]["value"], c["not_done"]["pct_value"] / 100.0,
                   c["overdue_count"]])
        if c["customer"] is None:
            for col in range(1, len(mh) + 1):
                mw.cell(mw.max_row, col).font = Font(bold=True)
                mw.cell(mw.max_row, col).fill = PatternFill("solid", fgColor=LIGHT)
    for r in range(3, mw.max_row + 1):
        for col in (5, 8, 12):
            mw.cell(r, col).number_format = INR_FORMAT
        for col in (9, 13):
            mw.cell(r, col).number_format = "0.0%"
    for i, w in enumerate([36, 12, 11, 12, 16, 11, 12, 16, 10, 13, 13, 16, 11, 11], start=1):
        mw.column_dimensions[get_column_letter(i)].width = w
    mw.freeze_panes = "C3"
    mw.auto_filter.ref = f"A2:{get_column_letter(len(mh))}{max(mw.max_row, 3)}"

    used = {"Summary", "All open lines", "By month"}
    fill_detail(wb.create_sheet("All open lines"), sorted(rep["items"], key=lambda x: ((x["customer"] or "").lower(), x["date"] or "9999", x["ref"])))
    for name in sorted(by_c, key=str.lower):
        title = "".join(ch for ch in name if ch not in "[]:*?/\\")[:31] or "Customer"
        base, n = title, 2
        while title in used:
            title = f"{base[:28]}_{n}"
            n += 1
        used.add(title)
        fill_detail(wb.create_sheet(title), by_c[name], with_customer=False)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------------------ schedule master
SCHEDULE_OPEN = (ScheduleStatus.SCHEDULED, ScheduleStatus.AWAITING_PO, ScheduleStatus.PO_RECEIVED)
SCHEDULE_NAMES = {"scheduled": "Scheduled", "awaiting_po": "Awaiting PO", "po_received": "PO received",
                  "matched": "Matched to an order", "cancelled": "Cancelled"}


def build_schedule_report(db: Session, today: Optional[date] = None) -> Dict:
    """Customer schedules not yet turned into an order (scheduled, awaiting PO, PO received), by required month."""
    today = today or date.today()
    bks = buckets_for(today)
    all_s = db.query(ScheduleMaster).all()
    oar_by = {str(r[0]): int(r[1] or 0) for r in db.query(Order.schedule_id, func.sum(Order.po_qty)).filter(
        Order.schedule_id.isnot(None), Order.status != OrderStatus.REJECT).group_by(Order.schedule_id).all()}
    status_split = {k: {"label": v, "count": 0, "value": 0.0} for k, v in SCHEDULE_NAMES.items()}
    items = []
    for s in all_s:
        value = float(s.total_value or ((s.scheduled_qty or 0) * (s.unit_price or 0)) or 0)
        st = status_split[s.po_status.value]
        st["count"] += 1
        st["value"] += value
        if s.po_status not in SCHEDULE_OPEN:
            continue
        qty = s.scheduled_qty or 0
        oar_qty = min(oar_by.get(str(s.id), 0), qty)
        items.append({"schedule": s.schedule_number, "customer": s.customer.name if s.customer else "",
                      "customer_ref": s.customer_schedule_ref or "", "part": s.part.part_number if s.part else "",
                      "qty": qty, "oar_qty": oar_qty, "not_oar_qty": qty - oar_qty,
                      "unit_price": s.unit_price or None, "value": round(value, 2),
                      "has_price": bool(value), "status": s.po_status.value, "date": s.required_date,
                      "bucket": _bucket_key(s.required_date, bks), "price_target": _price_target(None, s)})
    def _new(key, label):
        return {"key": key, "label": label, "count": 0, "value": 0.0, "qty": 0}
    agg = {b["key"]: _new(b["key"], b["label"]) for b in bks}
    agg["NODATE"] = _new("NODATE", "No required date")
    by_customer: Dict[str, Dict] = {}
    for it in items:
        a = agg[it["bucket"]]
        a["count"] += 1
        a["value"] += it["value"]
        a["qty"] += it["qty"]
        c = by_customer.setdefault(it["customer"], {"customer": it["customer"], "count": 0, "value": 0.0, "qty": 0,
                                                    "allocated_qty": 0, "unallocated_qty": 0})
        c["count"] += 1
        c["value"] += it["value"]
        c["qty"] += it["qty"]
        c["allocated_qty"] += it["oar_qty"]
        c["unallocated_qty"] += it["not_oar_qty"]
    rows = [agg[b["key"]] for b in bks] + ([agg["NODATE"]] if agg["NODATE"]["count"] else [])
    for r in rows:
        r["value"] = round(r["value"], 2)
    overdue = [i for i in items if i["date"] and i["date"] < today]
    awaiting = [i for i in items if i["status"] == "awaiting_po"]
    return {
        "as_of": today.isoformat(),
        "buckets": rows,
        "total": {"count": len(items), "value": round(sum(i["value"] for i in items), 2), "qty": sum(i["qty"] for i in items)},
        "oar": {
            "done": {"count": sum(1 for i in items if i["oar_qty"] > 0), "qty": sum(i["oar_qty"] for i in items),
                     "value": round(sum(i["oar_qty"] * (i["unit_price"] or 0) for i in items), 2)},
            "not_done": {"count": sum(1 for i in items if i["not_oar_qty"] > 0), "qty": sum(i["not_oar_qty"] for i in items),
                         "value": round(sum(i["not_oar_qty"] * (i["unit_price"] or 0) for i in items), 2)},
        },
        "overdue": {"count": len(overdue), "value": round(sum(i["value"] for i in overdue), 2)},
        "awaiting_po": {"count": len(awaiting), "value": round(sum(i["value"] for i in awaiting), 2)},
        "status_split": [{"status": k, **{**v, "value": round(v["value"], 2)}} for k, v in status_split.items()],
        "top_customers": [{**c, "value": round(c["value"], 2)} for c in sorted(by_customer.values(), key=lambda c: -c["value"])[:5]],
        "no_price_count": sum(1 for i in items if not i["has_price"]),
        "customers": [{**c, "value": round(c["value"], 2)} for c in sorted(by_customer.values(), key=lambda c: (c["customer"] or "").lower())],
        "items": [{**i, "date": i["date"].isoformat() if i["date"] else None} for i in sorted(items, key=lambda x: (x["date"] or date.max, x["schedule"]))],
    }


def export_schedule_report(db: Session, today: Optional[date] = None) -> bytes:
    rep = build_schedule_report(db, today)
    d = date.fromisoformat(rep["as_of"])
    label = {b["key"]: b["label"] for b in rep["buckets"]}
    kpis = [("OPEN SCHEDULES", rep["total"]["count"], None), ("SCHEDULE VALUE", rep["total"]["value"], INR_FORMAT),
            ("AWAITING PO", rep["awaiting_po"]["count"], None), ("OVERDUE SCHEDULES", rep["overdue"]["count"], None)]
    periods = [{"cells": [b["label"], b["count"], b["value"], b["qty"]], "money": (3,)} for b in rep["buckets"]]
    heads = ["Period", "Schedule", "Customer", "Customer Ref", "Part", "Qty", "Unit Price", "Value", "Status", "Required Date", "OAR Done Qty", "Not OAR'd Qty"]
    rows = [[label.get(it["bucket"], "No required date"), it["schedule"], it["customer"], it["customer_ref"], it["part"], it["qty"],
             it["unit_price"], it["value"], SCHEDULE_NAMES.get(it["status"], it["status"]),
             date.fromisoformat(it["date"]) if it["date"] else None, it["oar_qty"], it["not_oar_qty"]] for it in rep["items"]]
    return _build_workbook("Customer Schedule Status", f"As of {d.strftime('%d %b %Y')}  |  schedules not yet converted to an order",
                           kpis, periods, ["Period", "Open Schedules", "Schedule Value", "Qty"], heads, rows,
                           [22, 18, 30, 18, 18, 10, 14, 16, 18, 14, 14, 14], {7: INR_FORMAT, 8: INR_FORMAT, 10: "DD-MMM-YYYY"},
                           "Schedule value by required month")
