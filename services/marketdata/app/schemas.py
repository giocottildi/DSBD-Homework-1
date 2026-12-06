from datetime import date, datetime
from pydantic import BaseModel, Field


class WatchlistCreate(BaseModel):
    user_id: int = Field(gt=0)
    symbol: str = Field(min_length=1, max_length=10)


class WatchlistResponse(BaseModel):
    user_id: int
    symbol: str


class StockPriceResponse(BaseModel):
    symbol: str
    date: date
    open: float
    high: float
    low: float
    close: float
    volume: int
    is_stale: bool = False
    collection_status: str | None = None
    last_collected_at: datetime | None = None


class AveragePriceResponse(BaseModel):
    symbol: str
    days: int
    average_close: float
    is_stale: bool = False
    collection_status: str | None = None
    last_collected_at: datetime | None = None


class CollectResponse(BaseModel):
    collected_symbols: list[str]
    failed_symbols: dict[str, str]
    new_rows_saved: int
