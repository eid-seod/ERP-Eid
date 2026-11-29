# Accounting architecture roadmap

## Purpose

The application currently runs in **single-company mode** for `Eid Accounting System`. This document defines the target accounting architecture for future multi-company support without enabling company switching or building multi-company operations in the current release.

The immediate rule is conservative: existing users, invoices, clients, authentication, and SQLite data continue to work unchanged while the accounting layer is introduced incrementally.

## Current operating mode

- One industrial company is active.
- One owner account is allowed to sign in.
- Public registration is disabled.
- The platform database remains the current authentication, user, company-registry, and existing invoice/client database until the explicit company-data migration step.
- Company SQLite files are the accepted future isolation boundary; financial data is not moved automatically.
- Existing chart-of-accounts packs are validated catalog/composition data. They are not yet a posted ledger.

## Storage and migration boundary

### Platform database

The platform database is responsible for cross-company and access metadata:

- users and authentication metadata;
- platform settings and audit metadata;
- company registry and memberships;
- company file location and schema health metadata.

It must not become the long-term home for company-specific ledgers once company financial storage is enabled.

### One SQLite database per company

Each company database will eventually own its private business and accounting data:

- clients, items, price lists, and invoices;
- the copied chart of accounts for that company;
- journal entries and journal lines;
- financial periods and opening balances;
- inventory movements and balances;
- ledger, trial-balance, and other company reports.

The composed chart is copied at company creation; later pack changes must not silently change an existing company chart.

Every company file must carry its own schema version. The migration design must support running Alembic migrations over company files one by one, with backup and failure reporting per file. While only one company is active, migration orchestration and multi-company tooling remain deliberately deferred until the final activation step.

## Data rules

### Amounts and currency

- Monetary values use SQL `Numeric`/`Decimal` with explicit scale and quantization, or integer minor units where the domain requires it; Python floating-point values are not persisted.
- The company record has a required currency code and currency symbol, even though the first release does not support multi-currency transactions.
- Invoice, journal, and report calculations use the company's currency context and preserve the stored amount used at posting time.

### Accounts

- A group/parent account is aggregating and cannot receive journal lines.
- A postable account is a leaf account and may receive journal lines.
- An account cannot be deleted or disabled after it has movements; historical references remain valid.
- Account codes and account names remain bilingual, with Arabic as the primary display name.

### Journal identity and immutability

- Journal numbering is sequential per fiscal year and must not create gaps through ordinary application operations.
- `entry_date` (the accounting/document date) is distinct from `posted_at` (the timestamp when the entry is posted).
- An active automatic journal has a unique `(source_type, source_id)` pair, preventing an invoice from posting twice.
- A reversal stores `reversal_of_entry_id`; posted entries are corrected by reversal, never edited or deleted.
- Database constraints/triggers must protect posted-line immutability in addition to application checks.

### Invoice state machine

The first accounting flow uses explicit invoice states:

```text
draft -> posted -> credited
```

- `draft` can be edited and has no posted journal.
- `posted` is immutable and has exactly one active source journal.
- `credited` means cancelled by an auditable credit note/reversal flow; it is not a hard delete.
- Invalid transitions are rejected explicitly, including posting a credited invoice or posting the same invoice twice.

## Revised implementation sequence

1. **Documentation and boundaries** — completed in the preparation release; no schema or behavior change.
2. **Move clients and invoices to the company database** — define backup, per-file migration, rollback, and preservation checks before changing storage. Keep the current single-company login and behavior during the transition.
3. **Account model and chart storage** — persist the composed chart in the company database, including parent/group versus postable constraints, normal balance, company currency code/symbol, and schema version.
4. **Journal domain** — add draft, posted, and reversed entries/lines; enforce balanced debits and credits, annual sequential numbering, separate entry/posting timestamps, source uniqueness, reversal links, and immutable posted data.
5. **Financial periods and opening balance** — add open/closed periods and reject posting into a closed period. Add an auditable opening-balance entry for businesses that start with existing activity; it must be balanced and tied to the selected opening period.
6. **Trial balance and general ledger** — calculate the trial balance from posted journal lines only and add the general-ledger/account-statement report in the same step. Both reports must show the company currency and reconcile debits and credits.
7. **Invoice posting** — apply the explicit invoice state machine and create the receivable/cash plus sales journal entry exactly once per posted invoice. Credit-note cancellation creates a reversal/credit entry and preserves the original invoice.
8. **Inventory integration** — add stock movements and cost-of-sales journals after the invoice posting foundation is stable.
9. **Future multi-company activation** — only after company context, authorization, per-file isolation, backups, per-company migrations, reports, and cross-company access tests are complete.

## Testing requirements

Each accounting step uses a temporary company database and preserves the current single-company tests. The accounting core also requires property-based tests, using Hypothesis where available, for:

- randomly generated journal lines: total debits equal total credits for accepted balanced entries;
- unbalanced random entries are rejected;
- posted entries cannot be changed or deleted;
- a trial balance built from posted entries always reconciles total debit and credit columns;
- a closed period rejects posting;
- source uniqueness prevents duplicate invoice posting;
- reversal links preserve the original entry and balance the correction.

## Current non-goals

This preparation does not implement or enable:

- multiple active companies for the current owner;
- company switching in the user interface;
- automatic migration of the existing production SQLite database;
- multi-currency transactions or foreign-exchange accounting;
- purchases, suppliers, payroll, tax engine, or consolidation;
- inventory valuation methods such as FIFO;
- migration orchestration across many company files before the final activation step.

## Delivery rule

Every later accounting step is isolated in its own commit, includes focused tests using a temporary database, preserves the current single-company tests, and avoids modifying the user's existing database during development. No production database migration occurs without a backup, explicit command, and a documented rollback path.
