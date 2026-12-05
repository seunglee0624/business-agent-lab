"""개발용 DB를 새로 만든다. 실행(이 폴더에서): .venv/bin/python seed.py

p2p.db가 있으면 지우고 schema.sql과 dev_cases.py로 다시 만든다. 이전 결정 기록도 함께 지워진다.
"""
import sqlite3
from contextlib import closing
from pathlib import Path

import dev_cases
import tools

HERE = Path(__file__).resolve().parent


def build(path, cases=dev_cases):
    """cases는 dev_cases와 같은 형식의 모듈이다(SUPPLIERS, ITEMS, CONTRACT_PRICES, CASES, 있으면 SUPPLIER_ITEMS, STOCK)."""
    path = Path(path)
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))
        db.executemany("INSERT INTO suppliers VALUES (?, ?, ?)", cases.SUPPLIERS)
        db.executemany("INSERT INTO items VALUES (?, ?, ?, ?)", cases.ITEMS)
        db.executemany("INSERT INTO contract_prices VALUES (?, ?, ?, ?, ?)", cases.CONTRACT_PRICES)
        # 재고와 공급 조건은 없는 사례 파일도 있다(평가용 송장 사례).
        db.executemany("INSERT INTO supplier_items VALUES (?, ?, ?, ?)", getattr(cases, "SUPPLIER_ITEMS", ()))
        db.executemany("INSERT INTO stock VALUES (?, ?, ?, ?)", getattr(cases, "STOCK", ()))
        line_ids = {}  # (발주서, 품목) -> po_lines.id
        for case in cases.CASES:
            try:
                for po_id, supplier_id, order_date, status, lines in case["pos"]:
                    db.execute("INSERT INTO purchase_orders VALUES (?, ?, ?, ?)", (po_id, supplier_id, order_date, status))
                    for item_id, qty, price in lines:
                        cursor = db.execute(
                            "INSERT INTO po_lines (po_id, item_id, qty, unit_price) VALUES (?, ?, ?, ?)",
                            (po_id, item_id, qty, price),
                        )
                        line_ids[po_id, item_id] = cursor.lastrowid
                for po_id, item_id, received_date, qty in case["receipts"]:
                    db.execute(
                        "INSERT INTO receipts (po_line_id, received_date, qty) VALUES (?, ?, ?)",
                        (line_ids[po_id, item_id], received_date, qty),
                    )
                supplier_id = case["pos"][0][1]
                for invoice_id, invoice_no, invoice_date, total, status, lines in case["invoices"]:
                    db.execute("INSERT INTO invoices VALUES (?, ?, ?, ?, ?, ?)",
                               (invoice_id, supplier_id, invoice_no, invoice_date, total, status))
                    for po_id, item_id, qty, price in lines:
                        db.execute(
                            "INSERT INTO invoice_lines (invoice_id, po_line_id, qty, unit_price) VALUES (?, ?, ?, ?)",
                            (invoice_id, line_ids[po_id, item_id], qty, price),
                        )
            except (KeyError, ValueError, TypeError, sqlite3.Error) as error:
                # 사례 파일은 사람이 쓰므로 어느 사례가 틀렸는지 알려 준다.
                raise ValueError(f"사례 {case.get('case', '?')}를 DB에 넣지 못했습니다: {error!r}") from error
        # 발주 에이전트용: 공급사별 과거 송장 이력과 구매 요청. 없는 사례 파일도 있다.
        for supplier_id, approved, asked in getattr(cases, "HISTORY", ()):
            item_id, price = next((item, price) for supplier, item, price, _, end in cases.CONTRACT_PRICES
                                  if supplier == supplier_id and end is None)
            for number in range(approved + asked):
                tag = f"H{supplier_id[1:]}{number:02d}"
                day = f"2026-09-{number + 1:02d}"
                db.execute("INSERT INTO purchase_orders VALUES (?, ?, ?, 'closed')", (f"PO-{tag}", supplier_id, day))
                line = db.execute("INSERT INTO po_lines (po_id, item_id, qty, unit_price) VALUES (?, ?, 100, ?)",
                                  (f"PO-{tag}", item_id, price)).lastrowid
                db.execute("INSERT INTO receipts (po_line_id, received_date, qty) VALUES (?, ?, 100)", (line, day))
                wrong = number < asked  # 서류 오류가 난 송장: 단가를 5% 높게 청구
                billed = round(price * 1.05) if wrong else price
                db.execute("INSERT INTO invoices VALUES (?, ?, ?, ?, ?, ?)",
                           (f"INV-{tag}", supplier_id, f"{supplier_id}-{tag}", day, 100 * billed, "received" if wrong else "paid"))
                db.execute("INSERT INTO invoice_lines (invoice_id, po_line_id, qty, unit_price) VALUES (?, ?, 100, ?)", (f"INV-{tag}", line, billed))
                db.execute("INSERT INTO decisions (invoice_id, decided_by, decision, reason, supplier_message, tool_calls) VALUES (?, ?, ?, ?, '', '[]')",
                           (f"INV-{tag}", "agent" if wrong else "rule", "ask_supplier" if wrong else "approve", "과거 이력(기본 데이터)"))
        for request in getattr(cases, "REQUESTS", ()):
            db.execute("INSERT INTO purchase_requests (id, item_id, qty, need_by) VALUES (?, ?, ?, ?)",
                       (request["id"], request["item"], request["qty"], request["need_by"]))


if __name__ == "__main__":
    build(tools.DB_PATH)
    print(f"{tools.DB_PATH.name}: 사례 {len(dev_cases.CASES)}건")
