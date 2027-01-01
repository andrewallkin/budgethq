"""The budget period PDF. Every figure comes from `period_figures`; nothing is recalculated here."""

from __future__ import annotations

from datetime import date
from io import BytesIO
from xml.sax.saxutils import escape

from fastapi import HTTPException, Response
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from . import models
from .budget_figures import load_accounts, load_period_transactions, period_figures, safe_to_spend, spending_parts
from .transaction_categories import category_label
from .transaction_links import load_user_transaction_links
from .transaction_splits import load_splits_by_transaction
from .utils import get_sast_now

INK, MUTED, LINE, PAPER = (colors.HexColor(value) for value in ("#26231F", "#736C62", "#DDD6CA", "#F7F4EE"))
WIDTH = A4[0] - 36 * mm

_BODY = ParagraphStyle("Body", fontName="Helvetica", fontSize=8.5, leading=11, textColor=INK)
_STYLES = {
    "body": _BODY,
    "right": ParagraphStyle("Right", parent=_BODY, alignment=TA_RIGHT),
    "bold": ParagraphStyle("Bold", parent=_BODY, fontName="Helvetica-Bold"),
    "bold_right": ParagraphStyle("BoldRight", parent=_BODY, fontName="Helvetica-Bold", alignment=TA_RIGHT),
    "head": ParagraphStyle("Head", parent=_BODY, fontSize=7.5, textColor=MUTED),
    "head_right": ParagraphStyle("HeadRight", parent=_BODY, fontSize=7.5, textColor=MUTED, alignment=TA_RIGHT),
    "note": ParagraphStyle("Note", parent=_BODY, fontSize=8, textColor=MUTED, spaceAfter=4),
    "title": ParagraphStyle("Title", parent=_BODY, fontName="Helvetica-Bold", fontSize=16, leading=21),
    "section": ParagraphStyle(
        "Section", parent=_BODY, fontName="Helvetica-Bold", fontSize=11, leading=14, spaceBefore=14, spaceAfter=4, keepWithNext=1
    ),
}


def period_pdf_response(db: Session, user, year: int, month: int) -> Response:
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(status_code=400, detail="Use a year from 2000 to 2100 and a month from 1 to 12")
    return Response(
        content=build_period_pdf(db, user, year, month),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="budgethq-{year}-{month:02d}.pdf"'},
    )


def build_period_pdf(db: Session, user, year: int, month: int, today: date | None = None) -> bytes:
    figures = period_figures(db, user, year, month, today)
    safe = safe_to_spend(db, user, today) if figures["is_current"] else None
    spending, others = _transactions(db, user, figures)
    name = f"{year}-{month:02d}"

    story = [
        Paragraph(f"{name} · {_day(figures['period']['from_date'])} – {_day(figures['period']['to_date'])}", _STYLES["title"]),
        Paragraph(
            f"{escape(_daily_name(db, user.id))} · Generated {get_sast_now():%d %b %Y %H:%M} SAST"
            + (" · Saved period" if figures["frozen"] else ""),
            _STYLES["note"],
        ),
        Spacer(1, 3 * mm),
        *_headlines(figures, safe),
        *_categories(figures),
        *_credits(figures),
        *_waiting(safe or figures),
        *_spending(spending, figures["frozen"]),
        *_others(others),
    ]
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
        title=f"BudgetHQ {name}",
        author="BudgetHQ",
    )
    document.build(story, onFirstPage=_page_number, onLaterPages=_page_number)
    return buffer.getvalue()


def _transactions(db: Session, user, figures: dict) -> tuple[list[dict], list]:
    """Spending rows with what covered them, and the Daily rows that aren't spending."""
    period = figures["period"]
    accounts = load_accounts(db, user.id)
    splits = load_splits_by_transaction(db, user.id)
    covered: dict[int, float] = {}
    for link in load_user_transaction_links(db, user.id):
        covered[link.debit_transaction_id] = covered.get(link.debit_transaction_id, 0.0) + link.amount
    rows = load_period_transactions(
        db,
        user.id,
        period["year"],
        period["month"],
        date.fromisoformat(period["from_date"]),
        date.fromisoformat(period["to_date"]),
    )
    listed_credits = {credit["id"] for credit in figures["credits"]}
    spending, others = [], []
    for txn in rows:
        parts = spending_parts(txn, splits.get(txn.id), accounts)
        if parts:
            gross = abs(txn.amount or 0.0)
            cover = min(covered.get(txn.id, 0.0), gross)
            spending.append(
                {
                    "txn": txn,
                    "category": ", ".join(dict.fromkeys(category_label(category) for category, _ in parts)),
                    "gross": gross,
                    "cover": cover,
                    "net": gross - cover,
                    "waiting": bool(txn.waiting_for_cover),
                }
            )
        elif txn.account_id in accounts.daily and (txn.category == "transfers" or txn.id not in listed_credits):
            others.append(txn)
    return spending, others


def _daily_name(db: Session, user_id: int) -> str:
    account = (
        db.query(models.InvestecAccount)
        .filter(models.InvestecAccount.user_id == user_id, models.InvestecAccount.is_primary.is_(True))
        .first()
    )
    return (account.reference_name or account.account_name or "Daily Account") if account else "All accounts"


# --- Sections -------------------------------------------------------------------


def _headlines(figures: dict, safe: dict | None) -> list:
    fixed, disposable = figures["tiers"]["fixed"], figures["tiers"]["disposable"]
    rows = [
        ("Budget", fixed["budgeted"], disposable["budgeted"], figures["budget"]),
        ("Extra money in", fixed["extra_money_in"], disposable["extra_money_in"], figures["extra_money_in"]),
        ("Spent", fixed["spent"], disposable["spent"], figures["spent"]),
        ("Left to spend", fixed["remaining"], disposable["remaining"], figures["left_to_spend"]),
    ]
    table = [[label, *map(_money, values)] for label, *values in rows]
    parts = [_table(["", "Fixed", "Disposable", "Total"], table, [0.4, 0.2, 0.2, 0.2], bold={len(table)})]
    extras = [f"Waiting to be covered: <b>{_money((safe or figures)['waiting_for_cover_total'])}</b>"]
    if safe is not None:
        extras.insert(0, f"Safe to spend: <b>{_money(safe['safe_to_spend'])}</b>")
    parts += [Spacer(1, 2 * mm), Paragraph(" &nbsp; · &nbsp; ".join(extras), _BODY)]
    if figures["frozen"]:
        parts.append(
            Paragraph(
                "These are the figures saved for this period. Its total Spent is before refunds, "
                "while its fixed, disposable and category figures are after them.",
                _STYLES["note"],
            )
        )
    return parts


def _categories(figures: dict) -> list:
    rows, bold = [], set()
    for tier in ("disposable", "fixed"):
        values = figures["tiers"][tier]
        if not values["rows"]:
            continue
        rows.append([tier.capitalize(), *map(_money, (values["budgeted"], values["spent"], values["remaining"]))])
        bold.add(len(rows))
        rows += [[row["label"], *map(_money, (row["budgeted"], row["actual"], row["remaining"]))] for row in values["rows"]]
    return _section(
        "Categories",
        rows,
        ["Category", "Budgeted", "Spent (net)", "Left"],
        [0.4, 0.2, 0.2, 0.2],
        "No budget or spending in this period.",
        bold=bold,
    )


def _credits(figures: dict) -> list:
    rows = []
    for credit in figures["credits"]:
        uses = [
            f"{_money(expense['link_amount'])} for {expense['description']}"
            + (" (saved period)" if expense["frozen"] and not figures["frozen"] else "")
            for expense in credit["expenses"]
        ]
        rows.append(
            [
                _day(credit["date"]),
                "\n".join([credit["description"] or "No description", *uses]),
                *map(_money, (credit["amount"], credit["covered_amount"], credit["extra_money_in"])),
            ]
        )
    return _section(
        "Extra money in and covers",
        rows,
        ["Date", "Money in", "Amount", "Used as cover", "Extra money in"],
        [0.13, 0.39, 0.16, 0.16, 0.16],
        "No extra money in or covers.",
    )


def _waiting(figures: dict) -> list:
    rows = [
        [
            _day(item["date"]),
            "\n".join(
                part
                for part in (item["description"] + (" (pending)" if item["status"] == "PENDING" else ""), item["note"])
                if part
            ),
            *map(_money, (item["amount"], item["covered_amount"], item["uncovered_amount"])),
        ]
        for item in figures["waiting_for_cover"]
    ]
    return _section(
        "Waiting to be covered",
        rows,
        ["Date", "Purchase", "Amount", "Covered", "Remaining"],
        [0.13, 0.39, 0.16, 0.16, 0.16],
        "Nothing is waiting to be covered.",
    )


def _spending(spending: list[dict], frozen: bool) -> list:
    rows = [
        [
            _day(item["txn"].transaction_date),
            item["txn"].description or "No description",
            item["category"],
            _money(item["gross"]),
            _money(item["cover"]),
            "Waiting" if item["waiting"] else _money(item["net"]),
        ]
        for item in spending
    ]
    return _section(
        "Spending transactions",
        rows,
        ["Date", "Description", "Category", "Gross", "Covered", "Net"],
        [0.13, 0.31, 0.17, 0.13, 0.13, 0.13],
        "No spending in this period.",
        note="Transactions are listed as they are now, so they can differ from the saved figures." if frozen else None,
    )


def _others(others: list) -> list:
    if not others:
        return []
    rows = [
        [
            _day(txn.transaction_date),
            txn.description or "No description",
            category_label(txn.category),
            ("+" if txn.transaction_type == "CREDIT" else "-") + _money(abs(txn.amount or 0.0)),
        ]
        for txn in others
    ]
    return _section(
        "Appendix: transfers and salary",
        rows,
        ["Date", "Description", "Category", "Amount"],
        [0.13, 0.5, 0.17, 0.2],
        "",
        note="These don't count as spending.",
        compact=True,
    )


# --- Drawing --------------------------------------------------------------------


def _section(title, rows, headings, widths, empty, note=None, **options) -> list:
    parts = [Paragraph(title, _STYLES["section"])]
    if note:
        parts.append(Paragraph(note, _STYLES["note"]))
    parts.append(_table(headings, rows, widths, **options) if rows else Paragraph(empty, _STYLES["note"]))
    return parts


def _table(headings, rows, widths, bold=frozenset(), compact=False) -> Table:
    """Money columns are right-aligned. `bold` holds row numbers, counting the heading as 0."""
    money = {index for index, heading in enumerate(headings) if heading not in TEXT_COLUMNS}
    cells = [[Paragraph(heading, _STYLES["head_right" if i in money else "head"]) for i, heading in enumerate(headings)]]
    for number, row in enumerate(rows, start=1):
        prefix = "bold" if number in bold else ""
        cells.append(
            [
                Paragraph(
                    escape(value).replace("\n", "<br/>"),
                    _STYLES[f"{prefix}_right".strip("_") if i in money else prefix or "body"],
                )
                for i, value in enumerate(row)
            ]
        )
    padding = 1.5 if compact else 3.5
    style = [
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), padding),
        ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
        *(("BACKGROUND", (0, number), (-1, number), PAPER) for number in bold),
    ]
    return Table(cells, colWidths=[WIDTH * share for share in widths], repeatRows=1, style=TableStyle(style))


TEXT_COLUMNS = {"", "Date", "Description", "Category", "Money in", "Purchase"}


def _money(amount: float) -> str:
    sign = "-" if round(amount, 2) < 0 else ""
    return f"{sign}R\u00a0{abs(amount):,.2f}".replace(",", "\u00a0")


def _day(value) -> str:
    if not value:
        return ""
    day = date.fromisoformat(value[:10]) if isinstance(value, str) else value
    return f"{day:%d %b %Y}"


def _page_number(canvas, document):
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(MUTED)
    canvas.drawRightString(A4[0] - 18 * mm, 11 * mm, f"Page {document.page}")
    canvas.restoreState()
