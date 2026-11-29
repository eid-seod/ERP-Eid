"""Reset the single-company owner's email/password without storing secrets in Git.

Required environment: DATABASE_URL, NEW_PASSWORD.
Optional: OLD_OWNER_EMAIL, OWNER_EMAIL, OWNER_NAME.
"""
import os
import sys

from sqlalchemy import func, select

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "accounting-software"))

from database import configure_database, get_session  # noqa: E402
from models.user import User  # noqa: E402


def main():
    database_url = os.environ.get("DATABASE_URL", "")
    new_email = os.environ.get("OWNER_EMAIL", "eid.saeed11@outlook.com").strip().lower()
    old_email = os.environ.get("OLD_OWNER_EMAIL", "admin@example.com").strip().lower()
    new_password = os.environ.get("NEW_PASSWORD", "")
    new_name = os.environ.get("OWNER_NAME", "").strip()
    if not database_url.startswith("sqlite:///"):
        raise SystemExit("DATABASE_URL must point to the existing SQLite database.")
    if len(new_password) < 12:
        raise SystemExit("NEW_PASSWORD must contain at least 12 characters.")
    if not new_email:
        raise SystemExit("OWNER_EMAIL is required.")

    configure_database(database_url)
    with get_session() as db:
        owner = db.scalar(select(User).where(func.lower(User.email) == old_email))
        if owner is None:
            owner = db.scalar(select(User).where(func.lower(User.email) == new_email))
        if owner is None:
            raise SystemExit("The existing owner account was not found.")
        duplicate = db.scalar(
            select(User).where(func.lower(User.email) == new_email, User.id != owner.id)
        )
        if duplicate is not None:
            raise SystemExit("OWNER_EMAIL is already used by another account.")
        owner.email = new_email
        if new_name:
            owner.name = new_name
        owner.set_password(new_password)
        owner.session_epoch += 1
        db.commit()
    print("Owner email and password updated. Existing sessions were revoked.")


if __name__ == "__main__":
    main()
