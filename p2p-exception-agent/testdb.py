"""점검용 임시 DB. 여기 행들은 코드 동작만 확인하는 임시 데이터다. 개발·평가용 시나리오가 아니다."""
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path

import tools

HERE = Path(__file__).resolve().parent

ROWS = """
INSERT INTO suppliers VALUES ('S1', '테스트공급사', NULL), ('S2', '다른공급사', NULL);
INSERT INTO items VALUES ('I1', 'P-001', '볼트', 'EA');
INSERT INTO contract_prices VALUES ('S1', 'I1', 100, '2026-01-01', '2026-06-30'), ('S1', 'I1', 110, '2026-07-01', NULL);
INSERT INTO purchase_orders VALUES ('PO1', 'S1', '2026-07-02', 'open'), ('PO2', 'S1', '2026-07-03', 'open');
INSERT INTO po_lines VALUES (1, 'PO1', 'I1', 100, 110), (2, 'PO2', 'I1', 50, 110);
INSERT INTO receipts VALUES (1, 1, '2026-07-10', 60), (2, 1, '2026-07-05', 40);
INSERT INTO invoices VALUES ('INV1', 'S1', 'A-1', '2026-07-12', 16500, 'received'), ('INV2', 'S1', 'A-2', '2026-07-20', 5500, 'received');
INSERT INTO invoice_lines VALUES (1, 'INV1', 1, 100, 110), (2, 'INV1', 2, 50, 110), (3, 'INV2', 2, 50, 110);
"""


@contextmanager
def temp_db():
    """schema.sql과 ROWS로 임시 DB를 만들고, 그동안 tools.DB_PATH가 그 파일을 가리키게 한다."""
    original = tools.DB_PATH
    with tempfile.TemporaryDirectory() as folder:
        tools.DB_PATH = Path(folder) / "test.db"
        db = sqlite3.connect(tools.DB_PATH)
        db.executescript((HERE / "schema.sql").read_text(encoding="utf-8") + ROWS)
        db.close()
        try:
            yield
        finally:
            tools.DB_PATH = original
