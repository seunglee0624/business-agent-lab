"""구매 쪽 규칙: 재고 점검 → 구매 요청, 입고 반영, 지급 예정, 지급 실행.

여기는 모두 코드 규칙이다. 판단이 필요한 공급사 선정은 발주 에이전트가 맡는다.
"""
import calendar
import re
import sqlite3
import tomllib
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import tools

HERE = Path(__file__).resolve().parent


def load_settings():
    return tomllib.loads((HERE / "purchasing.toml").read_text(encoding="utf-8"))


def stock_status():
    """품목별 재고, 발주 잔량(열린 발주서에서 아직 입고되지 않은 수량), 열린 구매 요청 수량."""
    rows = tools._rows(
        """SELECT s.item_id, i.part_no, i.name, i.unit, s.on_hand, s.safety_stock, s.reorder_qty,
                  (SELECT COALESCE(SUM(MAX(pl.qty - (SELECT COALESCE(SUM(r.qty), 0) FROM receipts r WHERE r.po_line_id = pl.id), 0)), 0)
                     FROM po_lines pl JOIN purchase_orders po ON po.id = pl.po_id
                    WHERE pl.item_id = s.item_id AND po.status = 'open') AS on_order,
                  (SELECT COALESCE(SUM(pr.qty), 0) FROM purchase_requests pr
                    WHERE pr.item_id = s.item_id AND pr.status IN ('open', 'escalated')) AS requested
           FROM stock s JOIN items i ON i.id = s.item_id ORDER BY s.item_id"""
    )
    for row in rows:
        row["short"] = row["on_hand"] + row["on_order"] + row["requested"] < row["safety_stock"]
    return rows


def create_requests(today, settings):
    """재고 + 발주 잔량 + 이미 요청한 수량이 안전 재고보다 적은 품목마다 구매 요청을 만든다. 만든 요청 번호를 돌려준다."""
    need_by = (today + timedelta(days=settings["need_by_days"])).isoformat()
    made = []
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        for row in stock_status():
            if row["short"]:
                cursor = db.execute("INSERT INTO purchase_requests (item_id, qty, need_by) VALUES (?, ?, ?)",
                                    (row["item_id"], row["reorder_qty"], need_by))
                made.append(cursor.lastrowid)
    return made


def receive(po_line_id, received_date, qty):
    """입고를 기록하고 재고에 더한다. 재고를 관리하지 않는 품목이면 입고만 기록된다."""
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        db.execute("INSERT INTO receipts (po_line_id, received_date, qty) VALUES (?, ?, ?)", (po_line_id, received_date, qty))
        db.execute("UPDATE stock SET on_hand = on_hand + ? WHERE item_id = (SELECT item_id FROM po_lines WHERE id = ?)", (qty, po_line_id))


def register_invoice(po_id, invoice_no, invoice_date, lines):
    """공급사가 보낸 송장을 등록한다. lines는 [(po_line_id, 청구 수량, 청구 단가)]. 새 송장 번호를 돌려준다.

    내용이 발주서와 맞는지는 여기서 보지 않는다. 그것은 규칙과 조사 에이전트가 할 일이다.
    """
    date.fromisoformat(invoice_date)
    if not invoice_no.strip() or not lines:
        raise ValueError("송장 번호와 품목이 있어야 합니다")
    found = tools._rows("SELECT supplier_id FROM purchase_orders WHERE id = ?", po_id)
    if not found:
        raise ValueError(f"발주서 {po_id}가 없습니다")
    known = {row["id"] for row in tools._rows("SELECT id FROM po_lines WHERE po_id = ?", po_id)}
    if any(line not in known for line, _, _ in lines):
        raise ValueError(f"발주서 {po_id}에 없는 품목이 있습니다")
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        invoice_id = f"INV-N{db.execute('SELECT COUNT(*) FROM invoices').fetchone()[0] + 1:04d}"
        db.execute("INSERT INTO invoices VALUES (?, ?, ?, ?, ?, 'received')",
                   (invoice_id, found[0]["supplier_id"], invoice_no.strip(), invoice_date, sum(qty * price for _, qty, price in lines)))
        db.executemany("INSERT INTO invoice_lines (invoice_id, po_line_id, qty, unit_price) VALUES (?, ?, ?, ?)",
                       [(invoice_id, line, qty, price) for line, qty, price in lines])
    return invoice_id


def due_date(terms, invoice_date):
    """지급 조건 글에서 지급 예정일을 계산한다. 모르는 조건이면 None."""
    day = date.fromisoformat(invoice_date)
    found = re.fullmatch(r"송장일로부터 (\d+)일", terms or "")
    if found:
        return day + timedelta(days=int(found.group(1)))
    if terms == "월말 마감 익월 말 지급":
        year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
        return date(year, month, calendar.monthrange(year, month)[1])
    return None


def payment_schedule():
    """승인됐고 아직 지급하지 않은 송장의 지급 예정표. 최신 결정이 승인인 송장만 넣는다."""
    rows = tools._rows(
        """SELECT i.id, i.invoice_no, i.invoice_date, i.total_amount, s.name AS supplier_name, s.payment_terms, d.decided_by
           FROM invoices i JOIN suppliers s ON s.id = i.supplier_id
           JOIN decisions d ON d.id = (SELECT MAX(id) FROM decisions WHERE invoice_id = i.id)
           WHERE d.decision = 'approve' AND i.status != 'paid'"""
    )
    for row in rows:
        row["due"] = due_date(row["payment_terms"], row["invoice_date"])
    return sorted(rows, key=lambda row: (row["due"] is None, row["due"] or date.max, row["id"]))


def pay_due(as_of):
    """지급 예정일이 기준일(as_of)까지인 승인 송장을 지급 처리하고 그 송장 번호들을 돌려준다. 실제 송금은 하지 않는다.

    지급 예정일을 계산하지 못한 건(모르는 지급 조건)은 건드리지 않는다. 지급된 건은 예정표에서 빠지므로 다시 지급되지 않는다.
    """
    due = [row["id"] for row in payment_schedule() if row["due"] and row["due"] <= as_of]
    with closing(sqlite3.connect(tools.DB_PATH)) as db, db:
        for invoice_id in due:
            db.execute("INSERT INTO payments (invoice_id, paid_date) VALUES (?, ?)", (invoice_id, as_of.isoformat()))
            db.execute("UPDATE invoices SET status = 'paid' WHERE id = ?", (invoice_id,))
    return due


def payments():
    """지급한 송장 목록. 최근 지급이 위."""
    return tools._rows(
        """SELECT p.invoice_id AS id, p.paid_date, i.total_amount, s.name AS supplier_name
           FROM payments p JOIN invoices i ON i.id = p.invoice_id JOIN suppliers s ON s.id = i.supplier_id
           ORDER BY p.paid_date DESC, p.invoice_id""")
