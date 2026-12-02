import json
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO

from flask import Blueprint, jsonify, request, send_file, session
from sqlalchemy import func, select

from branding import PERSONAL_NAME, SOLUTION_NAME
from database import get_session
from models.client import Client
from models.invoice import AuditTrail, Invoice, InvoiceItem
from routes.auth import current_user
from companies.storage import CompanyError, current_company_id, open_company_database, open_company_database_rw
from companies.sales import post_sales_invoice

bp = Blueprint("invoices", __name__)
EDITABLE_STATUSES = {"draft", "open"}
LOCKED_STATUSES = {"approved", "posted", "fully_paid", "paid"}
VALID_STATUSES = EDITABLE_STATUSES | LOCKED_STATUSES | {"sent", "overdue", "cancelled"}
CURRENCIES = {"EGP", "USD", "EUR", "SAR", "GBP", "INR", "AED", "CAD", "AUD", "JPY"}


def _data(): return request.get_json(silent=True) or request.form.to_dict()


def _money(value, default=Decimal("0")):
    try:
        amount = Decimal(str(value))
        if amount < 0: return default
        return amount.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError): return default


def _parse_date(value):
    if not value: return None
    try: return date.fromisoformat(value)
    except (ValueError, TypeError): return None


def _company_for(user):
    return current_company_id(user.id, expected_epoch=session.get("session_epoch", 0))


def _company_context(user):
    return _company_for(user), user.id, session.get("session_epoch", 0), request.remote_addr


def _next_number(db):
    prefix = date.today().strftime("%Y%m")
    count = db.scalar(select(func.count(Invoice.id)).where(Invoice.invoice_number.like(f"INV-{prefix}-%"))) or 0
    return f"INV-{prefix}-{count + 1:04d}"


def _company_next_number(db):
    prefix = date.today().strftime("%Y%m")
    row = db.execute("SELECT COALESCE(MAX(CAST(substr(invoice_number, 11) AS INTEGER)), 0) FROM invoices WHERE invoice_number LIKE ?", (f"INV-{prefix}-%",)).fetchone()
    return f"INV-{prefix}-{int(row[0] or 0) + 1:04d}"


def _find_invoice(db, invoice_id, user):
    invoice = db.get(Invoice, invoice_id)
    return invoice if invoice and (user.role == "admin" or invoice.user_id == user.id) else None


def _can_edit(invoice, user): return invoice.status in EDITABLE_STATUSES or user.role == "admin"


def _validate_items(items):
    clean, errors = [], []
    for index, item in enumerate(items or [], start=1):
        item_code = str(item.get("item_code", "")).strip()
        item_name = str(item.get("item_name", "")).strip() or str(item.get("description", "")).strip()
        description = str(item.get("description", "")).strip() or item_name
        quantity = _money(item.get("quantity"), Decimal("-1")); unit_price = _money(item.get("unit_price"), Decimal("-1"))
        discount = _money(item.get("discount")); tax_rate = _money(item.get("tax_rate"))
        item_errors = []
        if not item_name: item_errors.append(f"Item {index}: item name is required.")
        if quantity <= 0: item_errors.append(f"Item {index}: quantity must be greater than zero.")
        if unit_price < 0: item_errors.append(f"Item {index}: unit price is invalid.")
        if discount > quantity * unit_price: item_errors.append(f"Item {index}: discount cannot exceed the line value.")
        errors.extend(item_errors)
        if not item_errors: clean.append((item_code, item_name, description, quantity, unit_price, discount, tax_rate))
    return clean, errors


def _apply_payload(invoice, db, data, replace_items=True):
    errors = []
    if "client_id" in data:
        client = db.get(Client, data.get("client_id"))
        if not client: errors.append("A valid client is required.")
        else: invoice.client_id = client.id
    if "issue_date" in data: invoice.issue_date = _parse_date(data.get("issue_date")) or invoice.issue_date
    if "due_date" in data: invoice.due_date = _parse_date(data.get("due_date"))
    if "status" in data and data.get("status") in VALID_STATUSES: invoice.status = data["status"]
    if "currency" in data and str(data.get("currency")).upper() in CURRENCIES: invoice.currency = str(data["currency"]).upper()
    if "tds_enabled" in data: invoice.tds_enabled = data.get("tds_enabled") if isinstance(data.get("tds_enabled"), bool) else str(data.get("tds_enabled")).lower() in {"true", "1", "yes", "on"}
    if "tds_type" in data and data.get("tds_type") in {"percent", "fixed"}: invoice.tds_type = data["tds_type"]
    if "tds_rate" in data: invoice.tds_rate = _money(data.get("tds_rate"))
    if "notes" in data: invoice.notes = str(data.get("notes", "")).strip()
    if "items" in data and replace_items:
        raw_items = data.get("items") or []
        if raw_items and data.get("tax_rate") is not None:
            raw_items = [dict(item, tax_rate=item.get("tax_rate", data.get("tax_rate"))) for item in raw_items]
        items, item_errors = _validate_items(raw_items); errors.extend(item_errors)
        if not item_errors: invoice.items = [InvoiceItem(item_code=c, item_name=n, description=d, quantity=q, unit_price=p, discount=di, tax_rate=t) for c, n, d, q, p, di, t in items]
    return errors


def _audit_changes(db, invoice, user_id, before, action="update"):
    after = invoice.snapshot()
    for field in sorted(set(before) | set(after)):
        previous = json.dumps(before.get(field), sort_keys=True, default=str) if isinstance(before.get(field), (dict, list)) else str(before.get(field, ""))
        updated = json.dumps(after.get(field), sort_keys=True, default=str) if isinstance(after.get(field), (dict, list)) else str(after.get(field, ""))
        if previous != updated:
            db.add(AuditTrail(invoice_id=invoice.id, user_id=user_id, action=action, field_name=field, previous_value=previous, new_value=updated))


def _company_item(row):
    quantity, price, discount, tax = (Decimal(str(row[key] or 0)) for key in ("quantity", "unit_price", "discount", "tax_rate"))
    taxable = max(Decimal("0"), (quantity * price - discount).quantize(Decimal("0.01")))
    tax_amount = (taxable * tax / Decimal("100")).quantize(Decimal("0.01"))
    total = taxable + tax_amount
    return {"id": row["id"], "item_code": row["item_code"], "item_name": row["item_name"], "description": row["description"], "quantity": float(quantity), "unit_price": float(price), "discount": float(discount), "tax_rate": float(tax), "tax_amount": float(tax_amount), "line_total": float(total), "amount": float(total)}


def _company_snapshot(invoice, items):
    return {"client_id": invoice["client_id"], "issue_date": invoice["issue_date"], "due_date": invoice["due_date"], "status": invoice["status"], "currency": invoice["currency"], "tds_enabled": bool(invoice["tds_enabled"]), "tds_type": invoice["tds_type"], "tds_rate": float(invoice["tds_rate"] or 0), "notes": invoice["notes"], "items": items}


def _company_invoice(db, invoice_id, user_id, include_items=True):
    invoice = db.execute("SELECT * FROM invoices WHERE id = ? AND source_user_id = ?", (invoice_id, user_id)).fetchone()
    if not invoice: return None
    client = db.execute("SELECT name FROM clients WHERE id = ?", (invoice["client_id"],)).fetchone()
    items = [_company_item(row) for row in db.execute("SELECT * FROM invoice_items WHERE invoice_id = ? ORDER BY id", (invoice_id,)).fetchall()]
    subtotal = sum(Decimal(str(item["quantity"])) * Decimal(str(item["unit_price"])) for item in items)
    discount = sum(Decimal(str(item["discount"])) for item in items)
    tax = sum(Decimal(str(item["tax_amount"])) for item in items)
    taxable = max(Decimal("0"), subtotal - discount).quantize(Decimal("0.01"))
    grand = (taxable + tax).quantize(Decimal("0.01"))
    tds_rate = Decimal(str(invoice["tds_rate"] or 0))
    tds = min(grand, tds_rate.quantize(Decimal("0.01"))) if invoice["tds_enabled"] and invoice["tds_type"] == "fixed" else min(grand, (grand * tds_rate / Decimal("100")).quantize(Decimal("0.01"))) if invoice["tds_enabled"] else Decimal("0")
    data = {"id": invoice["id"], "invoice_number": invoice["invoice_number"], "client_id": invoice["client_id"], "client_name": client["name"] if client else "", "user_id": invoice["source_user_id"], "issue_date": invoice["issue_date"], "due_date": invoice["due_date"], "status": invoice["status"], "currency": invoice["currency"], "tax_rate": float(invoice["tax_rate"] or 0), "tds_enabled": bool(invoice["tds_enabled"]), "tds_type": invoice["tds_type"], "tds_rate": float(tds_rate), "subtotal": float(subtotal.quantize(Decimal("0.01"))), "total_discount": float(discount.quantize(Decimal("0.01"))), "taxable_subtotal": float(taxable), "tax_amount": float(tax), "tds_amount": float(tds), "grand_total": float(grand), "net_payable": float(max(Decimal("0"), grand - tds)), "total": float(grand), "notes": invoice["notes"], "can_edit": invoice["status"] in EDITABLE_STATUSES}
    if include_items: data["items"] = items
    return data


def _company_audit(db, invoice_id, user_id):
    names = {}
    with get_session() as platform_db:
        from models.user import User
        names = {row.id: row.name for row in platform_db.scalars(select(User).where(User.id == user_id))}
    return [{"id": row["id"], "invoice_id": row["invoice_id"], "user_id": row["source_user_id"], "user_name": names.get(row["source_user_id"], ""), "action": row["action"], "field_name": row["field_name"], "previous_value": row["previous_value"], "new_value": row["new_value"], "changed_at": row["changed_at"]} for row in db.execute("SELECT * FROM invoice_audit_trail WHERE invoice_id = ? ORDER BY changed_at DESC, id DESC", (invoice_id,)).fetchall()]


def _company_audit_changes(db, invoice_id, user_id, before, after, action="update"):
    fields = set(before) | set(after)
    for field in sorted(fields):
        old = json.dumps(before.get(field), sort_keys=True, default=str) if isinstance(before.get(field), (dict, list)) else str(before.get(field, ""))
        new = json.dumps(after.get(field), sort_keys=True, default=str) if isinstance(after.get(field), (dict, list)) else str(after.get(field, ""))
        if old != new:
            db.execute("INSERT INTO invoice_audit_trail(source_id, invoice_id, source_user_id, action, field_name, previous_value, new_value, changed_at) VALUES ((SELECT COALESCE(MAX(source_id), 0) + 1 FROM invoice_audit_trail), ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)", (invoice_id, user_id, action, field, old, new))


def _post_company_sales_invoice(db, invoice_id, user_id):
    settings = db.execute("SELECT type, legal_form FROM company_settings LIMIT 1").fetchone()
    if not settings:
        raise ValueError("Company settings are unavailable.")
    return post_sales_invoice(db, settings["type"], settings["legal_form"], invoice_id, user_id)


def _company_payload(db, invoice_id, user_id, data, replace_items=True):
    errors = []
    if "client_id" in data and not db.execute("SELECT 1 FROM clients WHERE id = ?", (data.get("client_id"),)).fetchone(): errors.append("A valid client is required.")
    values = {}
    if "client_id" in data and not errors: values["client_id"] = int(data["client_id"])
    if "issue_date" in data: values["issue_date"] = (_parse_date(data.get("issue_date")) or date.today()).isoformat()
    if "due_date" in data: values["due_date"] = _parse_date(data.get("due_date"))
    if "status" in data and data.get("status") in VALID_STATUSES: values["status"] = data["status"]
    if "currency" in data and str(data.get("currency")).upper() in CURRENCIES: values["currency"] = str(data["currency"]).upper()
    if "tds_enabled" in data: values["tds_enabled"] = int(data.get("tds_enabled") if isinstance(data.get("tds_enabled"), bool) else str(data.get("tds_enabled")).lower() in {"true", "1", "yes", "on"})
    if "tds_type" in data and data.get("tds_type") in {"percent", "fixed"}: values["tds_type"] = data["tds_type"]
    if "tds_rate" in data: values["tds_rate"] = str(_money(data.get("tds_rate")))
    if "notes" in data: values["notes"] = str(data.get("notes", "")).strip()
    items = None
    if "items" in data and replace_items:
        raw_items = data.get("items") or []
        items, item_errors = _validate_items(raw_items); errors.extend(item_errors)
    return values, items, errors


@bp.get("/invoices")
def list_invoices():
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    company_id, user_id, epoch, ip = _company_context(user)
    if company_id is not None:
        try:
            with open_company_database(company_id, user_id, epoch, ip) as db:
                rows = db.execute("SELECT id FROM invoices WHERE source_user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()
                return jsonify({"invoices": [_company_invoice(db, row["id"], user_id, False) for row in rows]})
        except CompanyError as error: return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        query = select(Invoice).order_by(Invoice.created_at.desc())
        if user.role != "admin": query = query.where(Invoice.user_id == user.id)
        return jsonify({"invoices": [i.to_dict(False) for i in db.scalars(query).all()]})


@bp.get("/invoices/<int:invoice_id>")
def get_invoice(invoice_id):
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    company_id, user_id, epoch, ip = _company_context(user)
    if company_id is not None:
        try:
            with open_company_database(company_id, user_id, epoch, ip) as db:
                invoice = _company_invoice(db, invoice_id, user_id)
                if not invoice: return jsonify({"error": "Invoice not found."}), 404
                invoice["audit"] = _company_audit(db, invoice_id, user_id)
                return jsonify({"invoice": invoice})
        except CompanyError as error: return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        invoice = _find_invoice(db, invoice_id, user)
        if not invoice: return jsonify({"error": "Invoice not found."}), 404
        data = invoice.to_dict(); data["audit"] = [entry.to_dict() for entry in invoice.audit_entries]
        return jsonify({"invoice": data})


@bp.get("/invoices/<int:invoice_id>/audit")
def invoice_audit(invoice_id):
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    company_id, user_id, epoch, ip = _company_context(user)
    if company_id is not None:
        try:
            with open_company_database(company_id, user_id, epoch, ip) as db:
                if not _company_invoice(db, invoice_id, user_id, False): return jsonify({"error": "Invoice not found."}), 404
                return jsonify({"audit": _company_audit(db, invoice_id, user_id)})
        except CompanyError as error: return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        invoice = _find_invoice(db, invoice_id, user)
        if not invoice: return jsonify({"error": "Invoice not found."}), 404
        return jsonify({"audit": [entry.to_dict() for entry in invoice.audit_entries]})


def _render_pdf(invoice, items, client_name, client_email=""):
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import SimpleDocTemplate, Spacer, Table, TableStyle, Paragraph
    except ModuleNotFoundError:
        return jsonify({"error": "PDF export requires ReportLab. Run: python -m pip install reportlab"}), 503
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm)
    styles = getSampleStyleSheet()
    story = [Paragraph(f"<font color='#4263EB'><b>{PERSONAL_NAME}</b></font>", styles["Title"]), Paragraph(f"Generated with {SOLUTION_NAME} · A professional solution", styles["Normal"]), Paragraph(f"INVOICE <b>{invoice['invoice_number']}</b>", styles["Heading2"]), Spacer(1, 6 * mm)]
    story.append(Paragraph(f"<b>Bill to:</b> {client_name}<br/>{client_email or ''}<br/><br/><b>Issue date:</b> {invoice['issue_date']} &nbsp;&nbsp; <b>Due:</b> {invoice.get('due_date') or '—'} &nbsp;&nbsp; <b>Currency:</b> {invoice['currency']}", styles["Normal"]))
    story.append(Spacer(1, 7 * mm))
    rows = [["Code", "Item", "Qty", "Unit price", "Discount", "Tax", "Line total"]] + [[item["item_code"], item["item_name"], f"{item['quantity']:g}", f"{invoice['currency']} {item['unit_price']:,.2f}", f"{invoice['currency']} {item['discount']:,.2f}", f"{item['tax_rate']:g}%", f"{invoice['currency']} {item['line_total']:,.2f}"] for item in items]
    table = Table(rows, repeatRows=1, colWidths=[22*mm, 48*mm, 15*mm, 25*mm, 25*mm, 18*mm, 28*mm])
    table.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#16233B")), ("TEXTCOLOR", (0,0), (-1,0), colors.white), ("GRID", (0,0), (-1,-1), .3, colors.HexColor("#DCE2EC")), ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"), ("FONTSIZE", (0,0), (-1,-1), 8), ("ALIGN", (2,1), (-1,-1), "RIGHT"), ("VALIGN", (0,0), (-1,-1), "MIDDLE"), ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#F7F8FB")]), ("TOPPADDING", (0,0), (-1,-1), 7), ("BOTTOMPADDING", (0,0), (-1,-1), 7)]))
    story.append(table); story.append(Spacer(1, 7 * mm))
    summary = [["Subtotal", f"{invoice['currency']} {invoice['subtotal']:,.2f}"], ["Total discount", f"{invoice['currency']} {invoice['total_discount']:,.2f}"], ["Tax amount", f"{invoice['currency']} {invoice['tax_amount']:,.2f}"], ["Grand total", f"{invoice['currency']} {invoice['grand_total']:,.2f}"], ["TDS", f"- {invoice['currency']} {invoice['tds_amount']:,.2f}"], ["Net payable", f"{invoice['currency']} {invoice['net_payable']:,.2f}"]]
    summary_table = Table(summary, colWidths=[45*mm, 45*mm], hAlign="RIGHT")
    summary_table.setStyle(TableStyle([("ALIGN", (1,0), (-1,-1), "RIGHT"), ("FONTNAME", (0,-1), (-1,-1), "Helvetica-Bold"), ("LINEABOVE", (0,-1), (-1,-1), 1, colors.HexColor("#4263EB")), ("FONTSIZE", (0,0), (-1,-1), 10), ("TOPPADDING", (0,0), (-1,-1), 4), ("BOTTOMPADDING", (0,0), (-1,-1), 4)]))
    story.append(summary_table)
    if invoice.get("notes"): story.extend([Spacer(1, 8 * mm), Paragraph(f"<b>Notes</b><br/>{invoice['notes']}", styles["Normal"])])
    doc.build(story); buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name=f"{invoice['invoice_number']}.pdf", mimetype="application/pdf")


@bp.get("/invoices/<int:invoice_id>/pdf")
def invoice_pdf(invoice_id):
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    company_id, user_id, epoch, ip = _company_context(user)
    if company_id is not None:
        try:
            with open_company_database(company_id, user_id, epoch, ip) as db:
                invoice = _company_invoice(db, invoice_id, user_id)
                if not invoice: return jsonify({"error": "Invoice not found."}), 404
                client = db.execute("SELECT email FROM clients WHERE id = ?", (invoice["client_id"],)).fetchone()
                return _render_pdf(invoice, invoice["items"], invoice["client_name"], client["email"] if client else "")
        except CompanyError as error: return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        invoice = _find_invoice(db, invoice_id, user)
        if not invoice: return jsonify({"error": "Invoice not found."}), 404
        data = invoice.to_dict()
        return _render_pdf(data, data["items"], invoice.client.name, invoice.client.email)


@bp.post("/invoices")
def create_invoice():
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    data = _data(); company_id, user_id, epoch, ip = _company_context(user)
    if company_id is not None:
        try:
            with open_company_database_rw(company_id, user_id, epoch, ip) as db:
                values, items, errors = _company_payload(db, 0, user_id, data)
                if not data.get("client_id") or not db.execute("SELECT 1 FROM clients WHERE id = ?", (data.get("client_id"),)).fetchone(): errors.append("A valid client is required.")
                if not items: errors.append("Add at least one valid invoice item.")
                if errors: return jsonify({"errors": errors}), 400
                now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")
                columns = {"source_id": None, "invoice_number": _company_next_number(db), "client_id": int(data["client_id"]), "source_user_id": user_id, "issue_date": values.get("issue_date", date.today().isoformat()), "due_date": values.get("due_date"), "status": values.get("status", "draft"), "currency": values.get("currency", "USD"), "tax_rate": str(_money(data.get("tax_rate"))), "tds_enabled": values.get("tds_enabled", 0), "tds_type": values.get("tds_type", "percent"), "tds_rate": values.get("tds_rate", "0.00"), "notes": values.get("notes", ""), "created_at": now, "updated_at": now}
                columns["source_id"] = int(db.execute("SELECT COALESCE(MAX(source_id), 0) + 1 FROM invoices").fetchone()[0])
                keys = ", ".join(columns); placeholders = ", ".join("?" for _ in columns)
                cursor = db.execute(f"INSERT INTO invoices({keys}) VALUES ({placeholders})", tuple(columns.values())); invoice_id = cursor.lastrowid
                for code, name, desc, qty, price, discount, tax in items:
                    source_id = int(db.execute("SELECT COALESCE(MAX(source_id), 0) + 1 FROM invoice_items").fetchone()[0])
                    db.execute("INSERT INTO invoice_items(source_id, invoice_id, item_code, item_name, description, quantity, unit_price, discount, tax_rate) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (source_id, invoice_id, code, name, desc, str(qty), str(price), str(discount), str(tax)))
                invoice = _company_invoice(db, invoice_id, user_id)
                snapshot = json.dumps(_company_snapshot(db.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone(), invoice["items"]), sort_keys=True, default=str)
                audit_id = int(db.execute("SELECT COALESCE(MAX(source_id), 0) + 1 FROM invoice_audit_trail").fetchone()[0])
                db.execute("INSERT INTO invoice_audit_trail(source_id, invoice_id, source_user_id, action, field_name, previous_value, new_value, changed_at) VALUES (?, ?, ?, 'create', 'invoice', '', ?, CURRENT_TIMESTAMP)", (audit_id, invoice_id, user_id, snapshot))
                if invoice["status"] == "posted":
                    _post_company_sales_invoice(db, invoice_id, user_id)
                invoice["audit"] = _company_audit(db, invoice_id, user_id)
                return jsonify({"invoice": invoice}), 201
        except CompanyError as error: return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        invoice = Invoice(invoice_number=_next_number(db), user_id=user.id, client_id=0, currency="USD")
        errors = _apply_payload(invoice, db, data)
        # Kept below as the original SQLAlchemy path for installations without a company workspace.
        if data.get("client_id"):
            client = db.get(Client, data.get("client_id")); invoice.client_id = client.id if client else 0
        if not invoice.client_id: errors.append("A valid client is required.")
        if not invoice.items: errors.append("Add at least one valid invoice item.")
        if not errors:
            db.add(invoice); db.flush(); db.add(AuditTrail(invoice_id=invoice.id, user_id=user.id, action="create", field_name="invoice", previous_value="", new_value=json.dumps(invoice.snapshot(), sort_keys=True, default=str))); db.commit()
            return jsonify({"invoice": invoice.to_dict()}), 201
        return jsonify({"errors": errors}), 400


@bp.patch("/invoices/<int:invoice_id>")
def update_invoice(invoice_id):
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    data = _data(); company_id, user_id, epoch, ip = _company_context(user)
    if company_id is not None:
        try:
            with open_company_database_rw(company_id, user_id, epoch, ip) as db:
                before_data = _company_invoice(db, invoice_id, user_id)
                if not before_data: return jsonify({"error": "Invoice not found."}), 404
                if before_data["status"] not in EDITABLE_STATUSES and user.role != "admin": return jsonify({"error": f"Invoice status '{before_data['status']}' is locked. Only Draft or Open invoices can be edited."}), 409
                values, items, errors = _company_payload(db, invoice_id, user_id, data)
                if errors: return jsonify({"errors": errors}), 400
                if values:
                    values["updated_at"] = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")
                    assignments = ", ".join(f"{key} = ?" for key in values)
                    db.execute(f"UPDATE invoices SET {assignments} WHERE id = ?", (*values.values(), invoice_id))
                if items is not None:
                    db.execute("DELETE FROM invoice_items WHERE invoice_id = ?", (invoice_id,))
                    for code, name, desc, qty, price, discount, tax in items:
                        source_id = int(db.execute("SELECT COALESCE(MAX(source_id), 0) + 1 FROM invoice_items").fetchone()[0])
                        db.execute("INSERT INTO invoice_items(source_id, invoice_id, item_code, item_name, description, quantity, unit_price, discount, tax_rate) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (source_id, invoice_id, code, name, desc, str(qty), str(price), str(discount), str(tax)))
                after_data = _company_invoice(db, invoice_id, user_id)
                _company_audit_changes(db, invoice_id, user_id, before_data, after_data)
                if after_data["status"] == "posted":
                    _post_company_sales_invoice(db, invoice_id, user_id)
                after_data["audit"] = _company_audit(db, invoice_id, user_id)
                return jsonify({"invoice": after_data, "audit": after_data["audit"]})
        except CompanyError as error: return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        invoice = _find_invoice(db, invoice_id, user)
        if not invoice: return jsonify({"error": "Invoice not found."}), 404
        if not _can_edit(invoice, user): return jsonify({"error": f"Invoice status '{invoice.status}' is locked. Only Draft or Open invoices can be edited."}), 409
        before = invoice.snapshot(); errors = _apply_payload(invoice, db, data)
        if errors: return jsonify({"errors": errors}), 400
        _audit_changes(db, invoice, user.id, before); db.commit()
        return jsonify({"invoice": invoice.to_dict(), "audit": [entry.to_dict() for entry in invoice.audit_entries]})


@bp.delete("/invoices/<int:invoice_id>")
def delete_invoice(invoice_id):
    user = current_user()
    if not user: return jsonify({"error": "Authentication required."}), 401
    company_id, user_id, epoch, ip = _company_context(user)
    if company_id is not None:
        try:
            with open_company_database_rw(company_id, user_id, epoch, ip) as db:
                invoice = db.execute("SELECT status FROM invoices WHERE id = ? AND source_user_id = ?", (invoice_id, user_id)).fetchone()
                if not invoice: return jsonify({"error": "Invoice not found."}), 404
                if invoice["status"] not in EDITABLE_STATUSES and user.role != "admin": return jsonify({"error": "Locked invoices cannot be deleted."}), 409
                db.execute("DELETE FROM invoices WHERE id = ?", (invoice_id,)); return jsonify({"message": "Invoice deleted."})
        except CompanyError as error: return jsonify({"error": str(error)}), error.status
    with get_session() as db:
        invoice = _find_invoice(db, invoice_id, user)
        if not invoice: return jsonify({"error": "Invoice not found."}), 404
        if invoice.status not in EDITABLE_STATUSES and user.role != "admin": return jsonify({"error": "Locked invoices cannot be deleted."}), 409
        db.delete(invoice); db.commit(); return jsonify({"message": "Invoice deleted."})
