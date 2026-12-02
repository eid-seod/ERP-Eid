"""Minimal inventory movement service used by posted sales invoices."""
from datetime import datetime, timezone
import sqlite3


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")


def ensure_inventory_catalog(connection):
    connection.execute(
        """CREATE TABLE IF NOT EXISTS inventory_items (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL UNIQUE,
            item_code VARCHAR(80) NOT NULL UNIQUE,
            item_name VARCHAR(200) NOT NULL,
            description VARCHAR(300) NOT NULL DEFAULT '',
            sale_price NUMERIC(12, 2) NOT NULL DEFAULT 0,
            unit VARCHAR(30) NOT NULL DEFAULT 'unit',
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            created_at DATETIME NOT NULL
        )"""
    )
    connection.execute("CREATE INDEX IF NOT EXISTS ix_inventory_items_name ON inventory_items(item_name)")


def ensure_stock_tables(connection):
    statements = (
        """CREATE TABLE IF NOT EXISTS stock_movements (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL UNIQUE,
            item_code VARCHAR(80) NOT NULL,
            movement_type VARCHAR(20) NOT NULL,
            quantity NUMERIC(12, 2) NOT NULL,
            source_type VARCHAR(40) NOT NULL,
            source_ref_id INTEGER NOT NULL,
            created_at DATETIME NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS ix_stock_movements_item ON stock_movements(item_code)",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_stock_movements_source_item ON stock_movements(source_type, source_ref_id, item_code)",
    )
    for statement in statements:
        connection.execute(statement)


def record_sales_issue(connection, invoice_id, items):
    """Record one outbound movement per coded invoice item, idempotently."""
    coded_items = [(str(item["item_code"]).strip(), item["quantity"]) for item in items if str(item["item_code"]).strip()]
    if not coded_items:
        return []
    ensure_stock_tables(connection)
    movements = []
    for item_code, quantity in coded_items:
        try:
            existing = connection.execute(
                "SELECT id, item_code, movement_type, quantity FROM stock_movements WHERE source_type = 'sales_invoice' AND source_ref_id = ? AND item_code = ?",
                (invoice_id, item_code),
            ).fetchone()
            if existing:
                movements.append(dict(existing))
                continue
            source_id = int(connection.execute("SELECT COALESCE(MAX(source_id), 0) + 1 FROM stock_movements").fetchone()[0])
            row = connection.execute(
                """INSERT INTO stock_movements(source_id, item_code, movement_type, quantity, source_type, source_ref_id, created_at)
                   VALUES (?, ?, 'out', ?, 'sales_invoice', ?, ?) RETURNING id, item_code, movement_type, quantity""",
                (source_id, item_code, str(quantity), invoice_id, _now()),
            ).fetchone()
            movements.append(dict(row))
        except sqlite3.IntegrityError:
            existing = connection.execute(
                "SELECT id, item_code, movement_type, quantity FROM stock_movements WHERE source_type = 'sales_invoice' AND source_ref_id = ? AND item_code = ?",
                (invoice_id, item_code),
            ).fetchone()
            if existing:
                movements.append(dict(existing))
            else:
                raise
    return movements


__all__ = ["ensure_inventory_catalog", "ensure_stock_tables", "record_sales_issue"]
