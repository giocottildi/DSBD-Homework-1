from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)

from services.portfolio.app.database import Base


class Portfolio(Base):
    __tablename__ = "portfolios"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, unique=True, index=True, nullable=False)
    cash_balance_cents = Column(
        Integer,
        nullable=False,
        default=1000000
    )
    __table_args__ = (
        CheckConstraint(
            "cash_balance_cents >= 0",
            name="ck_portfolio_cash_nonnegative"
        ),
    )


class Holding(Base):
    __tablename__ = "holdings"
    id = Column(Integer, primary_key=True, index=True)
    portfolio_id = Column(
        Integer,
        ForeignKey("portfolios.id"),
        nullable=False
    )
    symbol = Column(String, nullable=False)
    quantity = Column(Integer, nullable=False, default=0)
    __table_args__ = (
        UniqueConstraint(
            "portfolio_id",
            "symbol",
            name="uq_portfolio_symbol"
        ),
        CheckConstraint(
            "quantity >= 0",
            name="ck_holding_quantity_nonnegative"
        ),
    )


class AppliedTrade(Base):
    """Registra ogni order_id già valutato per garantire l'idempotenza (Invariante 2)."""
    __tablename__ = "applied_trades"

    id = Column(Integer, primary_key=True, index=True)
    order_id = Column(String, unique=True, index=True, nullable=False)
    user_id = Column(Integer, nullable=False)
    symbol = Column(String, nullable=False)
    side = Column(String, nullable=False)
    quantity = Column(Integer, nullable=False)
    price_cents = Column(Integer, nullable=False)
    success = Column(Boolean, nullable=False)
    message = Column(String, nullable=False)
    cash_balance_cents = Column(Integer, nullable=False)
    created_at = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None)
    )
