"""The budget period PDF shows the same figures as the website and the API (issue #126)."""
import re
from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from reportlab import rl_config

from .money_db import MoneyDb, january

from app import auth, database, models  # noqa: E402
from app.budget_figures import period_figures  # noqa: E402
from app.frozen_periods import capture_frozen_periods  # noqa: E402
from app.period_pdf import build_period_pdf  # noqa: E402
from app.routers import budget, external_budget  # noqa: E402

TODAY = date(2026, 12, 31)


@pytest.fixture
def money(monkeypatch):
    monkeypatch.setattr(rl_config, "pageCompression", 0)
    return MoneyDb()


def text_of(pdf: bytes) -> str:
    """The words on the pages, in the order they're drawn."""
    assert pdf.startswith(b"%PDF")
    parts = re.findall(r"\(((?:\\.|[^()\\])*)\) Tj", pdf.decode("latin-1"))
    plain = " ".join(re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), part) for part in parts)
    return re.sub(r"\s+", " ", re.sub(r"\\(.)", r"\1", plain.replace("\xa0", " ")))


def pdf_text(money, year, month):
    return text_of(build_period_pdf(money.db, money.user, year, month, TODAY))


def client(money):
    app = FastAPI()
    app.include_router(budget.router, prefix="/api")
    app.include_router(external_budget.router, prefix="/api")
    app.dependency_overrides[database.get_db] = lambda: money.db
    for dependency in (auth.get_current_user, auth.get_user_from_external_api_key):
        app.dependency_overrides[dependency] = lambda: money.user
    return TestClient(app)


def test_worked_example_matches_the_page(money):
    january(money)
    text = pdf_text(money, 2027, 1)
    assert "2027-01" in text and "20 Dec 2026" in text and "19 Jan 2027" in text
    assert "Budget R 24 177.78 R 17 125.00 R 41 302.78" in text
    assert "Spent R 8 094.53 R 5 909.39 R 14 003.92" in text
    assert "R 27 298.86" in text
    assert "Safe to spend: R 10 925.61" in text
    for row in period_figures(money.db, money.user, 2027, 1, TODAY)["rows"]:
        assert row["label"] in text
    assert text.index("Disposable R 17 125.00 R 5 909.39") < text.index("Fixed R 24 177.78 R 8 094.53")


def test_lists_waiting_covers_and_transfers_separately(money):
    money.plan(2027, 1, ("groceries", 1000))
    debit = money.debit(300, "groceries", description="DINNER <b> & CO", waiting_for_cover=True, waiting_for_cover_note="Keean owes")
    credit = money.credit(166.81, "reimbursements", description="PAYBACK")
    money.cover(credit, debit, 100)
    money.debit(5000, "transfers", description="TO SAVINGS")
    text = pdf_text(money, 2027, 1)
    assert "DINNER < b > & CO" in text and "Keean owes" in text
    assert "R 300.00 R 100.00 R 200.00" in text
    assert "R 166.81 R 100.00 R 66.81" in text
    assert text.index("Spending transactions") < text.index("Appendix: transfers and salary") < text.index("TO SAVINGS")


def test_saved_period_uses_its_own_plan_and_figures(money):
    money.plan(2026, 10, ("groceries", 800))
    money.plan(2027, 1, ("groceries", 1000), ("donations", 500))
    money.debit(250, "groceries", day="2026-10-01")
    with money.engine.begin() as conn:
        capture_frozen_periods(conn)
    money.debit(99, "donations", day="2026-10-02", description="LATE ROW")
    text = pdf_text(money, 2026, 10)
    assert "Saved period" in text and "Safe to spend" not in text
    assert "R 800.00" in text and "R 550.00" in text
    categories = text[text.index("Categories"):text.index("Extra money in and covers")]
    assert "Donations" not in categories


def test_website_and_api_download_the_same_file(money):
    january(money)
    http = client(money)
    page = http.get("/api/budget/period/2027/1/pdf")
    external = http.get("/api/external/budget/period/2027/1/pdf")
    for response in (page, external):
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert response.headers["content-disposition"] == 'attachment; filename="budgethq-2027-01.pdf"'
    strip = lambda text: re.sub(r"Generated \S+ \S+ \S+ \S+", "", text)  # noqa: E731
    assert strip(text_of(page.content)) == strip(text_of(external.content))
    assert http.get("/api/budget/period/2027/13/pdf").status_code == 400


def test_external_pdf_needs_a_key():
    app = FastAPI()
    app.include_router(external_budget.router, prefix="/api")
    app.dependency_overrides[database.get_db] = lambda: None
    assert TestClient(app).get("/api/external/budget/period/2027/1/pdf").status_code in (401, 403)


def test_empty_period_still_makes_a_pdf(money):
    assert "No spending in this period." in pdf_text(money, 2027, 4)
    assert money.db.query(models.Budget).count() == 0
