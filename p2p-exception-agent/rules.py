"""정상 건을 가려내는 코드 규칙과 수량·금액 차이 계산.

발주서·입고·송장이 일치하면 규칙이 결정하고, 하나라도 어긋나면 에이전트로 넘긴다.
차이 계산은 여기서 하고, 에이전트는 그 결과(findings)를 받아 조사와 판단만 한다.
"""
import tomllib
from pathlib import Path

import tools

HERE = Path(__file__).resolve().parent


def load_settings():
    return tomllib.loads((HERE / "settings.toml").read_text(encoding="utf-8"))


def _pct(value, base):
    """value가 base와 몇 % 다른가."""
    return abs(value - base) / base * 100 if base else float("inf")


def check(invoice_id, settings):
    """송장 한 건을 검사한다.

    result: "approve"(일치, 자동 승인) / "escalate"(일치하지만 자동 승인 한도 초과) / "agent"(불일치)
    findings: 어긋난 내용. 비어 있으면 일치.
    kinds: 어긋난 종류. supplier, date, qty_receipt, qty_po, price, duplicate, total 중에서.
    """
    invoice = tools.get_invoice(invoice_id)
    lines = tools._rows(
        """SELECT i.part_no, pl.po_id, po.supplier_id AS po_supplier_id, po.order_date,
                  il.qty AS billed_qty, il.unit_price AS billed_price,
                  pl.qty AS po_qty, pl.unit_price AS po_price,
                  (SELECT COALESCE(SUM(r.qty), 0) FROM receipts r WHERE r.po_line_id = pl.id) AS received_qty,
                  -- 반려된 송장의 청구는 세지 않는다. 공급사가 정정 송장을 다시 보내면 그것이 중복으로 걸리기 때문이다.
                  (SELECT COALESCE(SUM(o.qty), 0) FROM invoice_lines o JOIN invoices oi ON oi.id = o.invoice_id
                    WHERE o.po_line_id = pl.id AND o.invoice_id != il.invoice_id AND oi.status != 'rejected') AS other_billed_qty,
                  (SELECT c.unit_price FROM contract_prices c
                    WHERE c.supplier_id = po.supplier_id AND c.item_id = pl.item_id
                      AND c.valid_from <= po.order_date AND (c.valid_to IS NULL OR c.valid_to >= po.order_date)
                  ) AS contract_price
           FROM invoice_lines il
           JOIN po_lines pl ON pl.id = il.po_line_id
           JOIN purchase_orders po ON po.id = pl.po_id
           JOIN items i ON i.id = pl.item_id
           WHERE il.invoice_id = ? ORDER BY il.id""",
        invoice_id,
    )
    qty_tol, price_tol = settings["qty_tolerance_pct"], settings["price_tolerance_pct"]
    findings, kinds = [], set()

    def add(kind, text):
        kinds.add(kind)
        findings.append(text)

    for line in lines:
        where = f"{line['po_id']} {line['part_no']}"
        if line["po_supplier_id"] != invoice["supplier_id"]:
            add("supplier", f"{where}: 발주서의 공급사({line['po_supplier_id']})가 송장의 공급사와 다름")
        if invoice["invoice_date"] < line["order_date"]:  # YYYY-MM-DD 글자 비교
            add("date", f"{where}: 송장 날짜 {invoice['invoice_date']}가 발주일 {line['order_date']}보다 앞섬")
        diff = _pct(line["received_qty"], line["billed_qty"])
        if diff > qty_tol:
            add("qty_receipt", f"{where}: 청구 수량 {line['billed_qty']}, 입고 합계 {line['received_qty']} (차이 {diff:.2f}%)")
        diff = _pct(line["billed_qty"], line["po_qty"])
        if diff > qty_tol:
            add("qty_po", f"{where}: 청구 수량 {line['billed_qty']}, 발주 수량 {line['po_qty']} (차이 {diff:.2f}%)")
        diff = _pct(line["billed_price"], line["po_price"])
        if diff > price_tol:
            add("price", f"{where}: 청구 단가 {line['billed_price']}원, 발주 단가 {line['po_price']}원 (차이 {diff:.2f}%)")
        if line["contract_price"] is not None:
            diff = _pct(line["billed_price"], line["contract_price"])
            if diff > price_tol:
                add(
                    "price", f"{where}: 청구 단가 {line['billed_price']}원, 발주일 기준 계약 단가 {line['contract_price']}원 (차이 {diff:.2f}%)"
                )
        if line["other_billed_qty"]:
            add("duplicate", f"{where}: 같은 발주 품목을 청구한 다른 송장이 있음 (다른 송장의 청구 수량 합계 {line['other_billed_qty']})")

    line_sum = sum(line["billed_qty"] * line["billed_price"] for line in lines)
    if abs(invoice["total_amount"] - line_sum) > settings["total_tolerance_won"]:
        add("total", f"송장 합계 {invoice['total_amount']}원, 품목별 금액 합 {line_sum}원")
    same_number = tools._rows(
        "SELECT id FROM invoices WHERE supplier_id = ? AND invoice_no = ? AND id != ? AND status != 'rejected'",
        invoice["supplier_id"], invoice["invoice_no"], invoice_id,
    )
    if same_number:
        add("duplicate", f"같은 공급사의 같은 송장 번호({invoice['invoice_no']})가 이미 있음: {same_number[0]['id']}")

    if findings:
        return {"result": "agent", "findings": findings, "kinds": kinds, "reason": ""}
    if invoice["total_amount"] > settings["auto_approve_limit_won"]:
        return {"result": "escalate", "findings": [], "kinds": kinds,
                "reason": f"서류는 일치하지만 합계 {invoice['total_amount']}원이 자동 승인 한도 {settings['auto_approve_limit_won']}원을 넘음"}
    return {"result": "approve", "findings": [], "kinds": kinds, "reason": "발주서·입고·송장의 수량과 단가가 허용 오차 안에서 일치"}
