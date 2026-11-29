# Accounting architecture roadmap

## Purpose

The application currently runs in **single-company mode** for `Eid Accounting System`. This document records the target architecture for future multi-company accounting without enabling multi-company accounting in the current release.

The immediate rule is conservative: existing users, invoices, clients, authentication, and SQLite data must continue to work unchanged while the accounting layer is introduced incrementally.

## Current operating mode

- One industrial company is active.
- One owner account is allowed to sign in.
- Public registration is disabled.
- The platform database remains the current authentication, user, company-registry, and existing invoice/client database.
- The existing company registry and company SQLite files are provisioning and isolation infrastructure; financial accounting is not yet moved into them.
- The existing chart-of-accounts packs are catalog data and composition logic. Journal posting and trial-balance reporting are not implemented yet.

## Target storage boundary

### Platform database

The platform database is responsible for cross-company and access metadata:

- users and authentication metadata;
- platform settings and audit metadata;
- company registry and memberships;
- company file location and schema health metadata.

It must not become the long-term home for company-specific ledgers when financial multi-company support is enabled.

### Company database

Each company database will eventually own its private business and accounting data:

- clients, items, price lists, and invoices;
- the copied chart of accounts for that company;
- journal entries and journal lines;
- inventory movements and balances;
- company reports, including the trial balance.

The chart is composed from the base, activity, and legal-form packs at company creation and copied into the company database. Later pack changes must not silently change an existing company chart.

## Company context boundary

All future business and accounting services should receive an explicit company context, even while the current deployment has only one company. The context must identify the selected company and its authorized database/session boundary.

The current single-company mode may provide that context automatically for the owner, but it must not require business models to assume that only one company will ever exist. Enabling multiple companies later must be a configuration and authorization change, not a rewrite of every invoice and ledger route.

## Accounting domain sequence

Implementation is intentionally staged:

1. **Documentation and boundaries** — this release; no schema or behavior change.
2. **Account model and company chart storage** — persist the composed chart in the company database.
3. **Journal domain** — add balanced draft, posted, and reversed journal entries.
4. **Trial balance** — calculate balances from posted journal lines only.
5. **Invoice posting** — create an auditable sales journal entry when an invoice is posted.
6. **Inventory integration** — add stock movements and cost-of-sales journals after the inventory model exists.
7. **Multi-company activation** — only after company context, authorization, storage isolation, and reporting tests are complete.

## Posting rules to preserve

- A journal entry is balanced when total debits equal total credits.
- Draft entries can be edited; posted entries cannot be edited in place.
- Corrections use a reversal entry rather than deleting posted history.
- Trial balance includes posted entries only and must show total debits equal total credits.
- An invoice must keep its saved commercial values even if a later price list or account configuration changes.
- Every automatic journal entry stores its source document type and source document identifier.
- Company-specific records must never be read or written without an authorized company context.

## Current non-goals

This preparation does not implement or enable:

- multiple active companies for the current owner;
- company switching in the user interface;
- purchases, suppliers, payroll, tax engine, currencies, or consolidation;
- inventory valuation methods such as FIFO;
- automatic migration of the existing production SQLite database;
- moving the current invoice/client tables without an explicit migration and backup plan.

## Delivery rule

Each later accounting step must be isolated in its own commit, include focused tests using a temporary database, preserve the current single-company tests, and avoid modifying the user's existing database during development.
