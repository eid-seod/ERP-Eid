import sqlite3
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request, session

from routes.auth import current_user
from companies.inventory import ensure_inventory_catalog
from companies.storage import CompanyError, current_company_id, open_company_database, open_company_database_rw

bp = Blueprint("items", __name__)


def _company_for(user):
    return current_company_id(user.id, expected_epoch=session.get("session_epoch", 0))


def _item(row):
    return {
        "id": row["id"],
        "item_code": row["item_code"],
        "item_name": row["item_name"],
        "description": row["description"],
        "sale_price": float(row["sale_price"] or 0),
        "unit": row["unit"],
    }


def _price(value):
    try:
        amount = Decimal(str(value or 0)).quantize(Decimal("0.01"))
        return amount if amount >= 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


@bp.get("/items")
def list_items():
    user = current_user()
    if not user:
        return jsonify({"error": "Authentication required."}), 401
    company_id = _company_for(user)
    if company_id is None:
        return jsonify({"items": []})
    try:
        with open_company_database(company_id, user.id, session.get("session_epoch", 0), request.remote_addr) as db:
            try:
                rows = db.execute("SELECT id, item_code, item_name, description, sale_price, unit FROM inventory_items WHERE active = 1 ORDER BY item_name, item_code").fetchall()
            except sqlite3.OperationalError as error:
                if "no such table" not in str(error).lower():
                    raise
                rows = []
            return jsonify({"items": [_item(row) for row in rows]})
    except CompanyError as error:
        return jsonify({"error": str(error)}), error.status


@bp.post("/items")
def create_item():
    user = current_user()
    if not user:
        return jsonify({"error": "Authentication required."}), 401
    data = request.get_json(silent=True) or request.form.to_dict()
    code = str(data.get("item_code", data.get("code", ""))).strip()
    name = str(data.get("item_name", data.get("name", ""))).strip()
    price = _price(data.get("sale_price", data.get("unit_price", 0)))
    if not code or len(code) > 80:
        return jsonify({"error": "Item code is required and must be 80 characters or fewer."}), 400
    if not name or len(name) > 200:
        return jsonify({"error": "Item name is required and must be 200 characters or fewer."}), 400
    if price is None:
        return jsonify({"error": "Sale price must be a valid non-negative amount."}), 400
    company_id = _company_for(user)
    if company_id is None:
        return jsonify({"error": "Create a company before adding items."}), 409
    try:
        with open_company_database_rw(company_id, user.id, session.get("session_epoch", 0), request.remote_addr) as db:
            ensure_inventory_catalog(db)
            duplicate = db.execute("SELECT 1 FROM inventory_items WHERE lower(item_code) = lower(?)", (code,)).fetchone()
            if duplicate:
                return jsonify({"error": "An item with this code already exists."}), 409
            source_id = int(db.execute("SELECT COALESCE(MAX(source_id), 0) + 1 FROM inventory_items").fetchone()[0])
            row = db.execute(
                """INSERT INTO inventory_items(source_id, item_code, item_name, description, sale_price, unit, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                   RETURNING id, item_code, item_name, description, sale_price, unit""",
                (source_id, code, name, str(data.get("description", "")).strip(), str(price), str(data.get("unit", "unit")).strip() or "unit"),
            ).fetchone()
            return jsonify({"item": _item(row)}), 201
    except CompanyError as error:
        return jsonify({"error": str(error)}), error.status
    except sqlite3.IntegrityError:
        return jsonify({"error": "An item with this code already exists."}), 409


__all__ = ["bp"]
