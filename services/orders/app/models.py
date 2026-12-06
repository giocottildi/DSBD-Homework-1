from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, Date, DateTime, Integer, String

from services.orders.app.database import Base


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Order(Base):
    __tablename__ = "orders"

    id = Column(String, primary_key=True, index=True)
    idempotency_key = Column(String, unique=True, index=True, nullable=False)
    user_id = Column(Integer, index=True, nullable=False)
    symbol = Column(String, nullable=False)
    side = Column(String, nullable=False)  # BUY o SELL
    quantity = Column(Integer, nullable=False)

    price_cents = Column(Integer, nullable=True)
    price_date = Column(Date, nullable=True)
    price_is_stale = Column(Boolean, nullable=True)

    # Stati possibili: PENDING, RETRYABLE, EXECUTED, REJECTED
    status = Column(String, nullable=False, default="PENDING")
    reason = Column(String, nullable=True)

    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
