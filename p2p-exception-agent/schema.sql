-- 구매–지급 과정 DB (SQLite).
-- 금액은 원 단위 정수, 수량도 정수다. 소수 단위가 필요한 품목은 더 작은 단위(g, mm)로 적는다.
PRAGMA foreign_keys = ON;

CREATE TABLE suppliers (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    payment_terms TEXT
);

CREATE TABLE items (
    id      TEXT PRIMARY KEY,
    part_no TEXT NOT NULL UNIQUE,
    name    TEXT NOT NULL,
    unit    TEXT NOT NULL
);

CREATE TABLE contract_prices (
    supplier_id TEXT NOT NULL REFERENCES suppliers(id),
    item_id     TEXT NOT NULL REFERENCES items(id),
    unit_price  INTEGER NOT NULL,
    valid_from  TEXT NOT NULL,          -- YYYY-MM-DD
    valid_to    TEXT,                   -- 비어 있으면 종료일 없음
    PRIMARY KEY (supplier_id, item_id, valid_from)
);

CREATE TABLE purchase_orders (
    id          TEXT PRIMARY KEY,
    supplier_id TEXT NOT NULL REFERENCES suppliers(id),
    order_date  TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open'
);

CREATE TABLE po_lines (
    id         INTEGER PRIMARY KEY,
    po_id      TEXT NOT NULL REFERENCES purchase_orders(id),
    item_id    TEXT NOT NULL REFERENCES items(id),
    qty        INTEGER NOT NULL,
    unit_price INTEGER NOT NULL
);

-- 입고 1회가 1행. 분할 입고는 같은 po_line_id에 여러 행이 생긴다.
CREATE TABLE receipts (
    id            INTEGER PRIMARY KEY,
    po_line_id    INTEGER NOT NULL REFERENCES po_lines(id),
    received_date TEXT NOT NULL,
    qty           INTEGER NOT NULL
);

CREATE TABLE invoices (
    id           TEXT PRIMARY KEY,
    supplier_id  TEXT NOT NULL REFERENCES suppliers(id),
    invoice_no   TEXT NOT NULL,         -- 공급사가 매긴 번호
    invoice_date TEXT NOT NULL,
    total_amount INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'received'
);

-- 송장 한 장이 발주서 여러 건을 묶어 청구할 수 있다(po_line_id로 연결).
CREATE TABLE invoice_lines (
    id         INTEGER PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices(id),
    po_line_id INTEGER NOT NULL REFERENCES po_lines(id),
    qty        INTEGER NOT NULL,
    unit_price INTEGER NOT NULL
);

CREATE TABLE decisions (
    id         INTEGER PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices(id),
    decided_by TEXT NOT NULL CHECK (decided_by IN ('rule', 'agent', 'human')),
    -- reject(반려)는 담당자만 고를 수 있다. 에이전트의 결정값은 agent.DECISIONS 네 가지뿐이다.
    decision   TEXT NOT NULL CHECK (decision IN ('approve', 'hold', 'ask_supplier', 'escalate', 'reject')),
    reason     TEXT NOT NULL,
    supplier_message TEXT,              -- 공급사 문의 초안(ask_supplier일 때)
    tool_calls TEXT,                    -- 에이전트가 조회한 기록(JSON)
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
