"""조사 에이전트의 조회 도구.

도구마다 세 부분이 있다:
  1. 함수: 프로그램이 실제로 실행한다.
  2. 도구 정의: 모델이 읽는 설명이다. 모델은 이것만 본다.
  3. 등록: 파일 맨 아래 TOOLS와 FUNCTIONS.

에이전트는 이 도구로만 데이터를 본다. 저장소를 바꾸려면 _rows만 바꾸면 된다.
"""
import sqlite3
from contextlib import closing
from datetime import date as Date
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "p2p.db"


def _rows(sql, *params):
    # mode=ro: 도구는 조회만 한다. 쓰기 SQL은 SQLite가 거부한다.
    with closing(sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, params)]


def get_invoice(invoice_id):
    """도구가 아니다. 프로그램이 처리할 송장을 읽을 때 쓴다."""
    found = _rows("SELECT * FROM invoices WHERE id = ?", invoice_id)
    if not found:
        raise ValueError(f"no invoice {invoice_id}")
    lines = _rows(
        """SELECT il.id, il.po_line_id, pl.po_id, pl.item_id, i.part_no, i.name AS item_name, i.unit, il.qty, il.unit_price
           FROM invoice_lines il JOIN po_lines pl ON pl.id = il.po_line_id JOIN items i ON i.id = pl.item_id
           WHERE il.invoice_id = ? ORDER BY il.id""",
        invoice_id,
    )
    return {**found[0], "lines": lines}


# 발주서 --------------------------------------------------------------------

GET_PURCHASE_ORDER = {
    "name": "get_purchase_order",
    "description": (
        "발주서 한 건을 조회한다. 공급사, 발주일, 상태와 품목별 발주 수량·발주 단가(원)를 돌려준다. "
        "상태 open은 입고가 더 올 수 있음, closed는 입고가 끝났음을 뜻한다."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"po_id": {"type": "string", "description": "발주서 번호. 송장 품목의 po_id 값."}},
        "required": ["po_id"],
    },
}


def get_purchase_order(po_id):
    found = _rows(
        """SELECT po.id, po.supplier_id, s.name AS supplier_name, po.order_date, po.status
           FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id WHERE po.id = ?""",
        po_id,
    )
    if not found:
        raise ValueError(f"no purchase order {po_id}")
    lines = _rows(
        """SELECT pl.id AS po_line_id, pl.item_id, i.part_no, i.name AS item_name, i.unit, pl.qty, pl.unit_price
           FROM po_lines pl JOIN items i ON i.id = pl.item_id WHERE pl.po_id = ? ORDER BY pl.id""",
        po_id,
    )
    return {**found[0], "lines": lines}


# 입고 ----------------------------------------------------------------------

GET_RECEIPTS = {
    "name": "get_receipts",
    "description": (
        "발주서 한 건의 입고 이력을 날짜순으로 조회한다. 입고 1회가 1행이고, "
        "같은 po_line_id가 여러 번 나오면 분할 입고다. 합계는 계산해 주지 않는다."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"po_id": {"type": "string", "description": "발주서 번호."}},
        "required": ["po_id"],
    },
}


def get_receipts(po_id):
    found = _rows(
        """SELECT r.id AS receipt_id, r.po_line_id, i.part_no, r.received_date, r.qty
           FROM receipts r JOIN po_lines pl ON pl.id = r.po_line_id JOIN items i ON i.id = pl.item_id
           WHERE pl.po_id = ? ORDER BY r.received_date, r.id""",
        po_id,
    )
    return found or f"no receipts recorded for purchase order {po_id}"


# 계약 단가 -----------------------------------------------------------------

GET_CONTRACT_PRICE = {
    "name": "get_contract_price",
    "description": "공급사와 맺은 품목 계약 단가(원) 중 주어진 날짜에 유효한 것을 조회한다.",
    "input_schema": {
        "type": "object",
        "properties": {
            "supplier_id": {"type": "string", "description": "공급사 번호."},
            "item_id": {"type": "string", "description": "품목 번호(item_id, 예: I02). 부품 번호(part_no)를 넣어도 된다."},
            "date": {"type": "string", "description": "기준일, YYYY-MM-DD 형식. 보통 발주일이나 송장일."},
        },
        "required": ["supplier_id", "item_id", "date"],
    },
}


def get_contract_price(supplier_id, item_id, date):
    try:
        date = Date.fromisoformat(date).isoformat()  # 20261005 같은 형식도 SQL의 글자 비교가 맞게 되도록 고쳐 쓴다
    except (TypeError, ValueError):
        raise ValueError("date must be YYYY-MM-DD")
    # 없는 품목을 "계약 없음"으로 답하면 모델이 계약이 없다고 잘못 결론 낸다. 오류로 알린다.
    item = _rows("SELECT id FROM items WHERE id = ?1 OR part_no = ?1", item_id)
    if not item:
        raise ValueError(f"no item {item_id}; use the item_id or part_no from the purchase order")
    if not _rows("SELECT id FROM suppliers WHERE id = ?", supplier_id):
        raise ValueError(f"no supplier {supplier_id}")
    found = _rows(
        """SELECT unit_price, valid_from, valid_to FROM contract_prices
           WHERE supplier_id = ? AND item_id = ? AND valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?)""",
        supplier_id, item[0]["id"], date, date,
    )
    return found or f"no contract price for supplier {supplier_id}, item {item_id} on {date}"


# 과거 청구 -----------------------------------------------------------------

GET_PAST_INVOICES = {
    "name": "get_past_invoices",
    "description": (
        "공급사가 보낸 송장을 최근 순으로 최대 20건 조회한다. 송장마다 번호, 날짜, 합계, 상태와 "
        "청구 품목을 돌려준다. 지금 처리 중인 송장도 결과에 들어 있다. "
        "po_id를 주면 그 발주서를 청구한 송장만 돌려준다."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "supplier_id": {"type": "string", "description": "공급사 번호."},
            "po_id": {"type": "string", "description": "선택. 이 발주서를 청구한 송장만 볼 때 쓴다."},
        },
        "required": ["supplier_id"],
    },
}


def get_past_invoices(supplier_id, po_id=None):
    ids = _rows(
        # 담당자가 반려한 송장은 돌려주지 않는다. 규칙(rules.py)과 같은 기준이다.
        """SELECT id FROM invoices inv WHERE supplier_id = ?1 AND status != 'rejected' AND (?2 IS NULL OR EXISTS (
               SELECT 1 FROM invoice_lines il JOIN po_lines pl ON pl.id = il.po_line_id
               WHERE il.invoice_id = inv.id AND pl.po_id = ?2))
           ORDER BY invoice_date DESC, id DESC LIMIT 20""",
        supplier_id, po_id,
    )
    return [get_invoice(row["id"]) for row in ids] or f"no invoices from supplier {supplier_id}"


# 등록 ----------------------------------------------------------------------

TOOLS = [GET_PURCHASE_ORDER, GET_RECEIPTS, GET_CONTRACT_PRICE, GET_PAST_INVOICES]
FUNCTIONS = {
    "get_purchase_order": get_purchase_order,
    "get_receipts": get_receipts,
    "get_contract_price": get_contract_price,
    "get_past_invoices": get_past_invoices,
}
