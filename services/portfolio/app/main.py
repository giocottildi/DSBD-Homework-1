import os
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from services.portfolio.app.database import Base, engine, get_db
from services.portfolio.app.models import Portfolio, Holding
from services.portfolio.app.schemas import PortfolioResponse, HoldingResponse
from services.portfolio.app.grpc_server import start_grpc_server

USERS_URL = os.getenv("USERS_URL", "http://127.0.0.1:8002")
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "3.0"))

Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    grpc_server = start_grpc_server()
    yield
    grpc_server.stop(grace=5)


app = FastAPI(
    title="Portfolio Service",
    description="Microservizio per la gestione dei portafogli",
    version="1.0.0",
    lifespan=lifespan
)


def check_user_exists(user_id: int) -> bool:
    for attempt in range(3):
        try:
            response = httpx.get(
                f"{USERS_URL}/users/id/{user_id}/exists",
                timeout=HTTP_TIMEOUT
            )
            if response.status_code < 500:
                response.raise_for_status()
                return bool(response.json()["exists"])
        except httpx.RequestError:
            pass

        if attempt < 2:
            time.sleep(0.3 * (attempt + 1))

    raise HTTPException(
        status_code=503,
        detail="Il servizio Users non è al momento raggiungibile"
    )


@app.get("/")
def home():
    return {"message": "Portfolio Service is running!"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/portfolios/{user_id}", status_code=status.HTTP_201_CREATED)
def create_portfolio(user_id: int, db: Session = Depends(get_db)):
    existing = db.query(Portfolio).filter(
        Portfolio.user_id == user_id
    ).first()

    if existing:
        raise HTTPException(
            status_code=409,
            detail="Il portafoglio esiste già"
        )

    if not check_user_exists(user_id):
        raise HTTPException(
            status_code=404,
            detail="Utente non trovato"
        )

    portfolio = Portfolio(
        user_id=user_id,
        cash_balance_cents=1000000
    )

    db.add(portfolio)

    try:
        db.commit()
        db.refresh(portfolio)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Il portafoglio esiste già"
        )

    return {
        "message": "Portafoglio creato",
        "user_id": portfolio.user_id,
        "cash_balance_cents": portfolio.cash_balance_cents
    }


@app.get("/portfolios/{user_id}", response_model=PortfolioResponse)
def get_portfolio(user_id: int, db: Session = Depends(get_db)):
    portfolio = db.query(Portfolio).filter(
        Portfolio.user_id == user_id
    ).first()

    if portfolio is None:
        raise HTTPException(
            status_code=404,
            detail="Portafoglio non trovato"
        )

    holdings = db.query(Holding).filter(
        Holding.portfolio_id == portfolio.id
    ).all()

    return PortfolioResponse(
        user_id=portfolio.user_id,
        cash_balance_cents=portfolio.cash_balance_cents,
        holdings=[
            HoldingResponse(
                symbol=h.symbol,
                quantity=h.quantity
            )
            for h in holdings
        ]
    )
