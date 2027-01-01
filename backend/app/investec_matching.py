"""One-to-one matching of an Investec posted feed against stored rows.

Only Investec data fields are compared: native id, amount, direction, dates,
posted order and running balance. Descriptions and references are never read,
because Investec rewrites them after a transaction is first published.

The whole batch is matched at once. A re-issued transaction can only be told
apart from a genuine repeat by looking at what else is in the feed.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional

from .investec_transaction_identity import native_uuid, posted_order

NEAR_DAYS = 2

# Fetching this many extra days means a stored row near the edge of the range
# is missing from the feed only when Investec really no longer returns it.
FEED_OVERLAP_DAYS = 7

NATIVE = "native"
EXACT = "exact"
REISSUED = "reissued"


@dataclass(eq=False)
class _Fields:
    source: Any
    direction: str
    cents: int
    transaction_date: Optional[date]
    posting_date: Optional[date]
    value_date: Optional[date]
    native: Optional[str]
    order: Optional[int]
    running: Optional[float]
    hidden: bool = False

    @property
    def day_key(self) -> tuple:
        return self.direction, self.cents, self.transaction_date

    @property
    def is_legacy(self) -> bool:
        """Stored before native ids and posted order were recorded."""
        return self.native is None and self.order is None


@dataclass(eq=False)
class FeedMatch:
    """Outcome for one feed transaction.

    `row` is the stored row it belongs to, if any. `candidates` lists stored
    rows that could not be told apart. `covered` means there are at least as
    many identical stored rows as feed rows, so inserting would add a duplicate.
    """

    api_txn: dict
    row: Any = None
    kind: Optional[str] = None
    candidates: list = field(default_factory=list)
    covered: bool = False

    @property
    def ambiguous(self) -> bool:
        return self.row is None and bool(self.candidates)


def as_date(value) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def as_float(value) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _cents(value) -> int:
    return round(abs(as_float(value) or 0.0) * 100)


def _feed_fields(txn: dict) -> _Fields:
    return _Fields(
        source=txn,
        direction=(txn.get("type") or "").upper(),
        cents=_cents(txn.get("amount")),
        transaction_date=as_date(txn.get("transactionDate")),
        posting_date=as_date(txn.get("postingDate")),
        value_date=as_date(txn.get("valueDate")),
        native=native_uuid(txn),
        order=posted_order(txn),
        running=as_float(txn.get("runningBalance")),
    )


def _row_fields(row) -> _Fields:
    return _Fields(
        source=row,
        direction=(getattr(row, "transaction_type", None) or "").upper(),
        cents=_cents(getattr(row, "amount", None)),
        transaction_date=as_date(getattr(row, "transaction_date", None)),
        posting_date=as_date(getattr(row, "posting_date", None)),
        value_date=as_date(getattr(row, "value_date", None)),
        native=getattr(row, "investec_native_uuid", None) or None,
        order=getattr(row, "investec_posted_order", None),
        running=as_float(getattr(row, "running_balance", None)),
        hidden=bool(getattr(row, "hidden", False)),
    )


def feed_sort_key(txn: dict) -> tuple:
    order = posted_order(txn)
    return (
        as_date(txn.get("postingDate")) or as_date(txn.get("transactionDate")) or date.min,
        order if order is not None else 10**9,
    )


def _date_pairs(a: _Fields, b: _Fields):
    return (
        (a.transaction_date, b.transaction_date),
        (a.posting_date, b.posting_date),
        (a.value_date, b.value_date),
    )


def _known_dates_equal(a: _Fields, b: _Fields) -> bool:
    return all(x is None or y is None or x == y for x, y in _date_pairs(a, b))


def _near(a: _Fields, b: _Fields) -> bool:
    return any(x and y and abs((x - y).days) <= NEAR_DAYS for x, y in _date_pairs(a, b))


def _same_money(a: _Fields, b: _Fields) -> bool:
    return a.direction == b.direction and a.cents == b.cents


def _same_running(a: _Fields, b: _Fields) -> bool:
    return a.running is not None and b.running is not None and abs(a.running - b.running) < 0.001


def _same_order(a: _Fields, b: _Fields) -> bool:
    return (
        a.order is not None
        and a.order == b.order
        and (a.posting_date is None or b.posting_date is None or a.posting_date == b.posting_date)
    )


def is_possible_duplicate(row_a, row_b) -> bool:
    """Same amount and direction, with a date no more than two days apart."""
    a, b = _row_fields(row_a), _row_fields(row_b)
    return _same_money(a, b) and _near(a, b)


class _Matcher:
    def __init__(self, api_transactions, stored_rows, window_start, window_end, pair_identical):
        ordered = sorted(api_transactions, key=feed_sort_key)
        self.results = [FeedMatch(api_txn=txn) for txn in ordered]
        self.open = [(_feed_fields(m.api_txn), m) for m in self.results]
        self.free = [_row_fields(row) for row in stored_rows]
        self.claimed: list[_Fields] = []
        self.window_start = as_date(window_start)
        self.window_end = as_date(window_end)
        self.pair_identical = pair_identical

    def run(self) -> list[FeedMatch]:
        self._match_native()
        self._match_same_day(_same_order)
        self._match_same_day(_same_running)
        self._drop_known_duplicates()
        self._match_identical()
        self._match_near()
        return self.results

    def _claim(self, item, match, row, kind) -> None:
        match.row = row.source
        match.kind = kind
        self.open = [pair for pair in self.open if pair[0] is not item]
        self.free = [r for r in self.free if r is not row]
        self.claimed.append(row)

    def _in_window(self, row: _Fields) -> bool:
        """True when the feed would have returned this row if it still existed.

        Every known date must be after the start, because it isn't documented
        which date Investec filters on. Value dates may be in the future.
        """
        if self.window_start is None or self.window_end is None or row.transaction_date is None:
            return False
        known = [d for d in (row.transaction_date, row.posting_date, row.value_date) if d]
        latest = max(row.transaction_date, row.posting_date or row.transaction_date)
        return min(known) >= self.window_start and latest <= self.window_end

    def _match_native(self) -> None:
        by_native = defaultdict(list)
        for row in self.free:
            if row.native:
                by_native[row.native].append(row)
        for item, match in list(self.open):
            rows = by_native.get(item.native) if item.native else None
            if rows:
                self._claim(item, match, rows.pop(0), NATIVE)

    def _match_same_day(self, same) -> None:
        for item, match in list(self.open):
            rows = [r for r in self.free if r.day_key == item.day_key and same(item, r)]
            if len(rows) == 1:
                self._claim(item, match, rows[0], EXACT)

    def _drop_known_duplicates(self) -> None:
        """Ignore leftovers of duplicate pairs that were already cleaned up.

        When one row of a pair is hidden and the other is matched to the feed,
        the leftover is absent from the feed for good. Without this, the next
        real transaction of the same amount would be merged into it.
        """
        spare = list(self.claimed)
        kept = []
        for row in self.free:
            twin = next(
                (
                    c
                    for c in spare
                    if (c.hidden or row.hidden) and _same_money(c, row) and _near(c, row)
                ),
                None,
            )
            if twin is None:
                kept.append(row)
            else:
                spare = [c for c in spare if c is not twin]
        self.free = kept

    def _match_identical(self) -> None:
        """Same amount, direction and transaction date, but no shared identity."""
        groups = defaultdict(list)
        for item, match in self.open:
            groups[item.day_key].append((item, match))
        for key, items in groups.items():
            rows = [
                r
                for r in self.free
                if r.day_key == key
                and (self._in_window(r) or any(_known_dates_equal(r, item) for item, _ in items))
            ]
            if not rows:
                continue
            in_order = all(r.is_legacy for r in rows) or (
                self.pair_identical and len(rows) == len(items)
            )
            if in_order:
                for (item, match), row in zip(items, rows):
                    self._claim(item, match, row, EXACT)
            elif len(rows) == 1 and len(items) == 1:
                self._claim(items[0][0], items[0][1], rows[0], REISSUED)
            else:
                for item, match in items:
                    match.candidates = [r.source for r in rows]
                    match.covered = len(rows) >= len(items)

    def _match_near(self) -> None:
        """Re-issued with shifted dates. Only rows missing from the feed qualify."""
        items = [(item, match) for item, match in self.open if not match.candidates]
        rows = [r for r in self.free if self._in_window(r)]

        def fits(item, row):
            return _same_money(item, row) and _near(item, row)

        plan = []
        for item, match in items:
            options = [r for r in rows if fits(item, r)]
            if not options:
                continue
            rivals = [i for i, _ in items if any(fits(i, r) for r in options)]
            if len(options) == 1 and len(rivals) == 1:
                plan.append((item, match, options[0]))
                continue
            narrowed = [r for r in options if _same_order(item, r) or _same_running(item, r)]
            if len(narrowed) == 1 and not any(
                i is not item and (_same_order(i, narrowed[0]) or _same_running(i, narrowed[0]))
                for i in rivals
            ):
                plan.append((item, match, narrowed[0]))
                continue
            match.candidates = [r.source for r in options]
        for item, match, row in plan:
            self._claim(item, match, row, REISSUED)


def match_posted_batch(
    api_transactions: Iterable[dict],
    stored_rows: Iterable[Any],
    window_start=None,
    window_end=None,
    pair_identical: bool = False,
) -> list[FeedMatch]:
    """Match each feed transaction to at most one stored row, in posting order.

    `window_start` and `window_end` are the dates the feed was fetched for.
    Without them no date-shifted match is made. `pair_identical` pairs
    equal-sized groups of identical rows; use it for counting, not for writing.
    """
    return _Matcher(api_transactions, stored_rows, window_start, window_end, pair_identical).run()


def overlap_start(day: date) -> date:
    return day - timedelta(days=FEED_OVERLAP_DAYS)
