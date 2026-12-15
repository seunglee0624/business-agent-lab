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
    status       TEXT NOT NULL DEFAULT 'received'   -- received, paid, rejected(담당자가 반려)
);

-- 지급 실행 기록. 송장 한 건은 한 번만 지급된다. 과거 이력(기본 데이터)의 paid 송장은 여기 없다.
-- invoices에 열을 더하지 않은 이유: 조회 도구가 돌려주는 송장 모양이 바뀌면 에이전트가 받는 자료가 달라진다.
CREATE TABLE payments (
    invoice_id TEXT PRIMARY KEY REFERENCES invoices(id),
    paid_date  TEXT NOT NULL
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

-- 아래는 구매–지급 한 바퀴로 넓히면서 더한 테이블이다(2026-12-05). 위 테이블과 조사 에이전트의 도구는 그대로다.

-- 어느 공급사가 어느 품목을 며칠 만에, 최소 몇 개부터 공급하는가. 단가는 contract_prices에 있다.
CREATE TABLE supplier_items (
    supplier_id    TEXT NOT NULL REFERENCES suppliers(id),
    item_id        TEXT NOT NULL REFERENCES items(id),
    lead_time_days INTEGER NOT NULL,
    min_order_qty  INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (supplier_id, item_id)
);

CREATE TABLE stock (
    item_id      TEXT PRIMARY KEY REFERENCES items(id),
    on_hand      INTEGER NOT NULL,      -- 지금 창고에 있는 수량
    safety_stock INTEGER NOT NULL,      -- 재고 + 발주 잔량이 이보다 적으면 구매 요청을 만든다
    reorder_qty  INTEGER NOT NULL       -- 한 번에 요청하는 수량
);

CREATE TABLE purchase_requests (
    id         INTEGER PRIMARY KEY,
    item_id    TEXT NOT NULL REFERENCES items(id),
    qty        INTEGER NOT NULL,
    need_by    TEXT NOT NULL,           -- 이 날까지 입고돼야 한다
    status     TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'ordered', 'escalated', 'cancelled')),
    po_id      TEXT REFERENCES purchase_orders(id),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 구매 요청마다 누가 어떻게 정했는지. 발주 에이전트의 조회 기록도 여기에 남는다.
CREATE TABLE sourcing_decisions (
    id          INTEGER PRIMARY KEY,
    request_id  INTEGER NOT NULL REFERENCES purchase_requests(id),
    decided_by  TEXT NOT NULL CHECK (decided_by IN ('agent', 'human')),
    decision    TEXT NOT NULL CHECK (decision IN ('order', 'escalate', 'cancel')),
    supplier_id TEXT REFERENCES suppliers(id),
    reason      TEXT NOT NULL,
    tool_calls  TEXT,
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
