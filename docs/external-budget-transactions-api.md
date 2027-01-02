# External Budget & Transactions API

HTTP API for external tools (for example a Grok "Private Banker" bot) to read your BudgetHQ budget and Investec bank transactions, classify them, hide noise, and record which money in covers which purchase — without using the web UI session.

All endpoints return JSON and use the same authentication. They expose **your** data only — scoped to the user who owns the API key.

Three design rules to know up front:

- **Hide, not delete.** The external API cannot delete transactions. Rows you hide survive every Investec sync and can be unhidden at any time — see [Hide, not delete](#hide-not-delete).
- **Dry-run before bulk edits.** `POST /transactions/apply-rules` supports `dry_run: true`; inspect the would-be changes before committing them.
- **Never suggest or guess a cover.** Create one only when the user says what the money was for. There is no matching endpoint.

---

## Authentication

### Create a key

1. Log in to BudgetHQ.
2. Open **Settings**.
3. Under **Full-access API key** or **Read-only API key**, click **Generate key**.
4. Copy the key immediately. It is shown once and cannot be retrieved later.

Keys look like `bhq_…` (long random string). Store them in your integration's secrets — not in source control.

To rotate a key, use **Regenerate key** on that same card. The old key stops working immediately. **Revoke key** disables a key without a replacement.

### Two key scopes

There are two key types, managed separately in Settings:

| Key | Scope | Use it for |
|-----|-------|------------|
| **Read-only** | GET endpoints only. Any write returns `403 Forbidden` | Scheduled routines that only read — for example the **morning snapshot** |
| **Full-access** | Everything, including PATCH / POST / DELETE | Interactive sessions: classify, hide, cover purchases, apply rules |

Send the key on every request:

```http
Authorization: Bearer bhq_YOUR_KEY_HERE
```

- Only keys starting with `bhq_` are accepted.
- JWT login tokens are **not** accepted on these routes.
- Convention: scheduled routines should hold the **read-only** key even if they never write — a leaked routine key then cannot mutate your data. Promote to the full-access key only for interactive classify/link/hide sessions.

### Errors

| Status | Meaning |
|--------|---------|
| `401 Unauthorized` | Missing header, invalid key, or revoked key |
| `403 Forbidden` | Write endpoint called with the read-only key (`This endpoint requires the full-access API key`) |
| `400 Bad Request` | Invalid parameter — bad date, unknown category slug, missing rule target, … |
| `404 Not Found` | Unknown transaction, link, or rule id |
| `409 Conflict` | Duplicate cover: this credit already covers this debit (see `POST /transaction-links`) |

---

## Base URL

Production:

```
https://budgethq.andrewallkin.com/api/external
```

**In-app documentation:** open [`/api/external/budget-transactions/docs`](/api/external/budget-transactions/docs) (this document, served as markdown, no auth required).

Local development (if the backend is exposed on port 8000):

```
http://localhost:8000/api/external
```

---

## Endpoints overview

| Endpoint | Method | Purpose | Key |
|----------|--------|---------|-----|
| `/categories` | GET | Full taxonomy with descriptions | read-only |
| `/budget/summary` | GET | Income, period, expected totals, included/excluded items | read-only |
| `/budget/comparison` | GET | Budget, Extra money in, Spent and Left to spend for a period, by tier and category | read-only |
| `/budget/period/{year}/{month}/pdf` | GET | The same figures and the transactions as a PDF | read-only |
| `/budget/safe-to-spend` | GET | Disposable money left after posted and pending spending | read-only |
| `/budget/period/{year}/{month}/dates` | PATCH/DELETE | Set or clear custom period dates | full-access |
| `/budget/period/{year}/{month}/lines/{line_id}` | PATCH | Update a budget line (`allocation_tier`, `amount`, `excluded`, `transaction_category`, `name`). `404` when the id is not a line of that period's plan (stale id, another period, or another user) | full-access |
| `/transactions` | GET | Filterable transaction list | read-only |
| `/transactions/{id}` | GET | Single transaction | read-only |
| `/transactions/{id}/category` | PATCH | Classify / unclassify | full-access |
| `/transactions/categories` | PATCH | Batch classify (≤100) | full-access |
| `/transactions/{id}/hidden` | PATCH | Hide / unhide | full-access |
| `/transactions/{id}/waiting-for-cover` | PATCH | Keep a debit out of Spent until it is covered | full-access |
| `/transactions/{id}/receiving-account` | PATCH | Say which of the user's accounts a debit went to | full-access |
| `/transactions/{id}/duplicate-warning` | DELETE | Clear a possible-duplicate warning | full-access |
| `/transactions/{id}/splits` | PUT | Replace category splits | full-access |
| `/transactions/{id}/period` | PATCH | Move a row to another budget period | full-access |
| `/pending-transactions` | GET | Stored pending charges and annotations | read-only |
| `/pending-transactions/{pending_key}` | PATCH | Pre-categorise a pending charge, or mark it waiting to be covered | full-access |
| `/pending-transactions/{pending_key}/dismiss` | POST | Dismiss a stale pending hold | full-access |
| `/pending-transactions/{pending_key}/restore` | POST | Restore a dismissed or expired hold (`400` if it already posted) | full-access |
| `/transaction-links` | POST | Create a cover (409 + `existing_link_id` on duplicate) | full-access |
| `/transaction-links/{id}` | PATCH | Change a cover's amount, purchase or credit | full-access |
| `/transaction-links/{id}` | DELETE | Remove a cover | full-access |
| `/transactions/apply-rules` | POST | Run rules over history (dry-run first) | full-access |
| `/rules` | GET/POST | List or create categorisation rules | read-only / full-access |
| `/rules/{id}` | PATCH/DELETE | Update or delete a rule | full-access |

---

## `GET /categories`

The full classification taxonomy — the bot's reference for every category slug used across this API.

### Request

```bash
curl -s "https://budgethq.andrewallkin.com/api/external/categories" \
  -H "Authorization: Bearer bhq_YOUR_KEY"
```

### Response

```json
{
  "categories": [
    {
      "slug": "groceries",
      "label": "Groceries",
      "group": "expense",
      "description": "Food and drink purchased for home — supermarkets, butchers, delis, and fresh produce stores",
      "examples": "Woolworths, Pick n Pay, Checkers, Shoprite",
      "budget_linkable": true
    },
    {
      "slug": "salary",
      "label": "Salary",
      "group": "income",
      "description": "Regular salary, wages, employer payments",
      "examples": "Payroll, employer deposits",
      "budget_linkable": false
    }
  ]
}
```

### Fields

| Field | Description |
|-------|-------------|
| `categories[].slug` | Stable identifier used by every other endpoint |
| `categories[].label` | Display label |
| `categories[].group` | `"income"`, `"expense"`, or `"neutral"` |
| `categories[].description` | What belongs in this category |
| `categories[].examples` | Example merchants / descriptions |
| `categories[].budget_linkable` | `true` when a budget line item can be tagged with this category |

### Notes

- `uncategorized` is included as a neutral pseudo-category (`slug: "uncategorized"`) — it is how the API refers to rows with no category yet.
- `refund` and `transfers` are neutral: they are not income and not spending. Any money into the daily account except `salary` can cover a purchase (see `POST /transaction-links`).
- Only expense categories are meaningful as budget line-item tags; `budget_linkable` tells you which.
- **This endpoint is authoritative** — do not hardcode category lists in your integration. The [category reference](#category-reference) at the bottom of this page is a convenience snapshot.

---

## `GET /budget/summary`

Your monthly budget context: income for the current budget period, the period's date range, expected spending totals, and every budget line item split into included vs excluded.

### Request

```bash
curl -s "https://budgethq.andrewallkin.com/api/external/budget/summary" \
  -H "Authorization: Bearer bhq_YOUR_KEY"
```

### Response

```json
{
  "income": 45000.0,
  "income_payslip_year": 2026,
  "income_payslip_month": 9,
  "income_skipped_additional": true,
  "budget_period_start_day": 22,
  "current_period": {
    "from_date": "2026-09-22",
    "to_date": "2026-10-21"
  },
  "expected_totals": {
    "needs": 18000.0,
    "wants": 6500.0,
    "savings": 12000.0
  },
  "included_items": [
    {
      "type": "needs",
      "name": "Groceries",
      "amount": 7000.0,
      "transaction_category": "groceries",
      "excluded": false
    }
  ],
  "excluded_items": [
    {
      "type": "savings",
      "name": "Emergency pot",
      "amount": 2000.0,
      "transaction_category": "savings",
      "excluded": true
    }
  ]
}
```

### Fields

| Field | Description |
|-------|-------------|
| `income` | Monthly budget income derived from your payslips (ZAR). `null` if no payslip data yet |
| `income_payslip_year` / `income_payslip_month` | Payslip year/month the income figure derives from |
| `income_skipped_additional` | `true` when the latest payslip has bonus, backpay, or commission, so `income` comes from the most recent payslip without those. An expense claim or other reimbursement does not set this |
| `budget_period_start_day` | Day of month the budget period starts (1–31; 1 = calendar month) |
| `current_period.from_date` / `to_date` | Date range of the period containing today (inclusive) |
| `expected_totals` | Sum of **included** line items per type: `needs`, `wants`, `savings` |
| `included_items` | Line items counted against Investec transactions |
| `excluded_items` | Line items deliberately outside Investec tracking |
| `items[].type` | `"needs"`, `"wants"`, or `"savings"` |
| `items[].name` | Line item name |
| `items[].amount` | Budgeted amount |
| `items[].transaction_category` | Category slug the line item is tagged with (`"uncategorized"` when untagged) |
| `items[].excluded` | Always `false` in `included_items`, `true` in `excluded_items` |
| `items[].id` | Stable line id for `PATCH /budget/period/{year}/{month}/lines/{line_id}`. Line ids stay the same through every save — web UI reorders and edits update lines in place, so the id you read today still identifies the same line tomorrow. One exception: if the web page's first save on a period reconciles with a plan created outside the page (for example by this API), that period's lines are re-created with new ids |
| `items[].position` | Display order of the line within its type (`needs`, `wants`, `savings`), starting at 0. `included_items` and `excluded_items` are listed in this order within each type |
| `items[].allocation_tier` | `fixed` or `disposable` |

### Notes

- **Use `current_period` dates as the default date window** for transaction queries — the budget month is usually not the calendar month (see `budget_period_start_day`).
- **Excluded items are deliberate.** They represent money that never flows through the Investec accounts (for example savings pot contributions made elsewhere). They contribute nothing to `expected_totals` and never appear in transaction actuals.
- **Income is payslip-derived, not transaction-derived.** Bonus, backpay, and commission months do not inflate the monthly budget; when one of those was skipped, `income_skipped_additional` is `true`. An expense claim stays in that month's own payslip and does not change `income`.

---

## `GET /budget/comparison`

The four figures for a budget period, by tier and category. Budget Analysis, Home, Safe to spend and the PDF use the same calculation.

```
Left to spend = Budget + Extra money in − Spent
```

- **Budget**: the plan's lines, without excluded ones.
- **Extra money in**: money from outside your accounts that doesn't cover anything, plus what is left of a transfer used as a cover. Salary never counts.
- **Spent**: daily-account purchases after covers, plus payments into a loan account from any of your accounts. Transfers, and debits waiting to be covered, don't count.

```bash
curl -s "https://budgethq.andrewallkin.com/api/external/budget/comparison?period=2027-01" \
  -H "Authorization: Bearer bhq_YOUR_KEY"
```

`period` is the end month, `YYYY-MM`, and defaults to the current period. Other values return `400 period must be YYYY-MM`.

### Response

```json
{
  "period": {"year": 2027, "month": 1, "from_date": "2026-12-20", "to_date": "2027-01-19", "custom": false},
  "frozen": false,
  "is_current": true,
  "budget": 40602.78,
  "extra_money_in": 0.0,
  "spent": 14003.92,
  "left_to_spend": 26598.86,
  "waiting_for_cover_total": 0.0,
  "waiting_for_cover": [],
  "covers_total": 27375.0,
  "upcoming_committed_unpaid": 15383.25,
  "tiers": {
    "fixed": {"budgeted": 23477.78, "extra_money_in": 0.0, "spent": 8094.53, "remaining": 15383.25, "rows": []},
    "disposable": {"budgeted": 17125.0, "extra_money_in": 0.0, "spent": 5909.39, "remaining": 11215.61, "rows": []}
  },
  "rows": [
    {"category_key": "groceries", "label": "Groceries", "budgeted": 6000.0, "actual": 3009.39, "remaining": 2990.61, "tier": "disposable", "transaction_ids": [1490]}
  ],
  "credits": [],
  "spent_by_category": {"groceries": 3009.39},
  "totals": {"budgeted": 40602.78, "spent": 14003.92, "remaining": 26598.86}
}
```

### Fields

| Field | Description |
|-------|-------------|
| `frozen` | `true` for periods before 2027-01. Their figures were saved once and never change |
| `budget`, `extra_money_in`, `spent`, `left_to_spend` | The four figures |
| `waiting_for_cover[]` | `{id, description, date, category, status, amount, covered_amount, uncovered_amount, note}` for each waiting debit |
| `accounts_without_type[]` | `{source, account_id, account_name}` for each account the user still has to give a type. Loan payments may be wrong until this is empty. Tell the user; don't guess. Always empty for saved periods |
| `waiting_for_cover_total` | Sum of their `uncovered_amount` |
| `covers_total` | Covers on this period's debits only, not a lifetime total |
| `upcoming_committed_unpaid` | Fixed budget not spent yet |
| `tiers.fixed`, `tiers.disposable` | The figures per tier, with that tier's category `rows`. Extra money in belongs to `disposable` |
| `rows[]` | One row per category with a budget or spending. `actual` is after covers. `tier` is `fixed`, `disposable` or `mixed` |
| `credits[]` | Money in, with `covered_amount`, `extra_money_in` and the purchases it covers in `expenses[]` |
| `totals` | The older names for `budget`, `spent` and `left_to_spend` |

### Notes

- Removed endpoints: `PATCH /transactions/{id}/funding` and `GET /transactions/{id}/link-candidates` return `404`. Funding fields on splits and pending charges return `400` unless they are `null`. Use [covers](#post-transaction-links) and `waiting_for_cover` instead.
- The old `refunds` object is gone. Use `extra_money_in`, `covers_total` and `credits`.
- A cover counts in its **debit's** period, whenever the money arrived.
- In a saved period, total `spent` is before refunds while the tier and category figures are after them, because that is what the page showed at the time.
- Hidden transactions never count.

---

## `GET /budget/period/{year}/{month}/pdf`

One budget period as a PDF: the four figures, categories, covers, waiting debits and transactions. The website downloads the same file. Works with the read-only key and returns `budgethq-2027-01.pdf`.

```bash
curl -sOJ "https://budgethq.andrewallkin.com/api/external/budget/period/2027/1/pdf" \
  -H "Authorization: Bearer bhq_YOUR_KEY"
```

Saved periods show their saved figures. Their transaction list shows the rows as they are now.

---

## `GET /transactions`

Filterable, paginated transaction list. Newest first.

### Request

```bash
curl -s "https://budgethq.andrewallkin.com/api/external/transactions?from_date=2026-09-22&to_date=2026-10-21&limit=50" \
  -H "Authorization: Bearer bhq_YOUR_KEY"
```

Repeatable category filter:

```bash
curl -s "https://budgethq.andrewallkin.com/api/external/transactions?category=refund&category=reimbursements" \
  -H "Authorization: Bearer bhq_YOUR_KEY"
```

### Query parameters

| Parameter | Required | Description |
|-----------|----------|-------------|
| `from_date` | No | `YYYY-MM-DD`, inclusive |
| `to_date` | No | `YYYY-MM-DD` — the whole day is included |
| `category` | No | Category slug; repeatable to match any of them. The special value `uncategorized` matches rows with no category |
| `transaction_type` | No | `DEBIT` or `CREDIT` |
| `status` | No | `POSTED` or `PENDING` |
| `search` | No | Case-insensitive substring match on description |
| `account_id` | No | Restrict to one Investec account id |
| `include_transfers` | No | Optional. When omitted, defaults to `true` if `category` includes `transfers`, `search` is non-empty, or `account_id`/`account_ids` targets a non-primary account (for example Normal Savings). Otherwise defaults to `false`. Pass `include_transfers=false` to exclude `category=transfers` rows even then |
| `include_hidden` | No | Default `false` — hidden rows are excluded |
| `hidden_only` | No | Default `false`. When `true`, returns only hidden rows |
| `include_pending` | No | Default `false` — pending rows stay out of the default spending list |
| `limit` | No | 1–500, default `100` |
| `offset` | No | Default `0` |

### Response

```json
{
  "transactions": [
    {
      "id": 1234,
      "investec_uuid": "a1b2c3d4-…",
      "account_id": 7,
      "account_name": "Private Client Account",
      "transaction_type": "DEBIT",
      "amount": -492.9,
      "effective_amount": 492.9,
      "transaction_category": "CardPurchases",
      "status": "POSTED",
      "category": "health_wellness",
      "ai_category_confidence": 0.92,
      "user_corrected": false,
      "hidden": false,
      "description": "DISCOVERY HEALTH",
      "transaction_date": "2026-10-14",
      "has_links": false,
      "linked_credits": [],
      "linked_debits": []
    }
  ],
  "count": 214,
  "hidden_count": 3,
  "filters_applied": {
    "include_transfers": false,
    "include_hidden": false,
    "include_pending": false,
    "hidden_only": false
  }
}
```

### Transaction fields

| Field | Description |
|-------|-------------|
| `id` | BudgetHQ transaction id (use this in PATCH / link endpoints) |
| `investec_uuid` | Investec's stable transaction id |
| `account_id` | Investec account id |
| `account_name` | Display name of the account |
| `transaction_type` | `"DEBIT"` or `"CREDIT"` |
| `amount` | Signed amount — debits are negative, credits positive |
| `effective_amount` | Always positive. The amount left after covers: still to be covered on a debit, still unused on a credit |
| `uncovered_amount` | Same as `effective_amount` |
| `note` | General user note on the transaction (informational only; max 255 characters) |
| `waiting_for_cover`, `waiting_for_cover_note` | The debit stays out of Spent until covered, and why |
| `hidden_reviewed_at` | ISO datetime when a hidden row was triaged with Keep hidden, or `null` if still in the review queue |
| `receiving_account_id`, `receiving_account_source` | Which of the user's accounts a debit went to, and whether that was paired (`auto`) or chosen (`user`). `user` with no id means none of them |
| `possible_duplicate_of_id` | Another row that may be the same transaction, or `null` |
| `transaction_category` | Investec's own type label (`CardPurchases`, `Deposits`, `FeesAndInterest`, …) — not the BudgetHQ category |
| `status` | `"POSTED"` or `"PENDING"` |
| `category` | BudgetHQ category slug; `null` = uncategorized |
| `ai_category_confidence` | 0.0–1.0 confidence for the AI-classified category |
| `user_corrected` | `true` when you/user set the category manually — protects the row from `apply-rules` |
| `hidden` | `true` when hidden via the API or the UI |
| `description` | Raw bank description |
| `transaction_date` | `YYYY-MM-DD` |
| `has_links` | `true` when this row covers, or is covered by, another |
| `linked_credits` | On a debit: credits covering it: `[{link_id, link_type, transaction_id, description, amount}]`. `amount` is the covered amount. Use `link_id` with `PATCH` and `DELETE /transaction-links/{link_id}`. `link_type` is always `offset` and can be ignored |
| `linked_debits` | On a credit: debits it covers, same shape |

### Notes

- `count` is the total number of matching rows **before** pagination; paginate with `limit`/`offset`.
- Results are ordered by `transaction_date` descending (newest first), then by `id` descending. The order is the same on every request, so paging with `limit`/`offset` returns each row exactly once as long as no rows are added, removed or changed between requests.
- Transfers are excluded by default on a general spending list. They are included automatically when you filter to a savings/non-primary account, search, or request `category=transfers`. Pass `include_transfers=false` to force exclusion, or `include_transfers=true` to force inclusion.
- Hidden rows are excluded by default — pass `include_hidden=true` to see them, or `hidden_only=true` to audit only hidden rows. Add `hidden_unreviewed_only=true` with `hidden_only` to list rows still waiting for triage.
- `hidden_count` is the number of **unreviewed** hidden rows matching the same non-hidden filters (rows with `hidden_reviewed_at` set are excluded from this count).
- `filters_applied` reports the effective `include_transfers`, `include_hidden`, and `include_pending` values used for the response.
- Pending charges are stored separately from posted rows. Default lists exclude `status=PENDING` unless `include_pending=true`.
- Splits appear as `splits[]` and `is_split`. They hold categories only.
- `category` and `transaction_category` are different things: filter on `category` (BudgetHQ slug), display `transaction_category` only as bank context.

---

## `GET /transactions/{id}`

Single transaction with the same fields as the list.

### Request

```bash
curl -s "https://budgethq.andrewallkin.com/api/external/transactions/1234" \
  -H "Authorization: Bearer bhq_YOUR_KEY"
```

### Response

One transaction object (same shape as a list row). `404` if the id is not yours or does not exist.

---

## `PATCH /transactions/{id}/category`

Classify or unclassify one transaction (full-access key).

### Request

```bash
curl -s -X PATCH "https://budgethq.andrewallkin.com/api/external/transactions/1234/category" \
  -H "Authorization: Bearer bhq_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"category": "health_wellness"}'
```

### Body

| Field | Description |
|-------|-------------|
| `category` | Valid slug from `/categories`. `""` or `null` unclassifies (row becomes Uncategorized). Unknown slugs → `400` |

### Response

The updated transaction payload (same shape as `GET /transactions/{id}`).

### Notes

- Sets `user_corrected: true`. These corrections feed BudgetHQ's self-learning rules, and `apply-rules` will never overwrite them.
- A payment into a loan account is always `loan_repayment`. Another category returns `400`; change its receiving account first.
- `404` if the transaction is not yours.

---

## `PATCH /transactions/categories`

Batch classification — up to 100 updates per call (full-access key).

### Request

```bash
curl -s -X PATCH "https://budgethq.andrewallkin.com/api/external/transactions/categories" \
  -H "Authorization: Bearer bhq_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"updates": [
    {"id": 1234, "category": "health_wellness"},
    {"id": 1235, "category": ""},
    {"id": 9999, "category": "groceries"}
  ]}'
```

### Body

| Field | Description |
|-------|-------------|
| `updates` | 1–100 items of `{id, category}`. Same category semantics as the single PATCH. `0` or `>100` items → `400` |

### Response

```json
{
  "results": [
    {"id": 1234, "status": "ok", "transaction": { "…": "…" }},
    {"id": 1235, "status": "ok", "transaction": { "…": "…" }},
    {"id": 9999, "status": "error", "detail": "Transaction not found"}
  ]
}
```

### Notes

- Per-item results: `status: "ok"` rows carry the updated `transaction`; `status: "error"` rows carry a `detail` message. One bad id does not fail the batch.
- Check the per-item `error` results before reporting success — partial failure is normal for stale ids.

---

## `PATCH /transactions/{id}/note`

Set or clear the general transaction note (full-access key). Informational only — never changes budget figures, category, or covers.

```bash
curl -s -X PATCH "$BASE/api/external/transactions/1234/note" \
  -H "Authorization: Bearer $BUDGETHQ_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"note": "Paid from Irregular Costs GoalSave"}'
```

Send `"note": null` or `""` to clear. Notes longer than 255 characters return `422`.

## `PATCH /transactions/notes`

Batch note updates (1–100 items): `{ "updates": [{ "id": 1234, "note": "…" }] }`. Same per-item ok/error shape as `PATCH /transactions/categories`.

## `POST /transactions/hidden/review`

Triage hidden rows without changing budget figures (full-access key).

| Field | Description |
|-------|-------------|
| `action` | `keep_hidden` marks reviewed (`hidden_reviewed_at` set); `restore` unhides and clears reviewed |
| `transaction_ids` | Optional list of ids; omit to apply to **all unreviewed hidden** rows |

MCP: `review_hidden_transactions`, `patch_transaction_note`, `patch_transaction_notes`.

---

## `PATCH /transactions/{id}/hidden`

Hide or unhide a transaction (full-access key). This is the API's only "remove from view" — see [Hide, not delete](#hide-not-delete).

### Request

```bash
curl -s -X PATCH "https://budgethq.andrewallkin.com/api/external/transactions/1234/hidden" \
  -H "Authorization: Bearer bhq_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"hidden": true}'
```

### Body

| Field | Description |
|-------|-------------|
| `hidden` | `true` to hide, `false` to unhide. Anything else → `400` |

### Response

The updated transaction payload.

### Notes

- Hidden rows disappear from listings, Budget Analysis, and budget actuals (unless `include_hidden=true`), and stay hidden across every Investec sync.
- Setting `hidden: true` on a row that is already hidden and reviewed leaves `hidden_reviewed_at` unchanged. The first hide clears `hidden_reviewed_at` so the row returns to the triage queue. Unhiding always clears `hidden_reviewed_at`.
- Unhide with `hidden: false` or the **Show hidden** toggle in the Banking transactions list.

---

## `PATCH /transactions/{id}/waiting-for-cover`

Keep a daily-account debit out of Spent and Safe to spend until money arrives for it (full-access key). Fully covering it clears the marker. Clearing it yourself after a partial cover counts the rest as Spent.

```bash
curl -s -X PATCH "https://budgethq.andrewallkin.com/api/external/transactions/1234/waiting-for-cover" \
  -H "Authorization: Bearer bhq_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"waiting_for_cover": true, "note": "Keean owes R200"}'
```

For a pending charge, send `waiting_for_cover` and `waiting_for_cover_note` to `PATCH /pending-transactions/{pending_key}`. They carry over when it posts.

There are two notes on a pending charge: `note` is the general note, and `waiting_for_cover_note` says who or what will cover it. `PATCH /transactions/{id}/waiting-for-cover` only sets the cover note and accepts either name.

## `GET /pending-transactions`

Lists active pending holds and their annotations (read-only key).

| Query param | Default | Description |
|-------------|---------|-------------|
| `include_dismissed` | `false` | When `true`, include dismissed holds that can be restored in `pending`, plus `dismissed_restore_count` for the UI link. Active `pending` holds are always returned. Expired holds are omitted. |

Response shape:

```json
{
  "pending": [
    {
      "pending_key": "…",
      "status": "pending",
      "description": "MERCHANT NAME",
      "amount": -424.28,
      "waiting_for_cover": false,
      "note": null
    }
  ],
  "dismissed_restore_count": 1
}
```

Dismissed holds keep `description` and `amount` in the payload even though the temporary pending row is removed from the ledger. Holds dismissed before snapshot fields existed may return `null` for those fields.

Sync expires dismissed holds the same way as active pending ones when they fall out of the Investec pending feed or age past `pending_hold_expiry_days`. `dismissed_restore_count` counts only non-expired dismissed holds. `POST /pending-transactions/{pending_key}/restore` returns `400` when the annotation is already `applied` (the charge posted); restoring an already-active `pending` hold is a no-op.

When a dismissed hold and a live pending hold from the same merchant could match a posting, the live hold wins and its category, note, and waiting state carry over.

When a second identical same-day hold appears in the pending feed after an earlier one posted, it may reuse the same `pending_key`; sync reopens the annotation as `pending` so it counts in Safe to spend again.

If Investec lists the same charge as both `POSTED` and `PENDING` in one feed, sync ingests the posting first (annotations apply, pending rows drop), then processes pending holds; reopening an `applied` annotation for a still-pending feed row can temporarily count that amount twice until the hold clears. BudgetHQ does not deduplicate that bank quirk.

To list debits still waiting, use `GET /transactions?waiting_for_cover=true`. `false` lists everything else.

---

## `PATCH /transactions/{id}/receiving-account`

BudgetHQ pairs money moved between the user's own accounts by amount and date (within one day). A payment into a **loan** account becomes `loan_repayment` and counts once as Spent. Any other move is `transfers`. Descriptions are never used.

When more than one pairing fits, nothing is chosen and the payment appears in `ambiguous_payments` on the [reconcile endpoint](external-investec-api.md#reconciliation). Ask the user, then set it (full-access key):

| Body | Meaning |
|------|---------|
| `{"account_id": 4}` | The money went to this account (BudgetHQ id, from `GET /investec/account-settings`) |
| `{"account_id": null}` | It went to none of the user's accounts |
| `{"automatic": true}` | Let BudgetHQ pair it again |

Only posted debits from 2027-01 onwards can change.

---

## `POST /transaction-links`

Create a cover: money in that pays for all or part of a purchase (full-access key). One credit can cover several debits, and several credits can cover one debit. Only do this when the user says so.

### Request

```bash
curl -s -X POST "https://budgethq.andrewallkin.com/api/external/transaction-links" \
  -H "Authorization: Bearer bhq_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"debit_transaction_id": 1234, "credit_transaction_id": 456, "amount": 300.0}'
```

### Body

| Field | Required | Description |
|-------|----------|-------------|
| `debit_transaction_id` | Yes | The purchase, a `DEBIT` on the daily account |
| `credit_transaction_id` | Yes | Any money into the daily account except `salary`, including transfers from your own savings |
| `amount` | No | Amount covered. Defaults to whatever still fits on both sides: `min(credit remaining, debit remaining)` |

### Response

```json
{
  "link_id": 789,
  "debit_transaction_id": 1234,
  "credit_transaction_id": 456,
  "amount": 300.0
}
```

### Notes

- **Duplicate pair → `409` with `existing_link_id`.** If the same credit→debit pair already has a cover you get:

  ```json
  {
    "detail": {
      "detail": "This credit is already linked to this debit",
      "existing_link_id": 789
    }
  }
  ```

  This is **safe to retry**: if a create request times out, do not assume failure — retry it. A second attempt either creates the link or returns `409` + `existing_link_id`, never a duplicate. Inspect the pair afterwards via `GET /transactions/{id}` (`has_links` / `linked_credits` / `linked_debits`).
- Requesting more than the unallocated credit or debit remaining → `400`.
- A cover lowers the debit's `effective_amount` and its category's spending in the debit's period.
- `link_type` is still accepted from older callers and ignored.

---

## `PATCH /transaction-links/{link_id}`

Change a cover (full-access key). Send any of `amount`, `debit_transaction_id` and `credit_transaction_id`. The same limits apply as when creating one.

---

## `DELETE /transaction-links/{link_id}`

Remove a cover (full-access key).

### Request

```bash
curl -s -X DELETE "https://budgethq.andrewallkin.com/api/external/transaction-links/789" \
  -H "Authorization: Bearer bhq_YOUR_KEY"
```

### Response

`204 No Content` on success; `404` if the id is not yours.

### Notes

- The purchase counts in full again, and the credit is free to use or counts as Extra money in.
- The transactions themselves don't change.

---

## `POST /transactions/apply-rules`

Run your saved categorization rules over historical transactions (full-access key). **Always dry-run first.**

### Request

Dry run over a date window:

```bash
curl -s -X POST "https://budgethq.andrewallkin.com/api/external/transactions/apply-rules" \
  -H "Authorization: Bearer bhq_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"from_date": "2026-10-14", "to_date": "2026-10-17", "dry_run": true}'
```

Then commit, scoped to one rule:

```bash
curl -s -X POST "https://budgethq.andrewallkin.com/api/external/transactions/apply-rules" \
  -H "Authorization: Bearer bhq_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"rule_id": 12, "from_date": "2026-10-14", "to_date": "2026-10-17", "dry_run": false}'
```

### Body

| Field | Required | Description |
|-------|----------|-------------|
| `rule_id` | One of `rule_id` **or** a date range | Run only this rule (`404` if it is not yours) |
| `from_date` / `to_date` | One of `rule_id` **or** a date range | `YYYY-MM-DD`; `to_date` is inclusive. Omitting both and giving no `rule_id` → `400` |
| `dry_run` | No | Default `false`. `true` reports would-be changes without writing anything |

Without `rule_id`, **all active rules** run (highest priority first). Hidden rows, own-account moves and loan payments are never touched.

### Response (dry run)

```json
{
  "matched": 3,
  "changed": 0,
  "skipped_user_corrected": [
    {"id": 1101, "description": "WOOLWORTHS SANDTON"}
  ],
  "changes": [
    {
      "id": 1207,
      "description": "REFUND 49290 DISCOVERY",
      "old_category": "uncategorized",
      "new_category": "refund"
    }
  ]
}
```

### Response (real run)

Same shape, with `changed` equal to the number of rows actually updated and `changes` emptied (the work is done). Each applied row gets `ai_category_confidence: 1.0`.

### Fields

| Field | Description |
|-------|-------------|
| `matched` | Transactions a rule would change |
| `changed` | Actually written (always `0` on a dry run) |
| `skipped_user_corrected` | `[{id, description}]` — rows you corrected by hand. **Never modified by rules** |
| `changes` | `[{id, description, old_category, new_category}]` — populated only on a dry run |

### Notes

- **Dry-run first, every time.** Review `changes` and `skipped_user_corrected`, then re-send with `dry_run: false`.
- Rules themselves are managed in the Banking UI — this endpoint only executes them; there is no rule CRUD over the API.
- Example: a CREDIT-only rule matching description `REFUND` applied to credits dated 14–17 Oct 2026 will catch `REFUND 49290 …` style credits — but not Discovery medical-aid refunds (see the DISC MEMB note below).

---

## Worked Grok examples

### "How much did I spend on eating out this month?"

1. `GET /budget/summary` — read `current_period.from_date`/`to_date` (the budget month is usually not the calendar month) and `income`.
2. `GET /budget/comparison` — find the `dining_takeaways` row and report `actual` against `budgeted` and `remaining` (negative = over).

```bash
KEY="bhq_YOUR_KEY"
BASE="https://budgethq.andrewallkin.com/api/external"

curl -s "$BASE/budget/summary" -H "Authorization: Bearer $KEY" | jq .
curl -s "$BASE/budget/comparison" -H "Authorization: Bearer $KEY" | jq '.rows[] | select(.category_key == "dining_takeaways")'
```

### "What's unclassified?"

Use the period dates from `/budget/summary` as the window:

```bash
curl -s "$BASE/transactions?category=uncategorized&from_date=2026-09-22&to_date=2026-10-21" \
  -H "Authorization: Bearer $KEY" | jq .
```

Offer to classify each row via `PATCH /transactions/{id}/category` (or batch via `PATCH /transactions/categories`).

### "That R675 from savings was for the cleaner"

```bash
# The user named both sides, so find them and create the cover
curl -s -X POST "$BASE/transaction-links" \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"debit_transaction_id": 1477, "credit_transaction_id": 1482, "amount": 675}' | jq .
```

- On a timeout, **retry**: a duplicate pair returns `409` with `existing_link_id` instead of creating a second cover.
- To list money in that isn't used yet, read `credits[]` from `/budget/comparison` and ask the user what it was for. Don't suggest matches.

### Bulk classification

```bash
curl -s -X PATCH "$BASE/transactions/categories" \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"updates": [
        {"id": 1234, "category": "health_wellness"},
        {"id": 1235, "category": "transport"},
        {"id": 9999, "category": "groceries"}
      ]}' | jq .
```

Check `results[]`: `status: "ok"` rows are done; `status: "error"` rows failed (e.g. `Transaction not found`) — report them individually, do not assume the whole batch failed or succeeded.

### Rules: dry-run first, and the DISC MEMB gotcha

- A typical user rule is **CREDIT-only, description contains `REFUND`** → `refund`. It matches descriptions like `REFUND 49290 DISCOVERY`.
- **`DISC MEMB` descriptions (Discovery medical aid) do not contain the word `REFUND`** — that rule will never match them. A separate `reimbursements` rule for `DISC MEMB` credits is the user's to create in the Banking UI (rules are not creatable over this API). Say so when you spot `DISC MEMB` credits.
- Bot convention: always `POST /transactions/apply-rules` with `dry_run: true`, show the user the `changes` and `skipped_user_corrected` lists, then apply with `dry_run: false` on confirmation.

Example Grok prompt context:

```
You are my Private Banker. Use the BudgetHQ external API at
https://budgethq.andrewallkin.com/api/external with my read-only key for
reading (summary, comparison, transactions, PDF) and my
full-access key only when I explicitly ask to classify, hide, cover, or
apply rules. Never suggest what a credit covers; ask me. Never delete anything — hide instead. Dry-run apply-rules
before applying. Remember DISC MEMB credits need a reimbursements rule;
the REFUND rule will not catch them.
```

---

## Hide, not delete

The external API has **no delete endpoint for transactions** — a bot cannot remove your transaction history, by design.

- Hiding (`PATCH /transactions/{id}/hidden` with `hidden: true`) marks the row hidden.
- **Hidden rows survive every Investec sync.** The sync only inserts newly-seen transactions and never re-creates or cleans up existing rows, so a hidden row stays hidden until you unhide it.
- Hidden rows are excluded from listings, Budget Analysis, and `/budget/comparison` actuals unless `include_hidden=true` is passed.
- Unhide via `PATCH /transactions/{id}/hidden` with `hidden: false`, or the **Show hidden** toggle in the Banking transactions list.

---

## Category reference

`GET /categories` is **authoritative** — the table below is a convenience snapshot (slug, label, one-line description).

| Slug | Label | Description |
|------|-------|-------------|
| `salary` | Salary | Regular salary, wages, employer payments |
| `side_income` | Side Income | Freelance income, consulting fees, side jobs |
| `investment_income` | Investment Income | Dividends, interest received, rental income |
| `reimbursements` | Reimbursements | Travel per diems, expense claims, friends paying you back for costs you fronted |
| `other_income` | Other Income | Gifts received, bonuses, miscellaneous windfall credits |
| `groceries` | Groceries | Food and drink purchased for home — supermarkets, butchers, delis, fresh produce stores |
| `household_home` | Household & Home | Recurring home costs — electricity, cleaning services, garden supplies, homeware (infrequent repairs → `irregular`) |
| `dining_takeaways` | Dining & Takeaways | Food or drink consumed out of home — restaurants, coffee shops, takeaways, Uber Eats, bar tabs |
| `shopping_clothing` | Shopping & Clothing | Retail purchases for personal use — clothing, accessories, homeware décor, online shopping (Takealot, Temu) |
| `travel_accommodation` | Travel & Accommodation | Trip-related costs — Airbnb, hotels, travel bookings outside daily commuting |
| `entertainment` | Entertainment | Events and leisure — concert tickets, Webtickets, sports events, social outings (gifts → `irregular`) |
| `health_wellness` | Health & Wellness | Physical health and body maintenance — physio, pharmacy, doctor visits, personal care products |
| `bills` | Bills | Fixed essential obligations — levies, rates, insurance premiums, medical aid, bank charges |
| `subscriptions` | Subscriptions | Monthly digital and membership services — streaming, phone contracts, gym, software (yearly renewals → `irregular`) |
| `transport` | Transport | Getting around — fuel, Uber, parking, tolls (servicing, tyres, licence discs → `irregular`) |
| `savings` | Savings | Money put to work — TFSA, retirement annuity, unit trusts, investment contributions |
| `loan_repayment` | Loan Repayment | Debt servicing — bond repayments, personal loans, vehicle finance instalments |
| `donations` | Donations | Charitable giving: donations to charities, NGOs, fundraisers, sponsorships and religious giving. Gifts to people you know stay in Irregular |
| `irregular` | Irregular | Necessary costs without a monthly pattern — vehicle maintenance, yearly renewals, gifts to people you know (assign these yourself; new transactions stay uncategorized until you do) |
| `refund` | Refund | Merchant refunds, cashbacks, money back from retailers |
| `transfers` | Transfers | Money movements between your own accounts |
| `uncategorized` | Uncategorized | Not yet categorized |

---

## `GET /budget/safe-to-spend`

Returns the remaining disposable budget for the current period:

- `disposable_budget`
- `extra_money_in`
- `posted_disposable_spend`, after covers
- `pending_disposable_spend` (dismissed and expired holds excluded)
- `upcoming_committed_unpaid` (fixed budget not spent yet, shown separately)
- `waiting_for_cover` and `waiting_for_cover_total`, posted and pending, which aren't subtracted
- `safe_to_spend` = disposable budget + extra money in − posted disposable spend − pending disposable spend
- `days_left_in_period`

This figure never reads Investec available balance or overdraft.

---

## What is not included

The API is deliberately scoped:

- **No external delete** — the API cannot delete transactions (hide, not delete), but it can remove covers, rules, custom period dates and duplicate warnings.
- **Budget writes are limited** — a full-access key can set custom period dates and patch individual budget lines. Replacing a whole plan still happens in the UI.
- **Rule CRUD is available** — `GET/POST /rules` and `PATCH/DELETE /rules/{id}` let a full-access key manage categorisation rules. `apply-rules` still executes them over history.
- **Pending charges are stored** — `GET /pending-transactions` lists holds ingested by sync. On-demand Investec ingestion lives on the [External Investec API](external-investec-api.md) (`POST /sync`).
- **Manual bank accounts have no transactions** — they are balance-only, so only Investec-linked accounts produce rows here.
- **No pagination guarantees beyond `limit`/`offset`** — no cursors or next-page links; paginate over `from_date`/`to_date` windows.
- No CSV export, no Investec account management (connect/disconnect), no multi-user access — data is scoped to the key's owner. Manual bank accounts (create, balance and type, no delete) are managed via the separate [External Manual Accounts API](external-manual-accounts-api.md).

---

## Related Settings

| Setting | Effect on API |
|---------|----------------|
| Full-access API key (shown under **Full-access API key** in Settings) | Required for all write endpoints; also works on every GET |
| Read-only API key | GET endpoints only; writes return `403` |
| Categorization rules (Banking) | What `apply-rules` executes — including the CREDIT-only `REFUND` rule and the separate `reimbursements` rule for `DISC MEMB` credits |
| Show hidden toggle (Banking transactions list) | Unhide rows hidden via the API |

Key management UI: **Settings → Full-access API key** and **Settings → Read-only API key** (generate / regenerate / revoke; each key value is shown once). The same two keys also work on the [External Investments API](external-investments-api.md), the [External Manual Accounts API](external-manual-accounts-api.md), and the [External Investec API](external-investec-api.md).
