---
name: life-finances
description: Personal finances in ERPNext on the life hub (Frappe MCP at life.home.reilly.asia) — record spending/income/transfers, categorize, check balances and spending by category or month, set and review budgets, import bank/card statements. Use for any question or change about James's money. Read life-hub first for connection and rules.
---

# Finances (ERPNext)

One company holds everything; get its name with `list_documents` `Company` (there is one). Currency USD.
Double-entry: every entry balances, debits = credits.

## Chart of accounts (look names up, never guess)

Account names end in ` - <company abbr>`. List leaves with `list_documents` `Account`,
filters `{"company": <company>, "is_group": 0}`, fields `["name","parent_account","root_type","account_type"]`.

| Kind | Where | Increases with |
|---|---|---|
| Checking, savings, wallets | under `Bank Accounts` (account_type Bank) | debit |
| Credit cards | under `Credit Cards` (a liability group) | credit (a purchase) |
| Spending categories | under `Living Expenses`: two levels, e.g. `Food` → `Groceries`, `Dining Out` | debit |
| Income | under `Personal Income` | credit |
| Money owed back to James (work expenses) | `Reimbursements Receivable` | debit |
| Unclear movements awaiting review | `Transfers & Movements Under Review` | — |

Categories follow the BLS Consumer Expenditure areas: Food, Housing & Utilities, Transportation, Travel,
Shopping, Health & Fitness, Entertainment & Activities, Personal & Professional, Gifts & Donations,
Bank Fees & Interest, Uncategorized. Add a new leaf only when asked; prefer an existing one.

## Recording a transaction: one Journal Entry

`create_document` `Journal Entry`:
- `company`, `posting_date`, `voucher_type`: `Bank Entry` (bank side is a bank account) or
  `Credit Card Entry` (card), `Journal Entry` otherwise.
- `cheque_no` = a stable reference (`<source>:<id>`, e.g. the bank's transaction id) and `cheque_date` =
  posting date. **Before creating, search `cheque_no` to avoid duplicates.**
- `user_remark`: `"<payee> — <what it was>"` plus anything worth keeping.
- `accounts` (child rows): positive `debit` or `credit` in USD, one side each:

| Event | Debit | Credit |
|---|---|---|
| Card purchase $42 groceries | Groceries 42 | the card 42 |
| Debit-card / checking purchase | expense | the checking account |
| Salary deposit | checking | Salary |
| Pay the card from checking | the card | checking |
| Move between own accounts | destination | source |
| Refund to a card | the card | the original expense |
| Work expense to be reimbursed | Reimbursements Receivable | the card |

Then submit it (`call_document_method` `submit`) — unsubmitted entries do not hit reports. Submit only what
James asked to record; for anything inferred, leave it draft and say so. To fix a submitted entry: `cancel`, then
create a corrected one (amend); never delete submitted entries.

## Reading

Run reports with `call_method` `frappe.desk.query_report.run`, `report_name` + `filters` (JSON):
- **Balances now:** `Trial Balance` or `General Ledger` with `{"company": ..., "from_date": ..., "to_date": ...,
  "account": [...]}`. `Trial Balance` needs `fiscal_year` too; its rows carry `closing_debit`/`closing_credit`
  per account (a card's balance owed is its `closing_credit`).
- **Spending by category / month:** `Profit and Loss Statement`, `{"company": ..., "period_start_date": ...,
  "period_end_date": ..., "periodicity": "Monthly", "filter_based_on": "Date Range"}`.
- **One category's transactions:** `General Ledger` filtered by `account`, `group_by` `Group by Voucher (Consolidated)`.
- **Against budget:** `Budget Variance Report`, `{"company": ..., "from_fiscal_year": ..., "to_fiscal_year": ...,
  "period": "Monthly", "budget_against": "Cost Center"}`.

Report rows are long; summarise (totals, top 5, changes vs last month) rather than pasting them.

## Budgets

A `Budget` covers **one** expense account: `budget_against` `Cost Center` (the company's main cost center),
`account`, `from_fiscal_year`/`to_fiscal_year`, `budget_amount` (annual), `distribution_frequency` `Monthly`,
`distribute_equally` 1, `applicable_on_booking_actual_expenses` 1 with
`action_if_accumulated_monthly_budget_exceeded` `Warn`. Submit it. Propose amounts from the last 3–6 months of
actuals and confirm before creating several.

## Importing statements

Preferred path, for new data: bank/card CSV → `Bank Statement Import` into `Bank Transaction`s on the
matching `Bank Account`, then `Bank Transaction Rule`s (description contains/regex → account) categorise them
and the Bank Reconciliation Tool turns them into entries. When writing entries directly from a statement, use
`cheque_no` `<bank>:<transaction id>` so a re-run skips what exists, and report counts and totals before
submitting.

## Fiscal years

Calendar years. ERPNext creates next year's shortly before year end; if a date falls outside every
`Fiscal Year`, create that year (`year_start_date`/`year_end_date`) before posting.
