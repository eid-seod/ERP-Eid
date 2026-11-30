"""Explicitly copy platform clients/invoices into one company SQLite file.

This command is intentionally opt-in. Without --execute it only validates and
prints counts. With --execute it creates a backup before changing the target,
never deletes source rows, and records an idempotency marker in the company DB.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "accounting-software"))

from companies.company_migrations import upgrade  # noqa: E402

MIGRATION_NAME = "platform-clients-invoices-v1"
REQUIRED_SOURCE_TABLES = {"clients", "invoices", "invoice_items", "invoice_audit_trail"}


def _connect(path: Path):
    if not path.is_file():
        raise RuntimeError(f"Database file not found: {path}")
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _source_fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _validate_source(connection):
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    missing = REQUIRED_SOURCE_TABLES - tables
    if missing:
        raise RuntimeError("Source database is missing required tables: " + ", ".join(sorted(missing)))
    for table, columns in {
        "clients": {"id", "name", "email", "phone", "address", "created_at"},
        "invoices": {"id", "invoice_number", "client_id", "user_id", "issue_date", "due_date", "status", "currency", "tax_rate", "tds_enabled", "tds_type", "tds_rate", "notes", "created_at", "updated_at"},
        "invoice_items": {"id", "invoice_id", "item_code", "item_name", "description", "quantity", "unit_price", "discount", "tax_rate"},
        "invoice_audit_trail": {"id", "invoice_id", "user_id", "action", "field_name", "previous_value", "new_value", "changed_at"},
    }.items():
        actual = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        missing_columns = columns - actual
        if missing_columns:
            raise RuntimeError(f"Source table {table} is missing: {', '.join(sorted(missing_columns))}")


def _validate_company_registry(platform: Path, company_id: int, company_path: Path):
    with _connect(platform) as connection:
        row = connection.execute(
            "SELECT db_filename, status FROM companies WHERE id = ?", (company_id,)
        ).fetchone()
        if row is None:
            raise RuntimeError("Company registry entry was not found.")
        if row["status"] != "active":
            raise RuntimeError("Only an active company can receive migrated data.")
        if Path(row["db_filename"]).name != company_path.name:
            raise RuntimeError("The target file does not match the registered company file.")


def _counts(connection):
    return {
        table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("clients", "invoices", "invoice_items", "invoice_audit_trail")
    }


def _backup(path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = backup_dir / f"{path.stem}.before-{MIGRATION_NAME}-{stamp}{path.suffix}"
    shutil.copy2(path, destination)
    # Windows rejects fsync on a read-only descriptor.
    with destination.open("r+b") as handle:
        os.fsync(handle.fileno())
    return destination


def _copy_data(source, target, fingerprint):
    existing_marker = target.execute(
        "SELECT 1 FROM company_data_migrations WHERE name = ?", (MIGRATION_NAME,)
    ).fetchone()
    if existing_marker:
        if existing_marker[0] == 1:
            return False
        raise RuntimeError("Migration marker is malformed.")
    counts = _counts(target)
    if any(counts.values()):
        raise RuntimeError("Target company database already contains business data; refusing to merge.")

    client_ids = {}
    for row in source.execute("SELECT id, name, email, phone, address, created_at FROM clients ORDER BY id"):
        cursor = target.execute(
            "INSERT INTO clients(source_id, name, email, phone, address, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (row["id"], row["name"], row["email"], row["phone"], row["address"], row["created_at"]),
        )
        client_ids[row["id"]] = cursor.lastrowid

    invoice_ids = {}
    for row in source.execute("SELECT id, invoice_number, client_id, user_id, issue_date, due_date, status, currency, tax_rate, tds_enabled, tds_type, tds_rate, notes, created_at, updated_at FROM invoices ORDER BY id"):
        if row["client_id"] not in client_ids:
            raise RuntimeError(f"Invoice {row['id']} references a missing client.")
        cursor = target.execute(
            """INSERT INTO invoices(source_id, invoice_number, client_id, source_user_id, issue_date, due_date,
               status, currency, tax_rate, tds_enabled, tds_type, tds_rate, notes, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (row["id"], row["invoice_number"], client_ids[row["client_id"]], row["user_id"], row["issue_date"], row["due_date"], row["status"], row["currency"], row["tax_rate"], row["tds_enabled"], row["tds_type"], row["tds_rate"], row["notes"], row["created_at"], row["updated_at"]),
        )
        invoice_ids[row["id"]] = cursor.lastrowid

    for row in source.execute("SELECT id, invoice_id, item_code, item_name, description, quantity, unit_price, discount, tax_rate FROM invoice_items ORDER BY id"):
        if row["invoice_id"] not in invoice_ids:
            raise RuntimeError(f"Invoice item {row['id']} references a missing invoice.")
        target.execute(
            """INSERT INTO invoice_items(source_id, invoice_id, item_code, item_name, description,
               quantity, unit_price, discount, tax_rate) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (row["id"], invoice_ids[row["invoice_id"]], row["item_code"], row["item_name"], row["description"], row["quantity"], row["unit_price"], row["discount"], row["tax_rate"]),
        )

    for row in source.execute("SELECT id, invoice_id, user_id, action, field_name, previous_value, new_value, changed_at FROM invoice_audit_trail ORDER BY id"):
        if row["invoice_id"] not in invoice_ids:
            raise RuntimeError(f"Audit row {row['id']} references a missing invoice.")
        target.execute(
            """INSERT INTO invoice_audit_trail(source_id, invoice_id, source_user_id, action, field_name,
               previous_value, new_value, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (row["id"], invoice_ids[row["invoice_id"]], row["user_id"], row["action"], row["field_name"], row["previous_value"], row["new_value"], row["changed_at"]),
        )

    target.execute(
        "INSERT INTO company_data_migrations(name, source_database_fingerprint, applied_at) VALUES (?, ?, ?)",
        (MIGRATION_NAME, fingerprint, datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")),
    )
    return True


def main():
    parser = argparse.ArgumentParser(description="Explicitly migrate clients and invoices into a company SQLite database.")
    parser.add_argument("--platform-db", required=True, type=Path)
    parser.add_argument("--company-id", required=True, type=int)
    parser.add_argument("--company-db", required=True, type=Path)
    parser.add_argument("--backup-dir", required=True, type=Path)
    parser.add_argument("--execute", action="store_true", help="Create a backup and write the target; default is validation only.")
    args = parser.parse_args()
    platform = args.platform_db.expanduser().resolve()
    company = args.company_db.expanduser().resolve()
    backup_dir = args.backup_dir.expanduser().resolve()
    _validate_company_registry(platform, args.company_id, company)
    fingerprint = _source_fingerprint(platform)
    with _connect(platform) as source:
        _validate_source(source)
        source_counts = _counts(source)
        if not args.execute:
            print(f"Validation passed. Source counts: {source_counts}. No files were changed.")
            return
        backup = _backup(company, backup_dir)
        try:
            with sqlite3.connect(company) as target:
                target.execute("PRAGMA foreign_keys=ON")
                target.execute("BEGIN IMMEDIATE")
                upgrade(target)
                migrated = _copy_data(source, target, fingerprint)
                target.commit()
        except Exception:
            print(f"Migration failed. Backup preserved at: {backup}", file=sys.stderr)
            raise
    if migrated:
        print(f"Migration completed. Source was preserved. Backup: {backup}")
    else:
        print("Migration was already recorded; no data was copied.")


if __name__ == "__main__":
    main()
