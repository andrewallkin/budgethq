# External Investec API

HTTP API for external tools to read the connected Investec profile and to queue a transfer or payment. Reads return Investec's JSON. A transfer or payment is queued here and stays pending until it is approved in Telegram.

All endpoints use the same two `bhq_` keys as the other external APIs. They act for the user who owns the key, using that user's stored Investec credentials.

One rule to know up front:

- **Queue, then Telegram.** `POST` transfers and payments do not move money. They return a pending movement. Money moves only after the Telegram approval on that movement. A pending response is not a completed payment.

---

## Authentication

| Key | Scope | Use it for |
|-----|-------|------------|
| **Read-only** | `GET` endpoints only. A transfer or payment returns `403 Forbidden` | Account, balance, transaction, profile, and beneficiary reads, and checking a movement |
| **Full-access** | Everything, including `POST` | Queueing a transfer or payment |

1. Log in to BudgetHQ.
2. Open **Settings**.
3. Under **Full-access API key** or **Read-only API key**, click **Generate key**.
4. Copy the key immediately. It is shown once and cannot be retrieved later.

Send the key on every request:

```http
Authorization: Bearer bhq_YOUR_KEY_HERE
```

- Only keys starting with `bhq_` are accepted.
- JWT login tokens are **not** accepted on these routes.
- The ChatGPT MCP server does not use this key. It signs in with OAuth and calls these same route functions for the signed-in user.

### Errors

| Status | Meaning |
|--------|---------|
| `401 Unauthorized` | Missing header, invalid key, or revoked key |
| `403 Forbidden` | Transfer or payment called with the read-only key |
| `400 Bad Request` | Investec credentials are not stored, Telegram is not connected, or the transfer/payment body is invalid |
| `404 Not Found` | Movement id does not belong to this user |
| `502 Bad Gateway` | The movement was stored, then the Telegram approval message could not be sent. The movement status is `failed` |

---

## Base URL

Production:

```
https://<your-domain>/api/external/investec
```

**In-app documentation:** open [`/api/external/investec/docs`](/api/external/investec/docs) (markdown, no auth required).

Investec credentials are saved in **Settings**, separate from the `bhq_` key. Reads and movements fail with `400` until a client id, client secret, and Investec API key are stored.

---

## Reads

Each GET forwards its query string to the matching Investec Private Bank call and returns Investec's status code and JSON body. These work with the read-only key.

| Method | Path | Investec call |
|--------|------|----------------|
| `GET` | `/accounts` | `/za/pb/v1/accounts` |
| `GET` | `/accounts/{account_id}/balance` | `/za/pb/v1/accounts/{account_id}/balance` |
| `GET` | `/accounts/{account_id}/transactions` | `/za/pb/v1/accounts/{account_id}/transactions` |
| `GET` | `/accounts/{account_id}/pending-transactions` | `/za/pb/v1/accounts/{account_id}/pending-transactions` |
| `GET` | `/profiles` | `/za/pb/v1/profiles` |
| `GET` | `/profiles/{profile_id}/accounts` | `/za/pb/v1/profiles/{profile_id}/accounts` |
| `GET` | `/profiles/{profile_id}/accounts/{account_id}/authorisation-setup` | authorisation setup for that account |
| `GET` | `/profiles/{profile_id}/accounts/{account_id}/beneficiaries` | beneficiaries for that account |
| `GET` | `/beneficiaries` | `/za/pb/v1/accounts/beneficiaries` |
| `GET` | `/beneficiary-categories` | `/za/pb/v1/accounts/beneficiarycategories` |

`GET /beneficiary-categories` accepts `profileId`. When it is omitted, BudgetHQ uses the default Investec profile, or the first profile when none is marked default.

---

## Stored sync

These endpoints ingest Investec data into BudgetHQ. They are separate from the live Investec proxy reads above.

| Method | Path | Key | Purpose |
|--------|------|-----|---------|
| `POST` | `/sync` | full-access | Sync accounts (optional) and posted/pending transactions. Optional body: `{ "account_ids": [1], "include_balances": true, "from_date": "2026-07-01", "to_date": "2026-12-25" }` or `{ "months": 6 }` |
| `GET` | `/sync/status` | read-only | Per-account `last_synced` and `balance_updated_at` |

`POST /sync` enforces a 60-second per-user cooldown and a single-flight lock. A second call inside that window returns `429` with `Retry-After` and does not call Investec.

Without a date range, sync uses the normal recent window (`last_synced` minus 7 days, or 180 days on first sync). `from_date`/`to_date` (`YYYY-MM-DD`) or `months` (1–12) fetch that range for backfills. Invalid, reversed, future, or longer-than-12-month ranges return `400`. Each account result includes `new_transactions`, `categorized`, and `skipped_collisions`.

### Re-issued transactions

Investec sometimes re-issues a transaction with a new id, date or description. Sync matches on Investec's id, amount, direction, dates, posted order and running balance, and never on the description. `INVESTEC_SYNC_MERGE_MODE` controls what happens when exactly one stored row fits:

- `log_only` (default): logs the match and still inserts the new row, so duplicates remain possible.
- `apply`: updates the stored row. Category, notes, links and the hidden flag are kept.

If several stored rows fit, sync never picks one. It logs a warning.

### Reconciliation

**Required query parameters** (no defaults — omit any of them and you get `422`):

| Parameter | Format |
|-----------|--------|
| `account_id` | BudgetHQ Investec account id (integer) |
| `from_date` | `YYYY-MM-DD` inclusive start |
| `to_date` | `YYYY-MM-DD` inclusive end |

```
curl -sS -H "X-API-Key: $BUDGETHQ_API_KEY" \
  "$BASE/api/external/investec/reconcile?account_id=1&from_date=2026-11-01&to_date=2027-01-01"
```

Works with the read-only key and writes nothing. The range can't exceed 12 months or end in the future.

| Field | Meaning |
|-------|---------|
| `in_sync` | Nothing is missing or extra, every running balance matches, and the latest balance matches when it could be compared |
| `feed_count`, `db_count` | Posted transactions at Investec, and visible ones in BudgetHQ |
| `missing_from_budgethq` | In the feed but not stored, or only stored as hidden |
| `extra_in_budgethq` | Visible in BudgetHQ but not in the feed, usually a duplicate |
| `running_balance_mismatches` | Matched rows whose stored running balance differs. Makes `in_sync` false |
| `hidden_duplicate_pairs` | A visible row, its hidden duplicate, and `final_id_held_by`: `visible`, `hidden` or `null` |
| `ambiguous_matches` | Feed rows with several possible stored rows |
| `ambiguous_payments` | Payments that could have gone to more than one of the user's accounts, with the possible `candidates`. Nothing is chosen; see [receiving account](external-budget-transactions-api.md#patch-transactionsidreceiving-account). Doesn't affect `in_sync` |
| `accounts_without_type` | Every account the user hasn't given a type: `[{source, account_id, account_name}]`, where `source` is `investec` or `manual`. Doesn't affect `in_sync` |
| `latest_balance_match` | Newest stored running balance against the live balance. `null` unless the range ends today |

### Account types

| Method | Path | Key | Purpose |
|--------|------|-----|---------|
| `GET` | `/account-settings` | read-only | BudgetHQ account ids, names, `is_primary`, `is_active`, `account_type` and `is_emergency_fund_account`. Doesn't call Investec |
| `PATCH` | `/account-settings/{account_id}` | full-access | Body fields (all optional): `account_type` (`transactional`, `savings` or `loan`), `is_emergency_fund_account` (boolean), `is_primary`, `is_active`, `reference_name` |

`account_type` is `null` until the user sets it, here or on the Accounts page. Ask the user; never work it out from an account's name. Until it is set, the account isn't treated as a loan, so payments into it may not count as Loan Repayment.

Setting `is_emergency_fund_account` to `true` marks that Investec savings account as the user's emergency fund (only one at a time). It must be combined with `account_type` `savings`. Setting it to `false` clears the flag on that account.

Money paid into a `loan` account counts as spending. Changing a type updates the current and future periods, never saved ones. The primary account is always `transactional`.

---

## Movements

Transfers and payments require the full-access key, stored Investec credentials, and a connected Telegram bot (**Settings**). Each request queues exactly one movement. The row expires 15 minutes after it is created.

A successful queue returns `202 Accepted`:

```json
{
  "id": 15,
  "status": "pending",
  "kind": "transfer",
  "expires_at": "2026-11-23T10:15:00+00:00"
}
```

`investec_response` is included only after Investec has answered. Check the same object with the read-only or full-access key:

```
GET /api/external/investec/movements/{movement_id}
```

`status` moves through `pending`, then `approved` or `rejected` from Telegram. Later values are `sent`, `needs_authorisation`, `expired`, and `failed`. `pending` means the money has not moved.

Send `Idempotency-Key` when retrying. The same key for the same user returns the existing movement with `200 OK` instead of queueing another one.

### Transfer between your own accounts

```
POST /api/external/investec/accounts/{account_id}/transfers
```

`transferList` must contain exactly one item. `beneficiaryAccountId` must be another of your own Investec accounts. `amount` is required.

```json
{
  "transferList": [
    {
      "beneficiaryAccountId": "destination-account-id",
      "amount": "100.00",
      "myReference": "From Daily",
      "theirReference": "To Savings"
    }
  ]
}
```

### Pay an existing beneficiary

```
POST /api/external/investec/accounts/{account_id}/payments
```

`paymentList` must contain exactly one item. `beneficiaryId` must already exist on the Investec profile. `amount` is required.

```json
{
  "paymentList": [
    {
      "beneficiaryId": "beneficiary-id",
      "amount": "100.00",
      "myReference": "Rates",
      "theirReference": "November"
    }
  ]
}
```

---

## Related

- [External Budget & Transactions API](external-budget-transactions-api.md) — stored transactions, categories, and covers. That API does not call Investec live and cannot queue a payment.
- [External Investments API](external-investments-api.md) — investment sleeve balances.
- [External Manual Accounts API](external-manual-accounts-api.md) — balance-only accounts that are not Investec accounts.
