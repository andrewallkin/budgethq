from sqlalchemy import Column, Index, Integer, BigInteger, String, Float, ForeignKey, Date, DateTime, UniqueConstraint, Boolean, Text, JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship
from datetime import datetime
from .database import Base
from .utils import get_sast_now

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    hashed_password = Column(String)
    openrouter_api_key = Column(String, nullable=True)  # Encrypted OpenRouter API key

    # Encrypted Investec credentials
    investec_client_id = Column(String, nullable=True)
    investec_client_secret = Column(String, nullable=True)
    investec_api_key = Column(String, nullable=True)
    has_investec_account = Column(Boolean, default=False, server_default='false')
    show_ra_under_investments = Column(Boolean, default=False, server_default='false')

    # Per-user external API key (hashed; prefix used for lookup)
    external_api_key_prefix = Column(String(12), nullable=True, index=True)
    external_api_key_hash = Column(String, nullable=True)
    external_api_key_created_at = Column(DateTime, nullable=True)

    # Read-only external API key (hashed; prefix used for lookup). GET-only scope.
    external_api_key_ro_prefix = Column(String(12), nullable=True, index=True)
    external_api_key_ro_hash = Column(String, nullable=True)
    external_api_key_ro_created_at = Column(DateTime, nullable=True)

    # Telegram bot connection (token stored encrypted; webhook path secret for routing)
    telegram_bot_token = Column(String, nullable=True)
    telegram_allowed_user_id = Column(BigInteger, nullable=True)
    telegram_webhook_secret = Column(String(64), unique=True, index=True, nullable=True)
    pending_hold_expiry_days = Column(Integer, nullable=False, server_default="14", default=14)

    # Emergency fund designation
    emergency_fund_account_id = Column(Integer, ForeignKey("investec_accounts.id"), nullable=True)

    budget_period_start_day = Column(Integer, nullable=True)  # 1-31, 1 = calendar month
    budgets = relationship("Budget", back_populates="owner")
    emergency_savings = relationship("EmergencySavings", back_populates="owner", uselist=False)
    retirement_annuity = relationship("RetirementAnnuity", back_populates="owner", uselist=False)
    ra_value_history = relationship("RAValueHistory", back_populates="owner")
    ra_contributions = relationship("RAContribution", back_populates="owner")
    etfs = relationship("ETF", back_populates="owner")
    investment_portfolios = relationship("InvestmentPortfolio", back_populates="owner", cascade="all, delete-orphan")
    etf_holdings = relationship("ETFHolding", back_populates="owner")
    etf_transactions = relationship("ETFTransaction", back_populates="owner")
    portfolio_cash_movements = relationship("PortfolioCashMovement", back_populates="owner")
    bond_holdings = relationship("BondHolding", back_populates="owner")
    bond_transactions = relationship("BondTransaction", back_populates="owner")
    tfsa_historical_contributions = relationship("TFSAHistoricalContribution", back_populates="owner")
    tfsa_deposits = relationship("TFSADeposit", back_populates="owner")
    portfolio_value_history = relationship("PortfolioValueHistory", back_populates="owner")
    holding_value_history = relationship("HoldingValueHistory", back_populates="owner")
    daily_portfolio_summaries = relationship("DailyPortfolioSummary", back_populates="owner")
    monthly_portfolio_summaries = relationship("MonthlyPortfolioSummary", back_populates="owner")
    user_sheets = relationship("UserSheet", back_populates="owner", cascade="all, delete-orphan")
    external_investment_idempotency = relationship(
        "ExternalInvestmentIdempotency", back_populates="owner", cascade="all, delete-orphan"
    )
    monthly_payslips = relationship("MonthlyPayslip", back_populates="owner", cascade="all, delete-orphan")

    # Investec integration relationships
    investec_accounts = relationship("InvestecAccount", back_populates="owner", foreign_keys="InvestecAccount.user_id", cascade="all, delete-orphan")
    manual_bank_accounts = relationship("ManualBankAccount", back_populates="owner", cascade="all, delete-orphan")
    bank_transactions = relationship("BankTransaction", back_populates="owner", cascade="all, delete-orphan")
    categorization_rules = relationship("CategorizationRule", back_populates="owner", cascade="all, delete-orphan")
    emergency_fund_account = relationship("InvestecAccount", foreign_keys=[emergency_fund_account_id], post_update=True)
    sygnia_logins = relationship("SygniaLogin", back_populates="owner", cascade="all, delete-orphan")
    sygnia_accounts = relationship("SygniaAccount", back_populates="owner", cascade="all, delete-orphan")
    investec_movements = relationship(
        "InvestecMovement", back_populates="owner", cascade="all, delete-orphan"
    )


class InvestmentPortfolio(Base):
    __tablename__ = "investment_portfolios"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    name = Column(String, nullable=False)
    slug = Column(String, nullable=False)
    is_default_tfsa = Column(Boolean, default=False, server_default='false')
    is_active = Column(Boolean, default=True, server_default='true')
    target_allocation_enabled = Column(Boolean, default=True, server_default='true')
    currency_code = Column(String, nullable=False, default="ZAR", server_default="ZAR")
    cash_balance = Column(Float, nullable=False, default=0.0, server_default="0")
    created_at = Column(DateTime, default=get_sast_now)

    __table_args__ = (
        UniqueConstraint("user_id", "slug", name="uq_investment_portfolio_user_slug"),
    )

    owner = relationship("User", back_populates="investment_portfolios")
    etf_holdings = relationship("ETFHolding", back_populates="portfolio")
    etf_transactions = relationship("ETFTransaction", back_populates="portfolio")
    cash_movements = relationship("PortfolioCashMovement", back_populates="portfolio")
    sheet_mapping = relationship("UserSheet", back_populates="portfolio", uselist=False)
    portfolio_value_snapshots = relationship("PortfolioValueHistory", back_populates="portfolio")
    daily_summaries = relationship("DailyPortfolioSummary", back_populates="portfolio")
    monthly_summaries = relationship("MonthlyPortfolioSummary", back_populates="portfolio")


class UserSheet(Base):
    """Google Sheets tab mapping per user portfolio"""
    __tablename__ = "user_sheets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    portfolio_id = Column(Integer, ForeignKey("investment_portfolios.id"), unique=True, nullable=True)
    sheet_name = Column(String, unique=True)
    created_at = Column(DateTime, default=get_sast_now)

    owner = relationship("User", back_populates="user_sheets")
    portfolio = relationship("InvestmentPortfolio", back_populates="sheet_mapping")

    @staticmethod
    def generate_sheet_name(user_id: int, portfolio_slug: str) -> str:
        safe_slug = (portfolio_slug or "portfolio").lower().replace(" ", "_")
        return f"user_{user_id}_{safe_slug}"[:90]


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (
        UniqueConstraint("user_id", "period_end_year", "period_end_month", name="uq_budgets_user_period"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    salary = Column(Float, default=0)
    budget_period_start_day = Column(Integer, nullable=True, default=1)  # legacy copy; the user column is authoritative
    period_end_year = Column(Integer, nullable=False)
    period_end_month = Column(Integer, nullable=False)
    period_start_date = Column(Date, nullable=True)
    period_end_date = Column(Date, nullable=True)

    owner = relationship("User", back_populates="budgets")
    categories = relationship("BudgetCategory", back_populates="budget")


class FrozenBudgetPeriod(Base):
    """A budget period saved as the page showed it. Rows are never updated."""
    __tablename__ = "frozen_budget_periods"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "period_end_year", "period_end_month", name="uq_frozen_budget_periods_user_period"
        ),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    period_end_year = Column(Integer, nullable=False)
    period_end_month = Column(Integer, nullable=False)
    # True for 2027-01, which is saved for comparison only and stays live.
    is_baseline = Column(Boolean, nullable=False, server_default="false", default=False)
    payload = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    # What the API returned for the same period, kept for audit only.
    api_response = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    captured_at = Column(DateTime, default=get_sast_now)


class MoneyModelChange(Base):
    """What a data migration changed, so its downgrade can put it back."""
    __tablename__ = "money_model_changes"

    id = Column(Integer, primary_key=True)
    revision = Column(String(40), nullable=False, index=True)
    table_name = Column(String(64), nullable=False)
    row_id = Column(Integer, nullable=False)
    action = Column(String(10), nullable=False)  # insert, update or delete
    old_values = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=True)


class EmergencySavings(Base):
    __tablename__ = "emergency_savings"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True)
    current_fund = Column(Float, default=0)
    monthly_deposit = Column(Float, default=0)
    target_type = Column(String, nullable=True)  # 'months' or 'target_value'
    target_months = Column(Integer, nullable=True)  # 3, 6, or 12
    target_value = Column(Float, nullable=True)  # Direct target value
    fund_source = Column(String, nullable=True, default='manual')  # 'manual' or 'bank_sync'

    owner = relationship("User", back_populates="emergency_savings")


class RetirementAnnuity(Base):
    __tablename__ = "retirement_annuities"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True)
    monthly_contribution = Column(Float, default=0)

    owner = relationship("User", back_populates="retirement_annuity")


class RAValueHistory(Base):
    """User-entered RA portfolio value per date (one snapshot per date)."""
    __tablename__ = "ra_value_history"
    __table_args__ = (UniqueConstraint("user_id", "record_date", name="uq_ra_value_history_user_record_date"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    record_date = Column(Date, index=True)
    portfolio_value = Column(Float, default=0)

    owner = relationship("User", back_populates="ra_value_history")


class RAContribution(Base):
    """Individual RA contribution event; total contributions = sum of amounts."""
    __tablename__ = "ra_contributions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    contribution_date = Column(Date, index=True)
    amount = Column(Float, default=0)

    owner = relationship("User", back_populates="ra_contributions")


class BudgetCategory(Base):
    __tablename__ = "budget_categories"

    id = Column(Integer, primary_key=True, index=True)
    budget_id = Column(Integer, ForeignKey("budgets.id"))
    type = Column(String)  # 'needs', 'wants', 'savings'
    name = Column(String)
    amount = Column(Float)
    transaction_category = Column(String, nullable=True, default='uncategorized')  # Links to BankTransaction.category
    excluded = Column(Boolean, default=False)  # If true, entry is visible but not counted in Budget Analysis
    allocation_tier = Column(String(20), nullable=False, server_default="disposable", default="disposable")
    due_day = Column(Integer, nullable=True)
    # Display position within its plan and type. Counted per (budget_id, type),
    # starting at 0. Nullable so legacy rows and tests can omit it.
    position = Column(Integer, nullable=True)

    budget = relationship("Budget", back_populates="categories")

class ETF(Base):
    __tablename__ = "etfs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    ticker = Column(String)
    region = Column(String)
    target_percentage = Column(Float)
    current_value = Column(Float)

    owner = relationship("User", back_populates="etfs")


class TFSAHistoricalContribution(Base):
    __tablename__ = "tfsa_historical_contributions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    financial_year = Column(String)  # e.g., "2018/19", "2019/20"
    amount = Column(Float)

    owner = relationship("User", back_populates="tfsa_historical_contributions")

class TFSADeposit(Base):
    __tablename__ = "tfsa_deposits"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    amount = Column(Float)
    deposit_date = Column(Date)
    financial_year_start = Column(Integer)  # e.g., 2024 for FY 2024/2025

    owner = relationship("User", back_populates="tfsa_deposits")
    cash_movements = relationship("PortfolioCashMovement", back_populates="tfsa_deposit")


class ETFHolding(Base):
    """User's ETF holdings - links to Google Sheets ticker for prices"""
    __tablename__ = "etf_holdings"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    portfolio_id = Column(Integer, ForeignKey("investment_portfolios.id"), index=True)
    jse_ticker = Column(String)          # e.g., "JSE:STX40"
    etf_name = Column(String)            # e.g., "Satrix Top 40"
    region = Column(String)              # e.g., "South Africa"
    shares = Column(Float, default=0)    # Fractional shares allowed
    target_percentage = Column(Float, default=0)
    current_price = Column(Float, nullable=True)  # Cached from Google Sheets
    price_updated_at = Column(DateTime, nullable=True)
    cost_basis = Column(Float, default=0)  # Total cost of shares purchased
    instrument_type = Column(String, nullable=False, default="etf", server_default="etf")  # "etf" | "stock"
    created_at = Column(DateTime, default=get_sast_now)

    owner = relationship("User", back_populates="etf_holdings")
    portfolio = relationship("InvestmentPortfolio", back_populates="etf_holdings")
    transactions = relationship("ETFTransaction", back_populates="holding")
    value_history = relationship("HoldingValueHistory", back_populates="holding")


class ETFTransaction(Base):
    """Audit trail of buy/sell transactions and share-count adjustments"""
    __tablename__ = "etf_transactions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    portfolio_id = Column(Integer, ForeignKey("investment_portfolios.id"), index=True)
    holding_id = Column(Integer, ForeignKey("etf_holdings.id"))
    transaction_type = Column(String)    # "BUY", "SELL", or "ADJUST"
    shares = Column(Float)               # BUY/SELL: units traded. ADJUST: signed share delta
    price_per_share = Column(Float)
    total_value = Column(Float)          # BUY/SELL: cash amount. ADJUST: signed cost-basis change
    fees = Column(Float, nullable=False, default=0.0, server_default="0")
    proceeds_destination = Column(String, nullable=True)  # SELL: "cash" or "withdraw"
    transaction_date = Column(DateTime)
    created_at = Column(DateTime, default=get_sast_now)

    owner = relationship("User", back_populates="etf_transactions")
    portfolio = relationship("InvestmentPortfolio", back_populates="etf_transactions")
    holding = relationship("ETFHolding", back_populates="transactions")
    cash_movements = relationship("PortfolioCashMovement", back_populates="etf_transaction")


class PortfolioCashMovement(Base):
    """Cash ledger entries for Google Sheets investment portfolios."""
    __tablename__ = "portfolio_cash_movements"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    portfolio_id = Column(Integer, ForeignKey("investment_portfolios.id"), index=True)
    movement_type = Column(String, nullable=False)
    amount = Column(Float, nullable=False, default=0.0)
    cash_balance_after = Column(Float, nullable=False, default=0.0)
    movement_date = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=get_sast_now)
    etf_transaction_id = Column(Integer, ForeignKey("etf_transactions.id"), nullable=True)
    tfsa_deposit_id = Column(Integer, ForeignKey("tfsa_deposits.id"), nullable=True)

    owner = relationship("User", back_populates="portfolio_cash_movements")
    portfolio = relationship("InvestmentPortfolio", back_populates="cash_movements")
    etf_transaction = relationship("ETFTransaction", back_populates="cash_movements")
    tfsa_deposit = relationship("TFSADeposit", back_populates="cash_movements")


class BondHolding(Base):
    """User's government bond holdings - manual tracking only, no ticker"""
    __tablename__ = "bond_holdings"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    bond_name = Column(String)           # e.g., "SA Government Bond 2030"
    region = Column(String)              # e.g., "South Africa"
    current_value = Column(Float, default=0)  # Total value (no shares/price tracking)
    target_percentage = Column(Float, default=0)
    cost_basis = Column(Float, default=0)  # Total cost of bond purchases
    updated_at = Column(DateTime, default=get_sast_now, onupdate=get_sast_now)
    created_at = Column(DateTime, default=get_sast_now)

    owner = relationship("User", back_populates="bond_holdings")
    transactions = relationship("BondTransaction", back_populates="holding")


class BondTransaction(Base):
    """Audit trail of all bond buy/sell transactions"""
    __tablename__ = "bond_transactions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    holding_id = Column(Integer, ForeignKey("bond_holdings.id"))
    transaction_type = Column(String)    # "BUY" or "SELL"
    amount = Column(Float)               # Transaction amount (value, not shares)
    transaction_date = Column(DateTime)
    created_at = Column(DateTime, default=get_sast_now)

    owner = relationship("User", back_populates="bond_transactions")
    holding = relationship("BondHolding", back_populates="transactions")


# =====================================================
# Historical Price & Portfolio Tracking Models
# =====================================================

class ETFPriceHistory(Base):
    """Hourly price snapshots for ETFs - raw granular data"""
    __tablename__ = "etf_price_history"

    id = Column(Integer, primary_key=True, index=True)
    jse_ticker = Column(String, index=True)
    price = Column(Float)
    recorded_at = Column(DateTime, index=True, default=get_sast_now)
    snapshot_type = Column(String, default="hourly")  # "hourly", "transaction", "eod"


class PortfolioValueHistory(Base):
    """Historical total portfolio value per user portfolio"""
    __tablename__ = "portfolio_value_history"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    portfolio_id = Column(Integer, ForeignKey("investment_portfolios.id"), index=True, nullable=False)
    total_value = Column(Float)
    total_contributions = Column(Float)  # Total TFSA deposits up to this point
    total_growth = Column(Float)         # total_value - total_contributions
    recorded_at = Column(DateTime, index=True, default=get_sast_now)
    snapshot_type = Column(String, default="hourly")  # "hourly", "transaction", "eod", "monthly"

    owner = relationship("User", back_populates="portfolio_value_history")
    portfolio = relationship("InvestmentPortfolio", back_populates="portfolio_value_snapshots")


class HoldingValueHistory(Base):
    """Per-holding value snapshots for gain/loss attribution"""
    __tablename__ = "holding_value_history"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    holding_id = Column(Integer, ForeignKey("etf_holdings.id"), index=True)
    jse_ticker = Column(String, index=True)
    shares = Column(Float)
    price = Column(Float)
    value = Column(Float)              # shares * price
    cost_basis = Column(Float)         # What user paid for these shares
    unrealized_gain = Column(Float)    # value - cost_basis
    recorded_at = Column(DateTime, index=True, default=get_sast_now)
    snapshot_type = Column(String, default="hourly")

    owner = relationship("User", back_populates="holding_value_history")
    holding = relationship("ETFHolding", back_populates="value_history")


class DailyPortfolioSummary(Base):
    """End-of-day aggregated portfolio summary for long-term storage"""
    __tablename__ = "daily_portfolio_summary"
    __table_args__ = (
        UniqueConstraint("user_id", "portfolio_id", "date", name="uq_daily_portfolio_summary_user_portfolio_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    portfolio_id = Column(Integer, ForeignKey("investment_portfolios.id"), index=True, nullable=False)
    date = Column(Date, index=True)

    # Portfolio totals
    opening_value = Column(Float)
    closing_value = Column(Float)
    high_value = Column(Float)         # Highest value during the day
    low_value = Column(Float)          # Lowest value during the day

    # Contributions tracking
    total_contributions = Column(Float)
    contributions_today = Column(Float, default=0)

    # Growth metrics
    total_growth = Column(Float)       # closing_value - total_contributions
    daily_change = Column(Float)       # closing_value - opening_value
    daily_change_percent = Column(Float)

    owner = relationship("User", back_populates="daily_portfolio_summaries")
    portfolio = relationship("InvestmentPortfolio", back_populates="daily_summaries")


class MonthlyPortfolioSummary(Base):
    """Monthly aggregated portfolio summary for multi-year views"""
    __tablename__ = "monthly_portfolio_summary"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "portfolio_id", "year", "month",
            name="uq_monthly_portfolio_summary_user_portfolio_ym",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    portfolio_id = Column(Integer, ForeignKey("investment_portfolios.id"), index=True, nullable=False)
    year = Column(Integer, index=True)
    month = Column(Integer, index=True)

    # Portfolio totals
    opening_value = Column(Float)      # First day of month
    closing_value = Column(Float)      # Last day of month
    high_value = Column(Float)         # Highest value during month
    low_value = Column(Float)          # Lowest value during month
    average_value = Column(Float)      # Average daily closing value

    # Contributions tracking
    total_contributions = Column(Float)
    contributions_this_month = Column(Float, default=0)

    # Growth metrics
    total_growth = Column(Float)
    monthly_change = Column(Float)
    monthly_change_percent = Column(Float)

    owner = relationship("User", back_populates="monthly_portfolio_summaries")
    portfolio = relationship("InvestmentPortfolio", back_populates="monthly_summaries")


# =====================================================
# Monthly Payslip Tracking Models
# =====================================================

class MonthlyPayslip(Base):
    """Monthly payslip records with extracted data from uploaded PDFs"""
    __tablename__ = "monthly_payslips"
    __table_args__ = (UniqueConstraint("user_id", "year", "month", name="uq_monthly_payslip_user_year_month"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    year = Column(Integer, index=True)
    month = Column(Integer, index=True)  # 1-12
    
    # Extracted payslip data
    title = Column(String, nullable=True)  # Job title
    company_name = Column(String, nullable=True)
    gross_salary = Column(Float, default=0.0)
    paye = Column(Float, default=0.0)
    uif_employee_portion = Column(Float, default=0.0)
    net_pay = Column(Float, default=0.0)
    
    # File storage
    gcs_file_path = Column(String, nullable=True)  # Path to PDF in Google Cloud Storage
    
    # Timestamps
    uploaded_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=get_sast_now)
    updated_at = Column(DateTime, default=get_sast_now, onupdate=get_sast_now)
    
    # Relationships
    owner = relationship("User", back_populates="monthly_payslips")
    items = relationship("PayslipItem", back_populates="payslip", cascade="all, delete-orphan")
    additional_income = relationship("PayslipAdditionalIncome", back_populates="payslip", cascade="all, delete-orphan")


class PayslipItem(Base):
    """Line items for payslips (company contributions, deductions)"""
    __tablename__ = "payslip_items"

    id = Column(Integer, primary_key=True, index=True)
    payslip_id = Column(Integer, ForeignKey("monthly_payslips.id"), index=True)
    
    description = Column(String)
    amount = Column(Float)
    item_type = Column(String)  # 'company_contribution' or 'personal_deduction'
    
    payslip = relationship("MonthlyPayslip", back_populates="items")


class PayslipAdditionalIncome(Base):
    """Additional income items (bonuses, reimbursements, claims)"""
    __tablename__ = "payslip_additional_income"

    id = Column(Integer, primary_key=True, index=True)
    payslip_id = Column(Integer, ForeignKey("monthly_payslips.id"), index=True)

    description = Column(String)
    amount = Column(Float)

    payslip = relationship("MonthlyPayslip", back_populates="additional_income")


# =====================================================
# Investec API Integration Models
# =====================================================

class InvestecAccount(Base):
    """User's connected Investec bank account"""
    __tablename__ = "investec_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))

    # From Investec API
    investec_account_id = Column(String, unique=True, index=True)  # API accountId
    account_number = Column(String)  # User-friendly account number
    account_name = Column(String)  # e.g., "Mr AJ Allkin"
    reference_name = Column(String, nullable=True)  # e.g., "Emergency Fund Account"
    product_name = Column(String)  # e.g., "Private Bank Account", "PrimeSaver"

    # Balance (cached, refreshed hourly)
    current_balance = Column(Float, nullable=True)
    available_balance = Column(Float, nullable=True)
    currency = Column(String, default="ZAR")
    balance_updated_at = Column(DateTime, nullable=True)

    # Metadata
    is_primary = Column(Boolean, default=False)  # Primary spending account
    account_type = Column(String(20), nullable=True)  # transactional, savings or loan; see account_types.py
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=get_sast_now)
    last_synced = Column(DateTime, nullable=True)

    # Relationships
    owner = relationship("User", back_populates="investec_accounts", foreign_keys=[user_id])
    transactions = relationship(
        "BankTransaction",
        back_populates="account",
        cascade="all, delete-orphan",
        foreign_keys="BankTransaction.account_id",
    )


class InvestecMovement(Base):
    """Pending Investec transfer or payment awaiting Telegram approval."""
    __tablename__ = "investec_movements"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_investec_movements_user_idempotency",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
    kind = Column(String, nullable=False)
    source_account_id = Column(String, nullable=False)
    investec_body = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    display_snapshot = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    status = Column(String, nullable=False, default="pending", server_default="pending", index=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    telegram_chat_id = Column(BigInteger, nullable=True)
    telegram_message_id = Column(BigInteger, nullable=True)
    idempotency_key = Column(String, nullable=True)
    investec_response = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=True)
    failure_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=get_sast_now)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=get_sast_now, onupdate=get_sast_now)

    owner = relationship("User", back_populates="investec_movements")


class BankTransaction(Base):
    """Transaction from Investec API"""
    __tablename__ = "bank_transactions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    account_id = Column(Integer, ForeignKey("investec_accounts.id"))

    # From Investec API
    investec_uuid = Column(String, unique=True, index=True)  # Unique transaction ID
    investec_native_uuid = Column(String, nullable=True, index=True)
    investec_posted_order = Column(Integer, nullable=True)
    occurrence_index = Column(Integer, nullable=False, server_default="1", default=1)
    transaction_type = Column(String)  # CREDIT or DEBIT
    transaction_category = Column(String, nullable=True)  # CardPurchases, Deposits, FeesAndInterest
    status = Column(String)  # POSTED or PENDING
    description = Column(String)
    amount = Column(Float)

    # Dates
    transaction_date = Column(DateTime)  # When transaction occurred
    posting_date = Column(DateTime, nullable=True)  # When posted to account
    value_date = Column(DateTime, nullable=True)  # When funds available

    # Additional details
    card_number = Column(String, nullable=True)
    running_balance = Column(Float, nullable=True)

    # AI Categorization
    category = Column(String, nullable=True)  # salary, side_income, investment_income, reimbursements, other_income, refund, groceries, ..., transfers
    ai_category_confidence = Column(Float, nullable=True)  # 0.0 to 1.0
    user_corrected = Column(Boolean, default=False)  # User manually changed category

    # Hidden via external bot/API or list toggle. Preserved across sync (sync
    # only inserts newly-seen investec_uuid rows) and excluded from budgets,
    # comparisons, and listings unless explicitly requested.
    hidden = Column(Boolean, nullable=False, server_default="false", default=False)
    # Set when the user has triaged a hidden row (Keep hidden). Cleared on unhide.
    hidden_reviewed_at = Column(DateTime(timezone=True), nullable=True)
    # Savings tags were replaced by covers in issue #126. Kept for one release
    # so the conversion can be undone; nothing reads them.
    funded_by_manual_account_id = Column(
        Integer, ForeignKey("manual_bank_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    funded_by_investec_account_id = Column(
        Integer, ForeignKey("investec_accounts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    funded_amount = Column(Float, nullable=True)
    note = Column(String(255), nullable=True)
    applied_rule_id = Column(Integer, ForeignKey("categorization_rules.id", ondelete="SET NULL"), nullable=True)
    category_source = Column(String(10), nullable=True)
    budget_period_override = Column(String(7), nullable=True, index=True)
    # Left out of Spent until a payout covers it, or the user clears the flag.
    waiting_for_cover = Column(Boolean, nullable=False, server_default="false", default=False)
    waiting_for_cover_note = Column(String(255), nullable=True)
    # Which of the user's own accounts this debit went to, and whether pairing ("auto")
    # or the user ("user") said so. "user" with no account means none of them.
    receiving_account_id = Column(Integer, ForeignKey("investec_accounts.id", ondelete="SET NULL"), nullable=True)
    receiving_account_source = Column(String(10), nullable=True)
    # Set when sync stores a row that may be a second copy of another one.
    possible_duplicate_of_id = Column(
        Integer, ForeignKey("bank_transactions.id", ondelete="SET NULL"), nullable=True
    )

    # Metadata
    synced_at = Column(DateTime, default=get_sast_now)
    created_at = Column(DateTime, default=get_sast_now)

    # Relationships
    owner = relationship("User", back_populates="bank_transactions")
    account = relationship(
        "InvestecAccount",
        back_populates="transactions",
        foreign_keys=[account_id],
    )

    __table_args__ = (
        UniqueConstraint("user_id", "investec_native_uuid", name="uq_bank_transactions_user_native_uuid"),
    )
    debit_links = relationship(
        "TransactionLink",
        foreign_keys="TransactionLink.debit_transaction_id",
        back_populates="debit_transaction",
        cascade="all, delete-orphan",
    )
    credit_links = relationship(
        "TransactionLink",
        foreign_keys="TransactionLink.credit_transaction_id",
        back_populates="credit_transaction",
        cascade="all, delete-orphan",
    )


class TransactionLink(Base):
    """A cover: part or all of a credit paying for part or all of a debit."""
    __tablename__ = "transaction_links"
    __table_args__ = (
        UniqueConstraint(
            "credit_transaction_id",
            "debit_transaction_id",
            name="uq_transaction_link_credit_debit",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    debit_transaction_id = Column(Integer, ForeignKey("bank_transactions.id"), index=True)
    credit_transaction_id = Column(Integer, ForeignKey("bank_transactions.id"), index=True)
    amount = Column(Float, nullable=False)
    link_type = Column(String(20), nullable=False, server_default="offset", default="offset")  # no longer used
    created_at = Column(DateTime, default=get_sast_now)

    owner = relationship("User")
    debit_transaction = relationship(
        "BankTransaction",
        foreign_keys=[debit_transaction_id],
        back_populates="debit_links",
    )
    credit_transaction = relationship(
        "BankTransaction",
        foreign_keys=[credit_transaction_id],
        back_populates="credit_links",
    )


class ManualBankAccount(Base):
    """User-created manual bank account with balance-only updates (no transaction sync)"""
    __tablename__ = "manual_bank_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))

    name = Column(String)
    balance = Column(Float, default=0)
    is_emergency_savings = Column(Boolean, default=False)
    account_type = Column(String(20), nullable=True)  # transactional, savings or loan
    is_archived = Column(Boolean, nullable=False, server_default="false", default=False)
    archived_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=get_sast_now)
    updated_at = Column(DateTime, default=get_sast_now, onupdate=get_sast_now)

    owner = relationship("User", back_populates="manual_bank_accounts")


class CategorizationRule(Base):
    """User-defined transaction categorization rules"""
    __tablename__ = "categorization_rules"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)

    # Rule definition
    pattern = Column(String)  # Regex or substring to match
    category = Column(String)  # Target category (income, groceries, etc.)
    priority = Column(Integer, default=0)  # Higher priority checked first

    # Metadata
    is_active = Column(Boolean, default=True)
    created_from_correction = Column(Boolean, default=False)  # Auto-generated from user correction
    usage_count = Column(Integer, default=0)  # How many times this rule has matched
    transaction_type = Column(String, nullable=True)  # None = any type; or "CREDIT"/"DEBIT"
    account_id = Column(Integer, nullable=True)
    amount_min = Column(Float, nullable=True)
    amount_max = Column(Float, nullable=True)
    created_at = Column(DateTime, default=get_sast_now)

    # Relationships
    owner = relationship("User", back_populates="categorization_rules")


# =====================================================
# Investments 2.0 — Live Sygnia
# =====================================================

class SygniaLogin(Base):
    """Encrypted Sygnia portal credentials; one login may own many connected accounts."""
    __tablename__ = "sygnia_logins"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
    username_encrypted = Column(String, nullable=False)
    password_encrypted = Column(String, nullable=False)
    created_at = Column(DateTime, default=get_sast_now)
    updated_at = Column(DateTime, default=get_sast_now, onupdate=get_sast_now)

    owner = relationship("User", back_populates="sygnia_logins")
    accounts = relationship("SygniaAccount", back_populates="login", cascade="all, delete-orphan")


class SygniaAccount(Base):
    """Connected Sygnia account; current-state child rows replaced on sync when changed."""
    __tablename__ = "sygnia_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "account_code", name="uq_sygnia_accounts_user_account_code"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True, nullable=False)
    login_id = Column(Integer, ForeignKey("sygnia_logins.id"), index=True, nullable=False)
    account_code = Column(String, nullable=False)
    name = Column(String, nullable=False)
    product_type = Column(String, nullable=True)  # ra | tfsa | offshore
    account_type_name = Column(String, nullable=True)
    account_type_code = Column(String, nullable=True)
    foreign_allocation = Column(Float, nullable=True)
    reg28_compliant = Column(Boolean, nullable=True)
    as_of_date = Column(Date, nullable=True)
    last_synced_at = Column(DateTime, nullable=True)
    last_sync_status = Column(String, nullable=True)
    last_sync_error = Column(Text, nullable=True)
    holdings_total_market_value = Column(String, nullable=True)
    holdings_total_percentage = Column(String, nullable=True)
    retirement_account_market_value = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_sast_now)
    updated_at = Column(DateTime, default=get_sast_now, onupdate=get_sast_now)

    owner = relationship("User", back_populates="sygnia_accounts")
    login = relationship("SygniaLogin", back_populates="accounts")
    holdings = relationship("SygniaHolding", back_populates="account", cascade="all, delete-orphan")
    retirement_components = relationship(
        "SygniaRetirementComponent", back_populates="account", cascade="all, delete-orphan"
    )
    beneficiaries = relationship("SygniaBeneficiary", back_populates="account", cascade="all, delete-orphan")
    debit_order = relationship(
        "SygniaDebitOrder", back_populates="account", uselist=False, cascade="all, delete-orphan"
    )
    value_history = relationship("SygniaValueHistory", back_populates="account", cascade="all, delete-orphan")
    contributions = relationship("SygniaContribution", back_populates="account", cascade="all, delete-orphan")


class SygniaHolding(Base):
    """Investment summary row from the Sygnia portal (portal-formatted strings)."""
    __tablename__ = "sygnia_holdings"

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("sygnia_accounts.id", ondelete="CASCADE"), index=True, nullable=False)
    investment_code = Column(String, nullable=False)
    investment_name = Column(String, nullable=False)
    units = Column(String, nullable=True)
    unit_price = Column(String, nullable=True)
    market_value = Column(String, nullable=True)
    percentage = Column(String, nullable=True)

    account = relationship("SygniaAccount", back_populates="holdings")


class SygniaRetirementComponent(Base):
    """Retirement fund component row (empty for non-RA accounts)."""
    __tablename__ = "sygnia_retirement_components"

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("sygnia_accounts.id", ondelete="CASCADE"), index=True, nullable=False)
    component = Column(String, nullable=False)
    market_value = Column(String, nullable=True)
    benefit_lines = Column(Text, nullable=True)

    account = relationship("SygniaAccount", back_populates="retirement_components")


class SygniaBeneficiary(Base):
    """Beneficiary row from the Sygnia portal (may be empty)."""
    __tablename__ = "sygnia_beneficiaries"

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("sygnia_accounts.id", ondelete="CASCADE"), index=True, nullable=False)
    name = Column(String, nullable=False)
    beneficiary_relationship = Column("relationship", String, nullable=True)
    allocation = Column(String, nullable=True)

    account = relationship("SygniaAccount", back_populates="beneficiaries")


class SygniaDebitOrder(Base):
    """Debit order details — at most one row per account."""
    __tablename__ = "sygnia_debit_orders"
    __table_args__ = (
        UniqueConstraint("account_id", name="uq_sygnia_debit_orders_account_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("sygnia_accounts.id", ondelete="CASCADE"), index=True, nullable=False)
    debit_order_amount = Column(String, nullable=True)
    escalation_rate = Column(String, nullable=True)
    escalation_month = Column(String, nullable=True)
    day_of_month = Column(String, nullable=True)
    effective_date = Column(String, nullable=True)
    linked_bank = Column(String, nullable=True)
    created_at = Column(DateTime, default=get_sast_now)
    updated_at = Column(DateTime, default=get_sast_now, onupdate=get_sast_now)

    account = relationship("SygniaAccount", back_populates="debit_order")
    allocations = relationship(
        "SygniaDebitOrderAllocation", back_populates="debit_order", cascade="all, delete-orphan"
    )


class SygniaDebitOrderAllocation(Base):
    """Fund allocation row for a debit order."""
    __tablename__ = "sygnia_debit_order_allocations"

    id = Column(Integer, primary_key=True, index=True)
    debit_order_id = Column(
        Integer, ForeignKey("sygnia_debit_orders.id", ondelete="CASCADE"), index=True, nullable=False
    )
    investment_code = Column(String, nullable=True)
    investment_name = Column(String, nullable=True)
    allocation = Column(String, nullable=True)

    debit_order = relationship("SygniaDebitOrder", back_populates="allocations")


class SygniaValueHistory(Base):
    """Daily portfolio value snapshot (T−1 from sync or month-end manual entry)."""
    __tablename__ = "sygnia_value_history"
    __table_args__ = (
        UniqueConstraint("account_id", "record_date", name="uq_sygnia_value_history_account_record_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("sygnia_accounts.id", ondelete="CASCADE"), index=True, nullable=False)
    record_date = Column(Date, index=True, nullable=False)
    portfolio_value = Column(Float, nullable=False, default=0)
    source = Column(String, nullable=False)
    created_at = Column(DateTime, default=get_sast_now)
    updated_at = Column(DateTime, default=get_sast_now, onupdate=get_sast_now)

    account = relationship("SygniaAccount", back_populates="value_history")


class SygniaContribution(Base):
    """Manual deposit/contribution for a Sygnia account (RA-style month entries)."""
    __tablename__ = "sygnia_contributions"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "contribution_date",
            name="uq_sygnia_contributions_account_contribution_date",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("sygnia_accounts.id", ondelete="CASCADE"), index=True, nullable=False)
    contribution_date = Column(Date, index=True, nullable=False)
    amount = Column(Float, nullable=False, default=0)
    created_at = Column(DateTime, default=get_sast_now)
    updated_at = Column(DateTime, default=get_sast_now, onupdate=get_sast_now)

    account = relationship("SygniaAccount", back_populates="contributions")


class ExternalInvestmentIdempotency(Base):
    """Replay cache for external Sheets investment trade creates."""
    __tablename__ = "external_investment_idempotency"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key", name="uq_external_investment_idempotency_user_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    idempotency_key = Column(String, nullable=False)
    request_hash = Column(String, nullable=False)
    response_json = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    created_at = Column(DateTime, default=get_sast_now)

    owner = relationship("User", back_populates="external_investment_idempotency")


class McpOAuthClient(Base):
    __tablename__ = "mcp_oauth_clients"

    client_id = Column(String(255), primary_key=True)
    payload = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=get_sast_now)


class McpOAuthGrant(Base):
    __tablename__ = "mcp_oauth_grants"
    __table_args__ = (Index("idx_mcp_oauth_grants_user", "user_id", "kind"),)

    token_hash = Column(String(64), primary_key=True)
    kind = Column(String(16), nullable=False)
    client_id = Column(String(255), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    partner_hash = Column(String(64), nullable=True)
    payload = Column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=True)


class PendingTransactionAnnotation(Base):
    __tablename__ = "pending_transaction_annotations"
    __table_args__ = (
        UniqueConstraint("user_id", "pending_key", name="uq_pending_annotations_user_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("investec_accounts.id", ondelete="CASCADE"), nullable=False)
    pending_key = Column(String, nullable=False, index=True)
    category = Column(String, nullable=True)
    funded_by_manual_account_id = Column(Integer, ForeignKey("manual_bank_accounts.id", ondelete="SET NULL"), nullable=True)
    funded_by_investec_account_id = Column(Integer, ForeignKey("investec_accounts.id", ondelete="SET NULL"), nullable=True)
    funded_amount = Column(Float, nullable=True)
    note = Column(String(255), nullable=True)
    waiting_for_cover = Column(Boolean, nullable=False, server_default="false", default=False)
    waiting_for_cover_note = Column(String(255), nullable=True)
    matched_transaction_id = Column(Integer, ForeignKey("bank_transactions.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(20), nullable=False, server_default="pending", default="pending")
    first_seen_at = Column(DateTime, nullable=True)
    last_seen_at = Column(DateTime, nullable=True)
    dismissed_at = Column(DateTime, nullable=True)
    transaction_date = Column(DateTime, nullable=True)
    restored_at = Column(DateTime, nullable=True)
    held_description = Column(String, nullable=True)
    held_amount = Column(Float, nullable=True)
    held_transaction_type = Column(String, nullable=True)


class TransactionSplit(Base):
    __tablename__ = "transaction_splits"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    transaction_id = Column(Integer, ForeignKey("bank_transactions.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = Column(Float, nullable=False)
    category = Column(String, nullable=False)
    funded_by_manual_account_id = Column(Integer, ForeignKey("manual_bank_accounts.id", ondelete="SET NULL"), nullable=True)
    funded_by_investec_account_id = Column(Integer, ForeignKey("investec_accounts.id", ondelete="SET NULL"), nullable=True)
    note = Column(String(255), nullable=True)
    created_at = Column(DateTime, default=get_sast_now)
