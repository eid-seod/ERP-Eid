# Eid Saeed Mahmoud — Accounting System

A professional solution developed by **Eid Saeed Mahmoud**, supporting his accounting, financial consulting, and business solutions services—not a separate company or independent product brand.

> An Accounting Software Solution Developed as Part of My Professional Experience and Business Solutions Services.

Built with **Flask**, **SQLAlchemy**, **SQLite**, and **vanilla JavaScript**. Personal website integration is pending the existing website source; this repository currently contains the accounting application only.

## Features

- Session-based authentication with Werkzeug password hashing
- Admin and user roles; admin user management
- Per-session CSRF protection on all state-changing API routes
- Migration-safe SQLite schema upgrades for existing installations
- Detailed invoice items: code, name, description, quantity, unit price, discount, tax, and line total
- Real-time subtotal, discount, tax, grand total, TDS, and net payable calculations
- TDS enabled/disabled per invoice, with percentage or fixed-amount configuration
- Draft/Open invoice editing with full field and item audit trail
- Locked Approved, Posted, Fully Paid, and Paid invoices; admins have special edit permission
- Multiple currencies: USD, EUR, GBP, INR, AED, CAD, AUD, and JPY
- Professional PDF export and browser print action
- RESTful CRUD APIs for invoices and clients
- Responsive dashboard and invoice review/edit interface
- Historical invoices keep their saved currency, rates, discounts, tax, and TDS configuration

## Quick start on Windows

From PowerShell, run these commands in the project folder:

```powershell
python -m pip install -r requirements.txt
python app.py
```

If the app is already installed and only PDF export is failing:

```powershell
python -m pip install reportlab
```

ReportLab is loaded only when PDF export is requested, so the application itself can still start without it. The PDF endpoint will return an installation message until ReportLab is installed.

Open `http://localhost:5000`.

Single-company owner email: `eid.saeed11@outlook.com`. Set `ADMIN_PASSWORD` and `SECRET_KEY` before the first database initialization; passwords are supplied through the environment or the demo prompt and are never committed to Git.

## Tests

```bash
pytest -q
```

## API routes

- `POST /login`, `POST /logout`, `POST /register`, `GET /me`
- `GET /users`, `POST /users`, `PATCH /users/:id`, `DELETE /users/:id` (admin)
- `GET /clients`, `POST /clients`, `PATCH /clients/:id`, `DELETE /clients/:id`
- `GET /invoices`, `POST /invoices`, `GET /invoices/:id`, `PATCH /invoices/:id`, `DELETE /invoices/:id`
- `GET /invoices/:id/audit` — invoice audit history
- `GET /invoices/:id/pdf` — professional PDF export

Use the `csrf_token` returned by `/login` or `/me` as the `X-CSRF-Token` header for mutations.

Invoice item payload example:

```json
{
  "item_code": "CONS-001",
  "item_name": "Consulting service",
  "description": "Monthly advisory services",
  "quantity": 2,
  "unit_price": 500,
  "discount": 25,
  "tax_rate": 18
}
```

Invoice-level TDS fields are `tds_enabled`, `tds_type` (`percent` or `fixed`), and `tds_rate`. New invoices should use `draft` or `open` while being edited. Statuses `approved`, `posted`, `fully_paid`, and `paid` are locked for standard users.

## Structure

```text
app.py                 Application factory and page routes
database.py            SQLAlchemy setup and SQLite schema upgrades
models/                User, Client, Invoice, InvoiceItem, AuditTrail
routes/                Auth, client, and invoice blueprints
templates/             Login, dashboard, and invoice form pages
static/                Responsive CSS and frontend JavaScript
tests/                Flask feature and regression tests
```

## Future multi-company accounting boundary

The application currently runs with one industrial company and one owner. The current login, invoice, client, and SQLite behavior must remain compatible while the accounting domain is extended.

The platform database is the home for authentication, platform settings, company registry, memberships, and access metadata. Future company databases will be the home for company-specific clients, items, invoices, the copied chart of accounts, journal entries, inventory, and financial reports. Business services should receive an explicit company context even while single-company mode supplies that context automatically.

The existing chart packs provide validated base, activity, and legal-form account catalogs. They do not yet post journals or calculate reports. The planned order is: migrate clients and invoices to the company database with backup controls, persist the company chart, add balanced journal entries, add open/closed financial periods and an opening-balance entry, calculate the trial balance and general ledger, post invoices exactly once, and then add inventory and cost-of-sales integration. No multi-company activation or automatic migration of an existing production database is part of this preparation. See the repository-level [accounting architecture roadmap](../documentation/accounting-architecture-roadmap.md).

The explicit migration foundation is available at `deployment/migrate_company_data.py`. It defaults to validation-only, requires `--execute` for writes, creates a backup, preserves the platform source, and refuses to merge into a company file that already contains business data. The application routes are not switched to the company database until the company-context cutover has its own tested step.
