from typing import Literal
from pydantic import BaseModel, EmailStr, Field


class UserCreate(BaseModel):
    """Payload per la registrazione di un nuovo utente."""

    email: EmailStr
    name: str
    pwd: str


class WatchlistCreate(BaseModel):
    """Payload per l'aggiunta di un simbolo alla watchlist."""

    user_id: int = Field(gt=0)
    symbol: str = Field(min_length=1, max_length=10)


class OrderCreate(BaseModel):
    """Payload per l'invio di un ordine BUY/SELL."""

    user_id: int = Field(gt=0)
    symbol: str = Field(min_length=1, max_length=10)
    side: Literal["BUY", "SELL", "buy", "sell"]
    quantity: int = Field(gt=0)
