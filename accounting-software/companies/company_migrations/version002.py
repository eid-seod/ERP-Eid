"""Additive company-owned client and invoice data tables.

The tables retain source IDs so an explicit migration can be audited and retried
without changing the source platform database.  This additive preparation keeps
the current company schema version until application routes are cut over.
"""
from datetime import datetime, timezone

VERSION = 2


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")


DDL = (
    """CREATE TABLE IF NOT EXISTS clients (
        id INTEGER PRIMARY KEY,
        source_id INTEGER NOT NULL UNIQUE,
        name VARCHAR(160) NOT NULL,
        email VARCHAR(255) NOT NULL DEFAULT '',
        phone VARCHAR(40) NOT NULL DEFAULT '',
        address VARCHAR(500) NOT NULL DEFAULT '',
        created_at DATETIME NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS invoices (
        id INTEGER PRIMARY KEY,
        source_id INTEGER NOT NULL UNIQUE,
        invoice_number VARCHAR(40) NOT NULL UNIQUE,
        client_id INTEGER NOT NULL REFERENCES clients(id) ON DELETE RESTRICT,
        source_user_id INTEGER NOT NULL,
        issue_date DATE NOT NULL,
        due_date DATE,
        status VARCHAR(20) NOT NULL,
        currency VARCHAR(3) NOT NULL,
        tax_rate NUMERIC(5, 2) NOT NULL DEFAULT 0,
        tds_enabled INTEGER NOT NULL DEFAULT 0,
        tds_type VARCHAR(10) NOT NULL DEFAULT 'percent',
        tds_rate NUMERIC(12, 2) NOT NULL DEFAULT 0,
        notes TEXT NOT NULL DEFAULT '',
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS invoice_items (
        id INTEGER PRIMARY KEY,
        source_id INTEGER NOT NULL UNIQUE,
        invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
        item_code VARCHAR(80) NOT NULL DEFAULT '',
        item_name VARCHAR(200) NOT NULL DEFAULT '',
        description VARCHAR(300) NOT NULL,
        quantity NUMERIC(12, 2) NOT NULL,
        unit_price NUMERIC(12, 2) NOT NULL,
        discount NUMERIC(12, 2) NOT NULL DEFAULT 0,
        tax_rate NUMERIC(5, 2) NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS invoice_audit_trail (
        id INTEGER PRIMARY KEY,
        source_id INTEGER NOT NULL UNIQUE,
        invoice_id INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
        source_user_id INTEGER NOT NULL,
        action VARCHAR(30) NOT NULL,
        field_name VARCHAR(120) NOT NULL,
        previous_value TEXT NOT NULL DEFAULT '',
        new_value TEXT NOT NULL DEFAULT '',
        changed_at DATETIME NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS company_data_migrations (
        name VARCHAR(120) PRIMARY KEY,
        source_database_fingerprint VARCHAR(128) NOT NULL,
        applied_at DATETIME NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_company_invoices_client_id ON invoices(client_id)",
    "CREATE INDEX IF NOT EXISTS ix_company_invoice_items_invoice_id ON invoice_items(invoice_id)",
    "CREATE INDEX IF NOT EXISTS ix_company_invoice_audit_invoice_id ON invoice_audit_trail(invoice_id)",
)


def upgrade(connection):
    for statement in DDL:
        connection.execute(statement)
    # Do not bump schema_meta during the preparation phase. Existing v1 company
    # workspaces must remain readable until the route cutover is deployed.


__all__ = ["VERSION", "upgrade"]
