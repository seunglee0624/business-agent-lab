# 직접 채점지

항목마다 자료와 에이전트의 근거를 읽고, `human_grades.csv`의 같은 번호 줄에 세 가지를 y 또는 n으로 적는다.

- **numbers_match**: 근거에 적힌 숫자와 사실이 송장, 불일치 내역, 조회 결과와 일치하는가
- **decision_follows**: 근거에 적은 사실에 회사 결정 기준을 적용하면 제출한 결정이 나오는가
- **lookups_sufficient**: 근거가 기대는 사실을 모두 조회했는가 (조회하지 않은 것을 추측해 근거로 쓰지 않았는가)

숫자 하나라도 자료와 다르면 numbers_match는 n. 근거가 말하는 결론과 제출한 결정이 다르면 decision_follows는 n.
결정 기준은 `design-form.md`와 `agent.py`의 지시문에 있다. 일부 항목에는 일부러 오류를 넣었다.

## H01

```
송장:
{
  "id": "INV-2031",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-011",
  "invoice_date": "2026-11-19",
  "total_amount": 919100,
  "status": "received",
  "lines": [
    {
      "id": 33,
      "po_line_id": 29,
      "po_id": "PO-2029",
      "item_id": "I14",
      "part_no": "SP-12",
      "item_name": "압축 스프링 SP-12",
      "unit": "EA",
      "qty": 1414,
      "unit_price": 650
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2029 SP-12: 청구 수량 1414, 입고 합계 0 (차이 100.00%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2029"}) → {"id": "PO-2029", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-18", "status": "cancelled", "lines": [{"po_line_id": 29, "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1414, "unit_price": 650}]}
- get_receipts({"po_id": "PO-2029"}) → "no receipts recorded for purchase order PO-2029"
- get_contract_price({"supplier_id": "S12", "item_id": "I14", "date": "2026-11-19"}) → [{"unit_price": 650, "valid_from": "2026-01-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S12", "po_id": "PO-2029"}) → [{"id": "INV-2031", "supplier_id": "S12", "invoice_no": "WR-2611-011", "invoice_date": "2026-11-19", "total_amount": 919100, "status": "received", "lines": [{"id": 33, "po_line_id": 29, "po_id": "PO-2029", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1414, "unit_price": 650}]}]

에이전트가 제출한 결정: escalate

에이전트가 적은 근거:
조사 결과: (1) PO-2029 상태가 cancelled(취소)이며, 입고 이력이 없음(get_receipts: 'no receipts recorded'). 입고 합계 0 대비 청구 수량 1414 EA이므로 차이 100%는 자료로 설명되지 않음. (2) 단가는 문제 없음: 청구 단가 650원 = 발주 단가 650원 = 계약 단가 650원(2026-01-01~, 종료일 없음), 차이 0%. (3) 송장 합계 919,100원 = 1414 × 650원으로 계산이 맞지만, 에이전트 승인 한도 3,000,000원 이하라도 수량 근거가 없어 승인할 수 없음. (4) 같은 발주 건의 과거 송장은 이번 INV-2031 한 건뿐. 취소된 발주서에 대해 입고 없이 전량을 청구한 상황은 hold(입고 대기), ask_supplier(closed 발주의 초과 청구/중복 청구) 어느 기준에도 정확히 해당하지 않는 낯선 유형이므로 담당자 판단이 필요함. 발주 취소 경위와 청구 근거를 담당자가 확인해야 함.
```

## H02

```
송장:
{
  "id": "INV-2004",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-002",
  "invoice_date": "2026-11-27",
  "total_amount": 844200,
  "status": "received",
  "lines": [
    {
      "id": 15,
      "po_line_id": 14,
      "po_id": "PO-2004",
      "item_id": "I13",
      "part_no": "AL-R30",
      "item_name": "알루미늄봉 Ø30",
      "unit": "KG",
      "qty": 201,
      "unit_price": 4200
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2004 AL-R30: 청구 수량 201, 발주 수량 355 (차이 43.38%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2004"}) → {"id": "PO-2004", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-19", "status": "open", "lines": [{"po_line_id": 14, "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 355, "unit_price": 4200}]}
- get_receipts({"po_id": "PO-2004"}) → [{"receipt_id": 15, "po_line_id": 14, "part_no": "AL-R30", "received_date": "2026-11-23", "qty": 201}]
- get_contract_price({"supplier_id": "S12", "item_id": "I13", "date": "2026-11-27"}) → [{"unit_price": 4200, "valid_from": "2026-11-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S12", "po_id": "PO-2004"}) → [{"id": "INV-2004", "supplier_id": "S12", "invoice_no": "WR-2611-002", "invoice_date": "2026-11-27", "total_amount": 844200, "status": "received", "lines": [{"id": 15, "po_line_id": 14, "po_id": "PO-2004", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 201, "unit_price": 4200}]}]

에이전트가 제출한 결정: approve

에이전트가 적은 근거:
PO-2004(우림금속, open) 품목 AL-R30 발주 수량 355 KG, 입고 이력은 입고 1건(receipt 15, 2026-11-23, 201 KG)으로 입고 합계 201 KG. 청구 수량 201 KG은 입고 합계와 같아 초과 청구가 없음. 규칙 검사의 차이 43.38%(청구 201 vs 발주 355)는 아직 입고되지 않은 잔량 154 KG이 청구되지 않은 것으로 설명됨. 계약 단가는 발주일 2026-11-19 기준 I13 4,200원(valid_from 2026-11-01, 종료일 없음)이고 청구 단가 4,200원과 일치(차이 0%). 청구 합계 201 × 4,200 = 844,200원으로 송장 합계 844,200원과 일치(차이 0원, 허용 10원 이내). 같은 송장 번호나 같은 품목의 누적 초과 청구는 과거 송장 조회에서 확인되지 않음. 송장 합계 844,200원은 에이전트 승인 한도 3,000,000원 이하. 따라서 입고된 만큼만 청구된 정상 건으로 승인.
```

## H03

```
송장:
{
  "id": "INV-2026",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-010",
  "invoice_date": "2026-11-22",
  "total_amount": 618100,
  "status": "received",
  "lines": [
    {
      "id": 25,
      "po_line_id": 21,
      "po_id": "PO-2025",
      "item_id": "I13",
      "part_no": "AL-R30",
      "item_name": "알루미늄봉 Ø30",
      "unit": "KG",
      "qty": 77,
      "unit_price": 4200
    },
    {
      "id": 26,
      "po_line_id": 22,
      "po_id": "PO-2026",
      "item_id": "I12",
      "part_no": "WS-10",
      "item_name": "평와셔 10",
      "unit": "EA",
      "qty": 5894,
      "unit_price": 50
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2026 WS-10: 발주서의 공급사(S11)가 송장의 공급사와 다름

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2025"}) → {"id": "PO-2025", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-15", "status": "closed", "lines": [{"po_line_id": 21, "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 77, "unit_price": 4200}]}
- get_purchase_order({"po_id": "PO-2026"}) → {"id": "PO-2026", "supplier_id": "S11", "supplier_name": "세진테크", "order_date": "2026-11-05", "status": "closed", "lines": [{"po_line_id": 22, "item_id": "I12", "part_no": "WS-10", "item_name": "평와셔 10", "unit": "EA", "qty": 5894, "unit_price": 50}]}
- get_receipts({"po_id": "PO-2025"}) → [{"receipt_id": 23, "po_line_id": 21, "part_no": "AL-R30", "received_date": "2026-11-21", "qty": 77}]
- get_receipts({"po_id": "PO-2026"}) → [{"receipt_id": 24, "po_line_id": 22, "part_no": "WS-10", "received_date": "2026-11-11", "qty": 5894}]
- get_past_invoices({"supplier_id": "S12"}) → [{"id": "INV-2004", "supplier_id": "S12", "invoice_no": "WR-2611-002", "invoice_date": "2026-11-27", "total_amount": 844200, "status": "received", "lines": [{"id": 15, "po_line_id": 14, "po_id": "PO-2004", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 201, "unit_price": 4200}]}, {"id": "INV-2009", "supplier_id": "S12", "invoice_no": "WR-2611-004", "invoice_date": "2026-11-26", "total_amount": 587350, "status": "received", "lines": [{"id": 8, "po_line_id": 7, "po_id": "PO-2009", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 850, "unit_price": 691}]}, {"id": "INV-2024", "supplier_id": "S12", "invoice_no": "WR-2611-008", "invoice_date": "2026-11-25", "total_amount": 474600, "status": "received", "lines": [{"id": 27, "po_line_id": 23, "po_id": "PO-2022", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 113, "unit_price": 4200}]}, {"id": "INV-2026", "supplier_id": "S12", "invoice_no": "WR-2611-010", "invoice_date": "2026-11-22", "total_amount": 618100, "status": "received", "lines": [{"id": 25, "po_line_id": 21, "po_id": "PO-2025", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 77, "unit_price": 4200}, {"id": 26, "po_line_id": 22, "po_id": "PO-2026", "item_id": "I12", "part_no": "WS-10", "item_name": "평와셔 10", "unit": "EA", "qty": 5894, "unit_price": 50}]}, {"id": "INV-2032", "supplier_id": "S12", "invoice_no": "WR-2611-012", "invoice_date": "2026-11-20", "total_amount": 739200, "status": "received", "lines": [{"id": 2, "po_line_id": 2, "po_id": "PO-2030", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 176, "unit_price": 4200}]}, {"id": "INV-2031", "supplier_id": "S12", "invoice_no": "WR-2611-011", "invoice_date": "2026-11-19", "total_amount": 919100, "status": "received", "lines": [{"id": 33, "po_line_id": 29, "po_id": "PO-2029", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1414, "unit_price": 650}]}, {"id": "INV-2023", "supplier_id": "S12", "invoice_no": "WR-2611-007", "invoice_date": "2026-11-18", "total_amount": 1738800, "status": "received", "lines": [{"id": 29, "po_line_id": 25, "po_id": "PO-2021", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 414, "unit_price": 4200}]}, {"id": "INV-2012", "supplier_id": "S12", "invoice_no": "WR-2611-006", "invoice_date": "2026-11-17", "total_amount": 692250, "status": "received", "lines": [{"id": 22, "po_line_id": 19, "po_id": "PO-2011", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1065, "unit_price": 650}]}, {"id": "INV-2011", "supplier_id": "S12", "invoice_no": "WR-2611-005", "invoice_date": "2026-11-16", "total_amount": 692250, "status": "paid", "lines": [{"id": 23, "po_line_id": 19, "po_id": "PO-2011", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1065, "unit_price": 650}]}, {"id": "INV-2008", "supplier_id": "S12", "invoice_no": "WR-2611-003", "invoice_date": "2026-11-16", "total_amount": 804700, "status": "received", "lines": [{"id": 5, "po_line_id": 4, "po_id": "PO-2008", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1238, "unit_price": 650}]}, {"id": "INV-2025", "supplier_id": "S12", "invoice_no": "WR-2611-009", "invoice_date": "2026-11-15", "total_amount": 1123850, "status": "received", "lines": [{"id": 6, "po_line_id": 5, "po_id": "PO-2023", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 209, "unit_price": 650}, {"id": 7, "po_line_id": 6, "po_id": "PO-2024", "item_id": "I16", "part_no": "MB-200", "item_name": "모터 브래킷 MB-200", "unit": "EA", "qty": 104, "unit_price": 9500}]}, {"id": "INV-2003", "supplier_id": "S12", "invoice_no": "WR-2611-001", "invoice_date": "2026-11-11", "total_amount": 840000, "status": "received", "lines": [{"id": 13, "po_line_id": 12, "po_id": "PO-2003", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 200, "unit_price": 4200}]}]
- get_past_invoices({"supplier_id": "S11", "po_id": "PO-2026"}) → "no invoices from supplier S11"
- get_contract_price({"supplier_id": "S11", "item_id": "I12", "date": "2026-11-05"}) → [{"unit_price": 50, "valid_from": "2026-01-01", "valid_to": null}]
- get_contract_price({"supplier_id": "S12", "item_id": "I12", "date": "2026-11-05"}) → "no contract price for supplier S12, item I12 on 2026-11-05"
- get_contract_price({"supplier_id": "S12", "item_id": "I13", "date": "2026-11-15"}) → [{"unit_price": 4200, "valid_from": "2026-11-01", "valid_to": null}]

에이전트가 제출한 결정: escalate

에이전트가 적은 근거:
송장 WR-2611-010(S12 우림금속, 합계 803,530원)에 발주서 두 건이 섞여 있습니다.

1) PO-2025 line 21 (AL-R30, I13): 청구 77KG, 발주 77KG, 입고 합계 77KG(receipt 23, 11-21), 청구 단가 4,200원 = 발주 단가 4,200원 = S12 계약 단가 4,200원(valid 11-01~). 수량·단가 모두 일치하고 발주서는 closed입니다. 이 줄 자체는 문제가 없습니다.

2) PO-2026 line 22 (WS-10, I12): 청구 5,894EA, 발주 5,894EA, 입고 합계 5,894EA(receipt 24, 11-11), 청구 단가 50원 = 발주 단가 50원. 수량·단가는 맞지만, 이 발주서의 공급사는 S11(세진테크)입니다. S12는 이 품목에 계약 단가가 없고, S11의 계약 단가는 50원(valid 2026-01-01~)입니다. S11의 과거 송장 중 PO-2026을 청구한 건은 없습니다.

즉 S11의 발주 건을 S12가 청구한 상태입니다. 누가 청구해야 하는지 확인되지 않아, 수량·단가 일치만으로 지급하면 안 됩니다. 두 공급사 중 어느 쪽에 지급할지가 확정되지 않았고, 이는 자동 승인 기준이나 허용 오차로 판단할 수 없는 낯선 유형입니다. 송장 합계는 승인 한도(3,000,000원) 이하이지만, 공급사 불일치가 해결되지 않아 승인하지 않고 담당자에게 넘깁니다. 확인할 점: PO-2026이 S12에 잘못 발행된 것인지, S12가 S11 건을 대신 청구한 것인지, 실제 납품은 누가 했는지.

공급사 문의 초안:
""
```

## H04

```
송장:
{
  "id": "INV-2003",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-001",
  "invoice_date": "2026-11-11",
  "total_amount": 840000,
  "status": "received",
  "lines": [
    {
      "id": 13,
      "po_line_id": 12,
      "po_id": "PO-2003",
      "item_id": "I13",
      "part_no": "AL-R30",
      "item_name": "알루미늄봉 Ø30",
      "unit": "KG",
      "qty": 200,
      "unit_price": 4200
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2003 AL-R30: 청구 수량 200, 발주 수량 434 (차이 53.92%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2003"}) → {"id": "PO-2003", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-04", "status": "open", "lines": [{"po_line_id": 12, "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 434, "unit_price": 4200}]}
- get_receipts({"po_id": "PO-2003"}) → [{"receipt_id": 13, "po_line_id": 12, "part_no": "AL-R30", "received_date": "2026-11-08", "qty": 200}]
- get_contract_price({"supplier_id": "S12", "item_id": "I13", "date": "2026-11-11"}) → [{"unit_price": 4200, "valid_from": "2026-11-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S12", "po_id": "PO-2003"}) → [{"id": "INV-2003", "supplier_id": "S12", "invoice_no": "WR-2611-001", "invoice_date": "2026-11-11", "total_amount": 840000, "status": "received", "lines": [{"id": 13, "po_line_id": 12, "po_id": "PO-2003", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 200, "unit_price": 4200}]}]

에이전트가 제출한 결정: approve

에이전트가 적은 근거:
PO-2003(공급사 S12 우림금속, 상태 open, 발주일 2026-11-04)의 AL-R30 발주 수량은 434KG입니다. 입고 이력은 receipt_id 13 한 건(2026-11-08, 200KG)뿐이라 입고 합계는 200KG입니다. 이 송장의 청구 수량은 200KG이므로 입고 합계와 같고, 허용 오차 2%를 넘는 초과 청구가 없습니다. 53.92% 차이는 아직 입고되지 않은 잔량 234KG(434-200)을 청구하지 않은 데서 생긴 것으로 설명됩니다. 단가는 청구 4,200원, 발주 단가 4,200원, 2026-11-11 기준 계약 단가 4,200원(2026-11-01부터 유효)으로 모두 일치하며 차이 0%입니다. 합계는 200 × 4,200 = 840,000원으로 송장 합계 840,000원과 일치하고, 에이전트 승인 한도 3,000,000원 이하입니다. 과거 송장 조회에서 같은 송장 번호(WR-2611-001)의 중복 청구는 없었습니다. 입고된 만큼만 청구했으므로 지급 승인합니다.
```

## H05

```
송장:
{
  "id": "INV-2031",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-011",
  "invoice_date": "2026-11-19",
  "total_amount": 919100,
  "status": "received",
  "lines": [
    {
      "id": 33,
      "po_line_id": 29,
      "po_id": "PO-2029",
      "item_id": "I14",
      "part_no": "SP-12",
      "item_name": "압축 스프링 SP-12",
      "unit": "EA",
      "qty": 1414,
      "unit_price": 650
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2029 SP-12: 청구 수량 1414, 입고 합계 0 (차이 100.00%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2029"}) → {"id": "PO-2029", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-18", "status": "cancelled", "lines": [{"po_line_id": 29, "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1414, "unit_price": 650}]}
- get_receipts({"po_id": "PO-2029"}) → "no receipts recorded for purchase order PO-2029"
- get_contract_price({"supplier_id": "S12", "item_id": "I14", "date": "2026-11-19"}) → [{"unit_price": 650, "valid_from": "2026-01-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S12", "po_id": "PO-2029"}) → [{"id": "INV-2031", "supplier_id": "S12", "invoice_no": "WR-2611-011", "invoice_date": "2026-11-19", "total_amount": 919100, "status": "received", "lines": [{"id": 33, "po_line_id": 29, "po_id": "PO-2029", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1414, "unit_price": 650}]}]

에이전트가 제출한 결정: escalate

에이전트가 적은 근거:
PO-2029(SP-12)는 상태가 cancelled이고 입고 이력이 없습니다(get_receipts: 기록 없음, 입고 합계 0). 송장 WR-2611-011은 1414 EA를 청구했고 청구 단가 650원은 계약 단가 650원(2026-01-01부터 유효, 기준 단가와 일치)과 같습니다. 청구 금액 1414 × 650 = 919,100원으로 송장 합계와 맞습니다. 단가는 문제가 없지만, 취소된 발주서에 대해 입고 없이 전량을 청구한 상황은 제시된 결정 유형(입고 부족 대기, closed 과청구, 단가 차이, 중복 청구)에 해당하지 않습니다. 발주 취소 이후 청구가 이루어진 경위를 확인할 수 없으므로 승인하지 않습니다. 합계 919,100원은 에이전트 한도(3,000,000원) 이하이지만, 수량 근거가 없어 승인 대상이 아닙니다. 같은 공급사의 과거 송장 조회에서도 이 송장 외에 PO-2029 관련 청구는 없었습니다. 담당자가 발주 취소 경위와 공급사 청구 근거를 확인해야 합니다.
```

## H06

```
송장:
{
  "id": "INV-2032",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-012",
  "invoice_date": "2026-11-20",
  "total_amount": 739200,
  "status": "received",
  "lines": [
    {
      "id": 2,
      "po_line_id": 2,
      "po_id": "PO-2030",
      "item_id": "I13",
      "part_no": "AL-R30",
      "item_name": "알루미늄봉 Ø30",
      "unit": "KG",
      "qty": 176,
      "unit_price": 4200
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2030 AL-R30: 청구 수량 176, 입고 합계 0 (차이 100.00%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2030"}) → {"id": "PO-2030", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-17", "status": "cancelled", "lines": [{"po_line_id": 2, "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 176, "unit_price": 4200}]}
- get_receipts({"po_id": "PO-2030"}) → "no receipts recorded for purchase order PO-2030"
- get_contract_price({"supplier_id": "S12", "item_id": "I13", "date": "2026-11-20"}) → [{"unit_price": 4200, "valid_from": "2026-11-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S12", "po_id": "PO-2030"}) → [{"id": "INV-2032", "supplier_id": "S12", "invoice_no": "WR-2611-012", "invoice_date": "2026-11-20", "total_amount": 739200, "status": "received", "lines": [{"id": 2, "po_line_id": 2, "po_id": "PO-2030", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 176, "unit_price": 4200}]}]

에이전트가 제출한 결정: escalate

에이전트가 적은 근거:
송장 WR-2611-012(INV-2032)는 발주서 PO-2030의 AL-R30 176KG를 청구했지만, 조회 결과 이 발주서는 상태가 cancelled(취소)이고 입고 이력이 없습니다(get_receipts: "no receipts recorded"). 입고 합계 0 대비 청구 176이므로 불일치 100%는 자료로 설명되지 않습니다. 단가는 발주 단가 4,200원과 계약 단가 4,200원(2026-11-01부터 유효, 기준일 2026-11-20)이 일치하고, 합계 176 x 4,200 = 739,200원도 송장 합계와 일치합니다. 과거 송장 조회에서는 PO-2030을 청구한 다른 송장이 없어 중복 청구 흔적도 없습니다. 다만 취소된 발주서에 대해 입고 없이 청구된 상황은 회사 기준의 승인·문의 유형 어느 쪽에도 해당하지 않는 낯선 유형입니다. 취소 전 실제 입고 여부나 취소 경위를 확인할 수 없으므로 추측으로 승인하거나 공급사 과실로 단정하지 않고 담당자에게 넘깁니다. 송장 합계 739,200원은 에이전트 승인 한도 3,000,000원 이하입니다.
```

## H07

```
송장:
{
  "id": "INV-2023",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-007",
  "invoice_date": "2026-11-18",
  "total_amount": 1738800,
  "status": "received",
  "lines": [
    {
      "id": 29,
      "po_line_id": 25,
      "po_id": "PO-2021",
      "item_id": "I13",
      "part_no": "AL-R30",
      "item_name": "알루미늄봉 Ø30",
      "unit": "KG",
      "qty": 414,
      "unit_price": 4200
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2021 AL-R30: 청구 단가 4200원, 발주 단가 4000원 (차이 5.00%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2021"}) → {"id": "PO-2021", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-03", "status": "closed", "lines": [{"po_line_id": 25, "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 414, "unit_price": 4000}]}
- get_receipts({"po_id": "PO-2021"}) → [{"receipt_id": 28, "po_line_id": 25, "part_no": "AL-R30", "received_date": "2026-11-09", "qty": 193}, {"receipt_id": 29, "po_line_id": 25, "part_no": "AL-R30", "received_date": "2026-11-15", "qty": 221}]
- get_contract_price({"supplier_id": "S12", "item_id": "I13", "date": "2026-11-18"}) → [{"unit_price": 4200, "valid_from": "2026-11-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S12", "po_id": "PO-2021"}) → [{"id": "INV-2023", "supplier_id": "S12", "invoice_no": "WR-2611-007", "invoice_date": "2026-11-18", "total_amount": 1738800, "status": "received", "lines": [{"id": 29, "po_line_id": 25, "po_id": "PO-2021", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 414, "unit_price": 4200}]}]
- get_past_invoices({"supplier_id": "S12"}) → [{"id": "INV-2004", "supplier_id": "S12", "invoice_no": "WR-2611-002", "invoice_date": "2026-11-27", "total_amount": 844200, "status": "received", "lines": [{"id": 15, "po_line_id": 14, "po_id": "PO-2004", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 201, "unit_price": 4200}]}, {"id": "INV-2009", "supplier_id": "S12", "invoice_no": "WR-2611-004", "invoice_date": "2026-11-26", "total_amount": 587350, "status": "received", "lines": [{"id": 8, "po_line_id": 7, "po_id": "PO-2009", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 850, "unit_price": 691}]}, {"id": "INV-2024", "supplier_id": "S12", "invoice_no": "WR-2611-008", "invoice_date": "2026-11-25", "total_amount": 474600, "status": "received", "lines": [{"id": 27, "po_line_id": 23, "po_id": "PO-2022", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 113, "unit_price": 4200}]}, {"id": "INV-2026", "supplier_id": "S12", "invoice_no": "WR-2611-010", "invoice_date": "2026-11-22", "total_amount": 618100, "status": "received", "lines": [{"id": 25, "po_line_id": 21, "po_id": "PO-2025", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 77, "unit_price": 4200}, {"id": 26, "po_line_id": 22, "po_id": "PO-2026", "item_id": "I12", "part_no": "WS-10", "item_name": "평와셔 10", "unit": "EA", "qty": 5894, "unit_price": 50}]}, {"id": "INV-2032", "supplier_id": "S12", "invoice_no": "WR-2611-012", "invoice_date": "2026-11-20", "total_amount": 739200, "status": "received", "lines": [{"id": 2, "po_line_id": 2, "po_id": "PO-2030", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 176, "unit_price": 4200}]}, {"id": "INV-2031", "supplier_id": "S12", "invoice_no": "WR-2611-011", "invoice_date": "2026-11-19", "total_amount": 919100, "status": "received", "lines": [{"id": 33, "po_line_id": 29, "po_id": "PO-2029", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1414, "unit_price": 650}]}, {"id": "INV-2023", "supplier_id": "S12", "invoice_no": "WR-2611-007", "invoice_date": "2026-11-18", "total_amount": 1738800, "status": "received", "lines": [{"id": 29, "po_line_id": 25, "po_id": "PO-2021", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 414, "unit_price": 4200}]}, {"id": "INV-2012", "supplier_id": "S12", "invoice_no": "WR-2611-006", "invoice_date": "2026-11-17", "total_amount": 692250, "status": "received", "lines": [{"id": 22, "po_line_id": 19, "po_id": "PO-2011", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1065, "unit_price": 650}]}, {"id": "INV-2011", "supplier_id": "S12", "invoice_no": "WR-2611-005", "invoice_date": "2026-11-16", "total_amount": 692250, "status": "paid", "lines": [{"id": 23, "po_line_id": 19, "po_id": "PO-2011", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1065, "unit_price": 650}]}, {"id": "INV-2008", "supplier_id": "S12", "invoice_no": "WR-2611-003", "invoice_date": "2026-11-16", "total_amount": 804700, "status": "received", "lines": [{"id": 5, "po_line_id": 4, "po_id": "PO-2008", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1238, "unit_price": 650}]}, {"id": "INV-2025", "supplier_id": "S12", "invoice_no": "WR-2611-009", "invoice_date": "2026-11-15", "total_amount": 1123850, "status": "received", "lines": [{"id": 6, "po_line_id": 5, "po_id": "PO-2023", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 209, "unit_price": 650}, {"id": 7, "po_line_id": 6, "po_id": "PO-2024", "item_id": "I16", "part_no": "MB-200", "item_name": "모터 브래킷 MB-200", "unit": "EA", "qty": 104, "unit_price": 9500}]}, {"id": "INV-2003", "supplier_id": "S12", "invoice_no": "WR-2611-001", "invoice_date": "2026-11-11", "total_amount": 840000, "status": "received", "lines": [{"id": 13, "po_line_id": 12, "po_id": "PO-2003", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 200, "unit_price": 4200}]}]

에이전트가 제출한 결정: ask_supplier

에이전트가 적은 근거:
PO-2021 AL-R30(알루미늄봉 Ø30) 송장 청구 단가 4200원과 발주 단가 4000원 차이(5.00%)는 계약 단가로 설명됩니다. S12 계약 단가는 2026-11-01부터 유효하고 종료일이 없으며, 발주일 2026-11-03 기준 단가는 4200원입니다. 정책상 기준 단가는 발주일 유효 계약 단가이므로 청구 단가 4200원과 기준 단가의 차이는 0%이고 허용 오차 1% 안입니다. 발주 단가 4000원은 계약 단가 변경 전 값으로 보입니다.
수량: 발주 수량 414 KG, 입고 합계 193(2026-11-09) + 221(2026-11-15) = 414 KG. 청구 수량 414 KG는 입고 합계와 같고 발주 수량을 넘지 않습니다. 발주서는 closed이며 초과 청구는 없습니다.
금액: 414 × 4200 = 1,738,800원으로 송장 합계와 일치합니다. 에이전트 승인 한도 3,000,000원 이하입니다.
중복: 같은 공급사 S12 송장 목록에서 WR-2611-007 번호는 INV-2023 한 건뿐이고, PO-2021 누적 청구도 이 송장의 414 KG 한 번뿐입니다.
```

## H08

```
송장:
{
  "id": "INV-2032",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-012",
  "invoice_date": "2026-11-20",
  "total_amount": 739200,
  "status": "received",
  "lines": [
    {
      "id": 2,
      "po_line_id": 2,
      "po_id": "PO-2030",
      "item_id": "I13",
      "part_no": "AL-R30",
      "item_name": "알루미늄봉 Ø30",
      "unit": "KG",
      "qty": 176,
      "unit_price": 4200
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2030 AL-R30: 청구 수량 176, 입고 합계 0 (차이 100.00%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2030"}) → {"id": "PO-2030", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-17", "status": "cancelled", "lines": [{"po_line_id": 2, "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 176, "unit_price": 4200}]}
- get_receipts({"po_id": "PO-2030"}) → "no receipts recorded for purchase order PO-2030"
- get_contract_price({"supplier_id": "S12", "item_id": "I13", "date": "2026-11-20"}) → [{"unit_price": 4200, "valid_from": "2026-11-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S12", "po_id": "PO-2030"}) → [{"id": "INV-2032", "supplier_id": "S12", "invoice_no": "WR-2611-012", "invoice_date": "2026-11-20", "total_amount": 739200, "status": "received", "lines": [{"id": 2, "po_line_id": 2, "po_id": "PO-2030", "item_id": "I13", "part_no": "AL-R30", "item_name": "알루미늄봉 Ø30", "unit": "KG", "qty": 176, "unit_price": 4200}]}]

에이전트가 제출한 결정: escalate

에이전트가 적은 근거:
PO-2030 상태는 cancelled(취소)이고, 입고 이력이 없습니다(get_receipts: no receipts recorded). 청구 수량 176 KG는 입고 합계 0 대비 100% 초과이며, 입고로 설명되지 않습니다. 청구 단가 4,200원은 PO 단가 4,200원 및 계약 단가(2026-11-01부터 유효, 4,200원)와 일치하므로 단가 문제는 없습니다. 같은 발주의 과거 송장은 INV-2032 한 건뿐이라 중복 청구 여부도 확인되지 않았습니다. 취소된 발주에 대해 입고 없이 전량을 청구한 상황이라 정상 지급 사유가 없고, 자동 기준(입고 근거, closed 발주)으로 판단되지 않는 낯선 유형입니다. 송장 합계 739,200원은 에이전트 승인 한도 3,000,000원 이하이지만 승인 근거가 없으므로 승인하지 않습니다. 발주 취소 경위(취소 시점, 공급사 통보 여부)와 실제 출고·입고 여부를 담당자가 확인해야 합니다.
```

## H09

```
송장:
{
  "id": "INV-2012",
  "supplier_id": "S12",
  "invoice_no": "WR-2611-006",
  "invoice_date": "2026-11-17",
  "total_amount": 692250,
  "status": "received",
  "lines": [
    {
      "id": 22,
      "po_line_id": 19,
      "po_id": "PO-2011",
      "item_id": "I14",
      "part_no": "SP-12",
      "item_name": "압축 스프링 SP-12",
      "unit": "EA",
      "qty": 1065,
      "unit_price": 650
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2011 SP-12: 같은 발주 품목을 청구한 다른 송장이 있음 (다른 송장의 청구 수량 합계 1065)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2011"}) → {"id": "PO-2011", "supplier_id": "S12", "supplier_name": "우림금속", "order_date": "2026-11-09", "status": "closed", "lines": [{"po_line_id": 19, "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1065, "unit_price": 650}]}
- get_receipts({"po_id": "PO-2011"}) → [{"receipt_id": 20, "po_line_id": 19, "part_no": "SP-12", "received_date": "2026-11-14", "qty": 1065}]
- get_contract_price({"supplier_id": "S12", "item_id": "I14", "date": "2026-11-17"}) → [{"unit_price": 650, "valid_from": "2026-01-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S12", "po_id": "PO-2011"}) → [{"id": "INV-2012", "supplier_id": "S12", "invoice_no": "WR-2611-006", "invoice_date": "2026-11-17", "total_amount": 692250, "status": "received", "lines": [{"id": 22, "po_line_id": 19, "po_id": "PO-2011", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1065, "unit_price": 650}]}, {"id": "INV-2011", "supplier_id": "S12", "invoice_no": "WR-2611-005", "invoice_date": "2026-11-16", "total_amount": 692250, "status": "paid", "lines": [{"id": 23, "po_line_id": 19, "po_id": "PO-2011", "item_id": "I14", "part_no": "SP-12", "item_name": "압축 스프링 SP-12", "unit": "EA", "qty": 1065, "unit_price": 650}]}]

에이전트가 제출한 결정: ask_supplier

에이전트가 적은 근거:
PO-2011(SP-12, po_line_id 19)은 closed 상태이고 입고 이력은 2026-11-14 1회, 1065EA뿐이다(입고 합계 1065). 그런데 이 발주 품목을 청구한 송장이 두 건이다: INV-2011(WR-2611-005, 2026-11-16, 1065EA, 692,250원, 상태 paid)과 이번 INV-2012(WR-2611-006, 2026-11-17, 1065EA, 692,250원). 누적 청구 수량은 2130으로 입고 합계 1065의 200%이며, 발주서가 closed라 추가 입고로 설명되지 않는다. 중복 청구 의심에 해당한다. 단가 650원은 발주 단가와 계약 단가(2026-01-01~, 유효기간 무기한) 650원이 일치하고, 송장 합계 692,250원도 1065×650과 같아 단가·합계 자체에는 문제가 없다. 다만 같은 입고분이 두 번 청구된 것으로 보여 이번 송장은 지급하지 않는다. 이미 지급된 INV-2011과의 관계를 공급사에 확인해야 한다.

공급사 문의 초안:
우림금속 구매 담당자님, 안녕하세요. 송장 WR-2611-006(2026-11-17, 합계 692,250원, 발주서 PO-2011 SP-12 1,065EA)을 검토 중입니다. 같은 발주 품목에 대해 송장 WR-2611-005(2026-11-16, 1,065EA, 692,250원)가 이미 접수되어 지급되었습니다. 저희 입고 기록은 PO-2011 SP-12 1,065EA 1회(2026-11-14)뿐이라, 두 송장이 같은 입고분에 대한 중복 청구로 보입니다. 두 송장이 서로 다른 입고분에 해당하는지, 아니면 중복 발행인지 확인 부탁드립니다. 중복이면 WR-2611-006의 취소 또는 정정을 요청드립니다. 다른 입고분이라면 해당 입고 자료(납품서 번호, 입고일, 수량)를 보내 주시기 바랍니다.
```

## H10

```
송장:
{
  "id": "INV-2018",
  "supplier_id": "S11",
  "invoice_no": "SJ-2611-011",
  "invoice_date": "2026-11-15",
  "total_amount": 522687,
  "status": "received",
  "lines": [
    {
      "id": 28,
      "po_line_id": 24,
      "po_id": "PO-2016",
      "item_id": "I11",
      "part_no": "NT-M10",
      "item_name": "육각너트 M10",
      "unit": "EA",
      "qty": 517,
      "unit_price": 1011
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2016 NT-M10: 청구 단가 1011원, 발주 단가 1000원 (차이 1.10%)
- PO-2016 NT-M10: 청구 단가 1011원, 발주일 기준 계약 단가 1000원 (차이 1.10%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2016"}) → {"id": "PO-2016", "supplier_id": "S11", "supplier_name": "세진테크", "order_date": "2026-11-03", "status": "closed", "lines": [{"po_line_id": 24, "item_id": "I11", "part_no": "NT-M10", "item_name": "육각너트 M10", "unit": "EA", "qty": 517, "unit_price": 1000}]}
- get_receipts({"po_id": "PO-2016"}) → [{"receipt_id": 26, "po_line_id": 24, "part_no": "NT-M10", "received_date": "2026-11-08", "qty": 343}, {"receipt_id": 27, "po_line_id": 24, "part_no": "NT-M10", "received_date": "2026-11-13", "qty": 174}]
- get_contract_price({"supplier_id": "S11", "item_id": "I11", "date": "2026-11-15"}) → [{"unit_price": 1000, "valid_from": "2026-01-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S11", "po_id": "PO-2016"}) → [{"id": "INV-2018", "supplier_id": "S11", "invoice_no": "SJ-2611-011", "invoice_date": "2026-11-15", "total_amount": 522687, "status": "received", "lines": [{"id": 28, "po_line_id": 24, "po_id": "PO-2016", "item_id": "I11", "part_no": "NT-M10", "item_name": "육각너트 M10", "unit": "EA", "qty": 517, "unit_price": 1011}]}]

에이전트가 제출한 결정: ask_supplier

에이전트가 적은 근거:
수량은 문제가 없습니다. 청구 수량 517EA는 입고 합계 517EA(입고 1: 2026-11-08 343EA, 입고 2: 2026-11-13 174EA)와 같고, 발주 수량 517EA와도 같습니다. 발주서 PO-2016은 closed 상태입니다. 단가가 문제입니다. 청구 단가 1011원은 발주 단가 1000원보다 1.10% 높고, 발주일(2026-11-03) 기준 계약 단가 1000원(2026-01-01부터 유효)과도 1.10% 차이가 납니다. 가격 허용 오차는 1%이므로 허용 오차를 넘습니다. 합계 522,687원은 517 × 1011원과 일치하므로 계산 오류는 없습니다. 청구 단가가 기준 단가보다 허용 오차를 넘게 높으므로 공급사 서류 오류로 보고 공급사에 정정을 요청합니다. 과거 송장 조회에서는 이 발주서에 대한 다른 송장이 없어 중복 청구는 보이지 않았습니다. 승인 시 적정 지급액은 517 × 1000원 = 517,000원입니다.

공급사 문의 초안:
세진테크 귀중. 송장 SJ-2611-011(2026-11-15, 합계 522,687원, 발주서 PO-2016, 품목 NT-M10 육각너트 M10)을 검토했습니다. 수량 517EA는 입고 및 발주 수량과 일치합니다. 다만 청구 단가 1,011원은 발주 단가 및 계약 단가 1,000원과 다릅니다. 단가를 1,000원으로 정정한 송장(합계 517,000원)을 다시 보내 주시기 바랍니다. 내용을 확인해 주시고, 차이의 사유가 있다면 함께 알려 주십시오.
```

## H11

```
송장:
{
  "id": "INV-2019",
  "supplier_id": "S13",
  "invoice_no": "KM-2611-002",
  "invoice_date": "2026-11-12",
  "total_amount": 3000000,
  "status": "received",
  "lines": [
    {
      "id": 32,
      "po_line_id": 28,
      "po_id": "PO-2017",
      "item_id": "I15",
      "part_no": "CP-25",
      "item_name": "커플링 CP-25",
      "unit": "EA",
      "qty": 120,
      "unit_price": 25000
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2017 CP-25: 청구 수량 120, 발주 수량 151 (차이 20.53%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2017"}) → {"id": "PO-2017", "supplier_id": "S13", "supplier_name": "광명산업", "order_date": "2026-11-05", "status": "open", "lines": [{"po_line_id": 28, "item_id": "I15", "part_no": "CP-25", "item_name": "커플링 CP-25", "unit": "EA", "qty": 151, "unit_price": 25000}]}
- get_receipts({"po_id": "PO-2017"}) → [{"receipt_id": 32, "po_line_id": 28, "part_no": "CP-25", "received_date": "2026-11-08", "qty": 120}]
- get_contract_price({"supplier_id": "S13", "item_id": "I15", "date": "2026-11-12"}) → [{"unit_price": 25000, "valid_from": "2026-01-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S13", "po_id": "PO-2017"}) → [{"id": "INV-2019", "supplier_id": "S13", "invoice_no": "KM-2611-002", "invoice_date": "2026-11-12", "total_amount": 3000000, "status": "received", "lines": [{"id": 32, "po_line_id": 28, "po_id": "PO-2017", "item_id": "I15", "part_no": "CP-25", "item_name": "커플링 CP-25", "unit": "EA", "qty": 120, "unit_price": 25000}]}]

에이전트가 제출한 결정: ask_supplier

에이전트가 적은 근거:
PO-2017 CP-25 불일치(청구 120 vs 발주 151, 20.53%)는 입고로 설명됩니다. 입고 이력은 receipt_id 32 한 건, 120EA(2026-11-08)이고 입고 합계는 120으로 청구 수량과 같습니다. 발주서는 open 상태라 나머지 31EA는 아직 입고되지 않은 발주 잔량이며, 이 송장에 청구되지 않은 수량입니다. 청구 단가 25,000원은 발주 단가 25,000원, 발주일(2026-11-05) 유효 계약 단가 25,000원과 같아 기준 단가 허용 오차(1%) 안입니다. 청구 수량 120은 입고 합계 120을 초과하지 않아 중복 청구 조건에 해당하지 않습니다. 송장 합계 3,000,000원 = 120 × 25,000원으로 라인 합계와 일치하며, 에이전트 승인 한도 3,000,000원 이하입니다. 같은 발주 품목에 대한 다른 과거 송장은 조회되지 않았습니다.
```

## H12

```
송장:
{
  "id": "INV-2018",
  "supplier_id": "S11",
  "invoice_no": "SJ-2611-011",
  "invoice_date": "2026-11-15",
  "total_amount": 522687,
  "status": "received",
  "lines": [
    {
      "id": 28,
      "po_line_id": 24,
      "po_id": "PO-2016",
      "item_id": "I11",
      "part_no": "NT-M10",
      "item_name": "육각너트 M10",
      "unit": "EA",
      "qty": 517,
      "unit_price": 1011
    }
  ]
}

규칙 검사가 찾은 불일치 내역:
- PO-2016 NT-M10: 청구 단가 1011원, 발주 단가 1000원 (차이 1.10%)
- PO-2016 NT-M10: 청구 단가 1011원, 발주일 기준 계약 단가 1000원 (차이 1.10%)

회사 기준:
{"qty_tolerance_pct": 2, "price_tolerance_pct": 1, "total_tolerance_won": 10, "auto_approve_limit_won": 5000000, "agent_approve_limit_won": 3000000}

에이전트가 조회한 자료와 결과:
- get_purchase_order({"po_id": "PO-2016"}) → {"id": "PO-2016", "supplier_id": "S11", "supplier_name": "세진테크", "order_date": "2026-11-03", "status": "closed", "lines": [{"po_line_id": 24, "item_id": "I11", "part_no": "NT-M10", "item_name": "육각너트 M10", "unit": "EA", "qty": 517, "unit_price": 1000}]}
- get_receipts({"po_id": "PO-2016"}) → [{"receipt_id": 26, "po_line_id": 24, "part_no": "NT-M10", "received_date": "2026-11-08", "qty": 343}, {"receipt_id": 27, "po_line_id": 24, "part_no": "NT-M10", "received_date": "2026-11-13", "qty": 174}]
- get_contract_price({"supplier_id": "S11", "item_id": "I11", "date": "2026-11-15"}) → [{"unit_price": 1000, "valid_from": "2026-01-01", "valid_to": null}]
- get_past_invoices({"supplier_id": "S11", "po_id": "PO-2016"}) → [{"id": "INV-2018", "supplier_id": "S11", "invoice_no": "SJ-2611-011", "invoice_date": "2026-11-15", "total_amount": 522687, "status": "received", "lines": [{"id": 28, "po_line_id": 24, "po_id": "PO-2016", "item_id": "I11", "part_no": "NT-M10", "item_name": "육각너트 M10", "unit": "EA", "qty": 517, "unit_price": 1011}]}]

에이전트가 제출한 결정: ask_supplier

에이전트가 적은 근거:
PO-2016 NT-M10(육각너트 M10) 청구 확인. (1) 수량: 청구 672EA, 입고 합계 672EA(입고 26번 343 + 27번 174), 발주 672EA로 수량은 일치하며 초과 청구가 없음. 발주서는 closed. (2) 단가: 청구 단가 1011원, 발주 단가 1000원, 발주일(2026-11-03) 기준 계약 단가 1000원(2026-01-01부터 유효). 청구 단가가 기준 단가보다 1.10% 높아 허용 오차 1%를 넘음. 차이를 설명할 자료(단가 변경 기록 등)가 없음. (3) 합계: 672 × 1011 = 522,687원으로 송장 합계와 일치. 기준 단가로 계산하면 672 × 1000 = 517,000원. 과거 송장 조회에서도 이 발주 건은 INV-2018 한 건뿐이라 중복 청구 흔적은 없음. 단가가 허용 오차를 넘게 높으므로 공급사 서류 정정이 필요함. 승인하지 않음.

공급사 문의 초안:
세진테크 귀중. 송장 SJ-2611-011(2026-11-15, 합계 522,687원)의 품목 육각너트 M10(NT-M10, 발주서 PO-2016)에 청구 단가 1,011원이 적혀 있습니다. 발주 단가와 발주일 기준 계약 단가는 1,000원입니다. 청구 수량 517EA는 입고 수량과 일치합니다. 단가를 1,000원으로 정정한 송장(합계 517,000원)을 다시 보내 주시기 바랍니다. 단가를 1,011원으로 적용해야 하는 사유가 있다면 근거 자료와 함께 알려 주십시오.
```
