from flask import Blueprint, jsonify, request, session
from sqlalchemy import func, or_, select
import sqlite3

from database import get_session
from models.client import Client
from models.invoice import Invoice
from routes.auth import current_user
from companies.storage import CompanyError, current_company_id, open_company_database, open_company_database_rw

bp = Blueprint("clients", __name__)


def _data(): return request.get_json(silent=True) or request.form.to_dict()


def _check_csrf(): return request.headers.get("X-CSRF-Token") == session.get("csrf_token")


def _company_for(user):
    """Return the active company id; None is a temporary legacy fallback for unprovisioned installs/tests."""
    return current_company_id(user.id, expected_epoch=session.get("session_epoch", 0))


def _company_client(row):
    return {"id": row["id"], "name": row["name"], "email": row["email"], "phone": row["phone"], "address": row["address"]}


@bp.get("/clients")
def list_clients():
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    company_id = _company_for(user)
    if company_id is not None:
        try:
            with open_company_database(company_id, user.id, session.get("session_epoch", 0), request.remote_addr) as db:
                rows = db.execute("SELECT id, name, email, phone, address FROM clients ORDER BY name").fetchall()
                return jsonify({"clients": [_company_client(row) for row in rows]})
        except CompanyError as error:
            return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        clients = db.scalars(select(Client).order_by(Client.name)).all()
        return jsonify({"clients": [c.to_dict() for c in clients]})


@bp.post("/clients")
def create_client():
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    if not _check_csrf(): return jsonify({"error": "Invalid CSRF token."}), 400
    data = _data()
    name = str(data.get("name", "")).strip()
    if not name: return jsonify({"error": "Client name is required."}), 400
    company_id = _company_for(user)
    if company_id is not None:
        try:
            with open_company_database_rw(company_id, user.id, session.get("session_epoch", 0), request.remote_addr) as db:
                email = str(data.get("email", "")).strip()
                phone = str(data.get("phone", "")).strip()
                duplicate = db.execute("SELECT 1 FROM clients WHERE (? <> '' AND lower(email) = lower(?)) OR (? <> '' AND phone = ?) LIMIT 1", (email, email, phone, phone)).fetchone()
                if duplicate: return jsonify({"error": "A client with the same email or phone already exists."}), 409
                row = db.execute(
                    """INSERT INTO clients(source_id, name, email, phone, address, created_at)
                       VALUES ((SELECT COALESCE(MAX(source_id), 0) + 1 FROM clients), ?, ?, ?, ?, CURRENT_TIMESTAMP)
                       RETURNING id, name, email, phone, address""",
                    (name, email, phone, str(data.get("address", "")).strip()),
                ).fetchone()
                return jsonify({"client": _company_client(row)}), 201
        except CompanyError as error:
            return jsonify({"error": str(error)}), error.status
        except sqlite3.IntegrityError:
            return jsonify({"error": "Client could not be created."}), 409
    with get_session() as db:
        email = str(data.get("email", "")).strip().lower(); phone = str(data.get("phone", "")).strip()
        if email or phone:
            duplicate_conditions = []
            if email: duplicate_conditions.append(func.lower(Client.email) == email)
            if phone: duplicate_conditions.append(Client.phone == phone)
            duplicate = db.scalar(select(Client).where(or_(*duplicate_conditions)))
            if duplicate: return jsonify({"error": "A client with the same email or phone already exists."}), 409
        client = Client(name=name, email=email, phone=phone, address=str(data.get("address", "")).strip())
        db.add(client); db.commit(); return jsonify({"client": client.to_dict()}), 201


@bp.patch("/clients/<int:client_id>")
def update_client(client_id):
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    if not _check_csrf(): return jsonify({"error": "Invalid CSRF token."}), 400
    data = _data(); company_id = _company_for(user)
    if company_id is not None:
        try:
            with open_company_database_rw(company_id, user.id, session.get("session_epoch", 0), request.remote_addr) as db:
                client = db.execute("SELECT id, name, email, phone, address FROM clients WHERE id = ?", (client_id,)).fetchone()
                if not client: return jsonify({"error": "Client not found."}), 404
                values = {field: str(data[field]).strip() for field in ("name", "email", "phone", "address") if field in data}
                if "name" in values and not values["name"]: return jsonify({"error": "Client name is required."}), 400
                if values:
                    assignments = ", ".join(f"{field} = ?" for field in values)
                    db.execute(f"UPDATE clients SET {assignments} WHERE id = ?", (*values.values(), client_id))
                updated = db.execute("SELECT id, name, email, phone, address FROM clients WHERE id = ?", (client_id,)).fetchone()
                return jsonify({"client": _company_client(updated)})
        except CompanyError as error:
            return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        client = db.get(Client, client_id)
        if not client: return jsonify({"error": "Client not found."}), 404
        if user.role != "admin": return jsonify({"error": "Not authorized."}), 403
        for field in ("name", "email", "phone", "address"):
            if field in data: setattr(client, field, str(data[field]).strip())
        if not client.name: return jsonify({"error": "Client name is required."}), 400
        db.commit(); return jsonify({"client": client.to_dict()})


@bp.delete("/clients/<int:client_id>")
def delete_client(client_id):
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    if not _check_csrf(): return jsonify({"error": "Invalid CSRF token."}), 400
    company_id = _company_for(user)
    if company_id is not None:
        try:
            with open_company_database_rw(company_id, user.id, session.get("session_epoch", 0), request.remote_addr) as db:
                if not db.execute("SELECT 1 FROM clients WHERE id = ?", (client_id,)).fetchone(): return jsonify({"error": "Client not found."}), 404
                if db.execute("SELECT 1 FROM invoices WHERE client_id = ? LIMIT 1", (client_id,)).fetchone():
                    return jsonify({"error": "Clients linked to invoices cannot be deleted."}), 409
                db.execute("DELETE FROM clients WHERE id = ?", (client_id,))
                return jsonify({"message": "Client deleted."})
        except CompanyError as error:
            return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        client = db.get(Client, client_id)
        if not client: return jsonify({"error": "Client not found."}), 404
        if user.role != "admin": return jsonify({"error": "Admin access required."}), 403
        db.delete(client); db.commit(); return jsonify({"message": "Client deleted."})
