"""Configuration for the single industrial company deployment."""
import os
from pathlib import Path

from branding import COMPANY_NAME, OWNER_EMAIL

COUNTRY = "Egypt"
SCHEMA_VERSION = 2
SINGLE_COMPANY_MODE = os.environ.get("SINGLE_COMPANY_MODE", "1") == "1"
SINGLE_COMPANY_NAME = os.environ.get("COMPANY_NAME", COMPANY_NAME)
SINGLE_USER_EMAIL = (
    os.environ.get("OWNER_EMAIL", OWNER_EMAIL) if SINGLE_COMPANY_MODE
    else "admin@example.com"
).strip().lower()
SINGLE_USER_NAME = os.environ.get("OWNER_NAME", "Eid Saeed Mahmoud").strip()
COMPANY_TYPES = ("industrial", "contracting", "trading")
SINGLE_COMPANY_TYPE = "industrial"
COMPANY_TYPE_LABELS = {
    "industrial": "صناعية",
    "contracting": "مقاولات",
    "trading": "تجارية",
}
LEGAL_FORMS = ("sole_proprietorship", "joint_stock")
LEGAL_FORM_LABELS = {
    "sole_proprietorship": "منشأة فردية",
    "joint_stock": "شركة مساهمة",
}
CURRENCIES = ("EGP", "USD", "EUR", "SAR", "AED")
# Alias retained as a convenient, explicit public contract.
ALLOWED_CURRENCIES = CURRENCIES
ALLOWED_COMPANY_TYPES = COMPANY_TYPES
ALLOWED_LEGAL_FORMS = LEGAL_FORMS
SUPPORTED_CURRENCIES = CURRENCIES
COMPANY_SCHEMA_VERSION = SCHEMA_VERSION
DEFAULT_COUNTRY = COUNTRY
DEFAULT_COMPANY_DATA_DIR = Path.home() / ".local" / "share" / "eid-saeed-mahmoud" / "companies"
MAX_COMPANY_NAME_LENGTH = 120
MAX_TAX_ID_LENGTH = 80

__all__ = [
    "SINGLE_COMPANY_MODE", "SINGLE_COMPANY_NAME", "SINGLE_COMPANY_TYPE", "SINGLE_USER_EMAIL", "SINGLE_USER_NAME",
    "COUNTRY", "SCHEMA_VERSION", "COMPANY_TYPES", "COMPANY_TYPE_LABELS",
    "LEGAL_FORMS", "LEGAL_FORM_LABELS", "CURRENCIES", "ALLOWED_CURRENCIES",
    "ALLOWED_COMPANY_TYPES", "ALLOWED_LEGAL_FORMS", "SUPPORTED_CURRENCIES",
    "COMPANY_SCHEMA_VERSION", "DEFAULT_COUNTRY",
    "DEFAULT_COMPANY_DATA_DIR", "MAX_COMPANY_NAME_LENGTH", "MAX_TAX_ID_LENGTH",
]
