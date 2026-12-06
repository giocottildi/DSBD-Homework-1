from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class OrderCreate(BaseModel):
    user_id: int = Field(gt=0)
    symbol: str = Field(min_length=1, max_length=10)
    side: Literal["BUY", "SELL", "buy", "sell"]
    quantity: int = Field(gt=0)

    @field_validator("symbol")
    @classmethod
    def clean_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("Il simbolo non può essere vuoto")
        return cleaned

    @field_validator("side")
    @classmethod
    def clean_side(cls, value: str) -> str:
        return value.strip().upper()


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    idempotency_key: str
    user_id: int
    symbol: str
    side: str
    quantity: int
    price_cents: int | None = None
    price_date: date | None = None
    price_is_stale: bool | None = None
    status: str
    reason: str | None = None
    created_at: datetime
    updated_at: datetime
