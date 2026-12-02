"""Journal entry and general-ledger services for one company database."""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import sqlite3

from .accounting import accounts_for_company


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")


def ensure_accounting_tables(connection):
    """Create additive accounting tables for new and pre-existing company DBs."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS journal_entries (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL UNIQUE,
            entry_number VARCHAR(40) NOT NULL UNIQUE,
            entry_date DATE NOT NULL,
            description VARCHAR(500) NOT NULL DEFAULT '',
            status VARCHAR(20) NOT NULL DEFAULT 'posted',
            source_user_id INTEGER NOT NULL,
            source_type VARCHAR(40),
            source_ref_id INTEGER,
            created_at DATETIME NOT NULL,
            posted_at DATETIME
        );
        CREATE TABLE IF NOT EXISTS journal_lines (
            id INTEGER PRIMARY KEY,
            source_id INTEGER NOT NULL UNIQUE,
            journal_entry_id INTEGER NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
            account_code VARCHAR(40) NOT NULL,
            description VARCHAR(300) NOT NULL DEFAULT '',
            debit NUMERIC(14, 2) NOT NULL DEFAULT 0,
            credit NUMERIC(14, 2) NOT NULL DEFAULT 0,
            CHECK (debit >= 0 AND credit >= 0),
            CHECK ((debit = 0 AND credit > 0) OR (credit = 0 AND debit > 0))
        );
        CREATE INDEX IF NOT EXISTS ix_journal_entries_date ON journal_entries(entry_date);
        CREATE INDEX IF NOT EXISTS ix_journal_entries_status ON journal_entries(status);
        CREATE INDEX IF NOT EXISTS ix_journal_lines_entry ON journal_lines(journal_entry_id);
        CREATE INDEX IF NOT EXISTS ix_journal_lines_account ON journal_lines(account_code);
        """
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(journal_entries)").fetchall()}
    if "source_type" not in columns:
        connection.execute("ALTER TABLE journal_entries ADD COLUMN source_type VARCHAR(40)")
    if "source_ref_id" not in columns:
        connection.execute("ALTER TABLE journal_entries ADD COLUMN source_ref_id INTEGER")
    connection.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_journal_entries_source ON journal_entries(source_type, source_ref_id) WHERE source_type IS NOT NULL")


def _amount(value, field):
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{field} must be a valid amount.")
    if amount < 0:
        raise ValueError(f"{field} cannot be negative.")
    return amount


def _clean_lines(lines, accounts_by_code):
    if not isinstance(lines, list) or len(lines) < 2:
        raise ValueError("A journal entry requires at least two lines.")
    cleaned = []
    debit_total = Decimal("0")
    credit_total = Decimal("0")
    for index, line in enumerate(lines, start=1):
        if not isinstance(line, dict):
            raise ValueError(f"Journal line {index} is invalid.")
        code = str(line.get("account_code", "")).strip()
        account = accounts_by_code.get(code)
        if not account:
            raise ValueError(f"Journal line {index} uses an unknown account.")
        if not account.is_postable:
            raise ValueError(f"Account {code} cannot receive journal entries.")
        debit = _amount(line.get("debit", 0), f"Journal line {index} debit")
        credit = _amount(line.get("credit", 0), f"Journal line {index} credit")
        if (debit == 0) == (credit == 0):
            raise ValueError(f"Journal line {index} must contain either debit or credit.")
        debit_total += debit
        credit_total += credit
        cleaned.append((code, str(line.get("description", "")).strip(), debit, credit))
    if debit_total != credit_total or debit_total == 0:
        raise ValueError("Journal entry must be balanced and greater than zero.")
    return cleaned, debit_total


def _next_entry_number(connection, entry_date):
    prefix = f"JE-{entry_date.strftime('%Y%m')}"
    row = connection.execute(
        "SELECT COALESCE(MAX(CAST(substr(entry_number, 11) AS INTEGER)), 0) FROM journal_entries WHERE entry_number LIKE ?",
        (f"{prefix}-%",),
    ).fetchone()
    return f"{prefix}-{int(row[0] or 0) + 1:04d}"


def create_journal_entry(connection, company_type, legal_form, source_user_id, payload):
    ensure_accounting_tables(connection)
    if not isinstance(payload, dict):
        raise ValueError("Journal entry payload is invalid.")
    try:
        entry_date = date.fromisoformat(str(payload.get("entry_date", "")))
    except (TypeError, ValueError):
        raise ValueError("A valid journal entry date is required.")
    status = str(payload.get("status", "posted")).lower()
    if status not in {"draft", "posted"}:
        raise ValueError("Journal entry status is invalid.")
    accounts = {account.code: account for account in accounts_for_company(company_type, legal_form)}
    lines, total = _clean_lines(payload.get("lines"), accounts)
    source_type = str(payload.get("source_type", "")).strip() or None
    source_ref_id = payload.get("source_ref_id")
    if source_type and source_ref_id is not None:
        existing = connection.execute(
            "SELECT id, entry_number, entry_date, description, status FROM journal_entries WHERE source_type = ? AND source_ref_id = ?",
            (source_type, int(source_ref_id)),
        ).fetchone()
        if existing:
            existing_lines = connection.execute(
                "SELECT account_code, description, debit, credit FROM journal_lines WHERE journal_entry_id = ? ORDER BY id",
                (existing["id"],),
            ).fetchall()
            return {"id": existing["id"], "entry_number": existing["entry_number"], "entry_date": existing["entry_date"],
                    "description": existing["description"], "status": existing["status"], "total": float(total),
                    "lines": [dict(row) for row in existing_lines], "already_exists": True}
    now = _now()
    entry_number = _next_entry_number(connection, entry_date)
    entry = connection.execute(
        """INSERT INTO journal_entries(source_id, entry_number, entry_date, description, status, source_user_id, source_type, source_ref_id, created_at, posted_at)
           VALUES ((SELECT COALESCE(MAX(source_id), 0) + 1 FROM journal_entries), ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id, entry_number, entry_date, description, status""",
        (entry_number, entry_date.isoformat(), str(payload.get("description", "")).strip(), status, source_user_id, source_type, int(source_ref_id) if source_ref_id is not None else None, now, now if status == "posted" else None),
    ).fetchone()
    for code, description, debit, credit in lines:
        connection.execute(
            """INSERT INTO journal_lines(source_id, journal_entry_id, account_code, description, debit, credit)
               VALUES ((SELECT COALESCE(MAX(source_id), 0) + 1 FROM journal_lines), ?, ?, ?, ?, ?)""",
            (entry["id"], code, description, str(debit), str(credit)),
        )
    return {
        "id": entry["id"], "entry_number": entry["entry_number"], "entry_date": entry["entry_date"],
        "description": entry["description"], "status": entry["status"], "total": float(total),
        "lines": [dict(row) for row in connection.execute("SELECT account_code, description, debit, credit FROM journal_lines WHERE journal_entry_id = ? ORDER BY id", (entry["id"],))],
    }


def ledger(connection, account_code=None, date_from=None, date_to=None):
    try:
        rows = connection.execute(
            """SELECT e.entry_number, e.entry_date, e.description AS entry_description,
                      l.account_code, l.description, l.debit, l.credit
                 FROM journal_entries e JOIN journal_lines l ON l.journal_entry_id = e.id
                WHERE e.status = 'posted'
                  AND (? IS NULL OR l.account_code = ?)
                  AND (? IS NULL OR e.entry_date >= ?)
                  AND (? IS NULL OR e.entry_date <= ?)
                ORDER BY e.entry_date, e.id, l.id""",
            (account_code, account_code, date_from, date_from, date_to, date_to),
        ).fetchall()
    except sqlite3.OperationalError as error:
        if "no such table" in str(error).lower():
            return []
        raise
    running_by_account = {}
    result = []
    for row in rows:
        debit = Decimal(str(row["debit"] or 0))
        credit = Decimal(str(row["credit"] or 0))
        code = row["account_code"]
        running_by_account[code] = running_by_account.get(code, Decimal("0")) + debit - credit
        result.append({**dict(row), "debit": float(debit), "credit": float(credit), "running_balance": float(running_by_account[code])})
    return result


def trial_balance(connection, company_type, legal_form, date_from=None, date_to=None):
    """Return one trial-balance row per postable account."""
    accounts = [account for account in accounts_for_company(company_type, legal_form) if account.is_postable]
    totals = {}
    try:
        rows = connection.execute(
            """SELECT l.account_code, SUM(l.debit) AS debit_total, SUM(l.credit) AS credit_total
                 FROM journal_entries e JOIN journal_lines l ON l.journal_entry_id = e.id
                WHERE e.status = 'posted'
                  AND (? IS NULL OR e.entry_date >= ?)
                  AND (? IS NULL OR e.entry_date <= ?)
                GROUP BY l.account_code""",
            (date_from, date_from, date_to, date_to),
        ).fetchall()
        totals = {row["account_code"]: (Decimal(str(row["debit_total"] or 0)), Decimal(str(row["credit_total"] or 0))) for row in rows}
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error).lower():
            raise
    result = []
    for account in accounts:
        debit, credit = totals.get(account.code, (Decimal("0"), Decimal("0")))
        net = debit - credit
        result.append({
            "account_code": account.code, "name_ar": account.name_ar, "name_en": account.name_en,
            "kind": account.kind, "debit_total": float(debit), "credit_total": float(credit),
            "balance_debit": float(max(net, Decimal("0"))), "balance_credit": float(max(-net, Decimal("0"))),
        })
    return result


__all__ = ["ensure_accounting_tables", "create_journal_entry", "ledger", "trial_balance"]
