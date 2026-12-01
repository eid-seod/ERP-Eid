"""Accounting module domain models and chart validation.

This layer is deliberately independent from SQLite persistence.  It gives the
journal, ledger, and trial-balance services one stable account contract while
company databases remain isolated and existing schemas remain compatible.
"""
from dataclasses import dataclass
from decimal import Decimal

from .chart_config import build_chart


@dataclass(frozen=True)
class Account:
    code: str
    parent_code: str | None
    name_ar: str
    name_en: str
    kind: str
    normal_balance: str
    is_postable: bool
    is_system: bool
    pack: str
    pack_version: str
    description: str
    opening_balance: Decimal = Decimal("0")

    @classmethod
    def from_chart_row(cls, row):
        return cls(
            code=row["code"], parent_code=row.get("parent_code"),
            name_ar=row["name_ar"], name_en=row["name_en"],
            kind=row["kind"], normal_balance=row["normal_balance"],
            is_postable=bool(row["is_postable"]), is_system=bool(row["is_system"]),
            pack=row["pack"], pack_version=row["pack_version"],
            description=row.get("description", ""),
        )

    def to_dict(self):
        return {
            "code": self.code,
            "parent_code": self.parent_code,
            "name_ar": self.name_ar,
            "name_en": self.name_en,
            "kind": self.kind,
            "normal_balance": self.normal_balance,
            "is_postable": self.is_postable,
            "is_system": self.is_system,
            "pack": self.pack,
            "pack_version": self.pack_version,
            "description": self.description,
            "opening_balance": float(self.opening_balance),
        }


def validate_accounts(accounts):
    """Validate account identity and hierarchy before journal work uses it."""
    codes = [account.code for account in accounts]
    if len(codes) != len(set(codes)):
        raise ValueError("Account codes must be unique.")
    known = set(codes)
    parents = {account.parent_code for account in accounts if account.parent_code}
    for account in accounts:
        if account.parent_code:
            if account.parent_code not in known:
                raise ValueError(f"Parent account {account.parent_code} does not exist.")
        if account.is_postable and account.code in parents:
            raise ValueError("A postable account cannot be a parent account.")
    return accounts


def accounts_for_company(company_type, legal_form):
    """Compose and validate the domain account model for one company profile."""
    accounts = [Account.from_chart_row(row) for row in build_chart(company_type, legal_form)]
    return validate_accounts(accounts)


__all__ = ["Account", "accounts_for_company", "validate_accounts"]
