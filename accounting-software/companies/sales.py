"""Sales-domain orchestration for company-local invoices."""
from datetime import date
from decimal import Decimal

from .inventory import record_sales_issue
from .journal import create_journal_entry


REVENUE_ACCOUNT_BY_TYPE = {
    "industrial": "4200",
    "trading": "4100",
    "contracting": "4300",
}


def post_sales_invoice(connection, company_type, legal_form, invoice_id, source_user_id):
    """Post a posted invoice once and issue coded items from stock.

    The first sales slice uses the invoice grand total as the receivable and
    revenue amount. Tax and cost-of-goods-sold accounts will be separated when
    the tax and item-cost domains are introduced.
    """
    invoice = connection.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if not invoice or invoice["status"] != "posted":
        return None
    items = connection.execute("SELECT * FROM invoice_items WHERE invoice_id = ? ORDER BY id", (invoice_id,)).fetchall()
    amount = Decimal("0")
    for item in items:
        quantity = Decimal(str(item["quantity"] or 0))
        price = Decimal(str(item["unit_price"] or 0))
        discount = Decimal(str(item["discount"] or 0))
        tax_rate = Decimal(str(item["tax_rate"] or 0))
        taxable = max(Decimal("0"), quantity * price - discount).quantize(Decimal("0.01"))
        amount += taxable + (taxable * tax_rate / Decimal("100")).quantize(Decimal("0.01"))
    amount = amount.quantize(Decimal("0.01"))
    if amount <= 0:
        raise ValueError("A posted sales invoice must have a positive total.")
    revenue_code = REVENUE_ACCOUNT_BY_TYPE.get(company_type)
    if not revenue_code:
        raise ValueError("This company type has no configured sales revenue account.")
    entry = create_journal_entry(connection, company_type, legal_form, source_user_id, {
        "entry_date": str(invoice["issue_date"] or date.today()),
        "description": f"Sales invoice {invoice['invoice_number']}",
        "status": "posted",
        "source_type": "sales_invoice",
        "source_ref_id": invoice_id,
        "lines": [
            {"account_code": "1130", "description": f"Customer receivable {invoice['invoice_number']}", "debit": str(amount), "credit": "0"},
            {"account_code": revenue_code, "description": f"Sales revenue {invoice['invoice_number']}", "debit": "0", "credit": str(amount)},
        ],
    })
    movements = record_sales_issue(connection, invoice_id, items)
    entry["stock_movements"] = movements
    return entry


__all__ = ["post_sales_invoice"]
