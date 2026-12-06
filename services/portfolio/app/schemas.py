from pydantic import BaseModel


class HoldingResponse(BaseModel):
    symbol: str
    quantity: int


class PortfolioResponse(BaseModel):
    user_id: int
    cash_balance_cents: int
    holdings: list[HoldingResponse]
