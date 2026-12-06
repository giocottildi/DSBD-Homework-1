import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from services.marketdata.app.database import Base, engine, get_db, SessionLocal
from services.marketdata.app.models import Watchlist, StockPrice, CollectionStatus
from services.marketdata.app.schemas import (
    WatchlistCreate,
    WatchlistResponse,
    StockPriceResponse,
    AveragePriceResponse,
    CollectResponse
)
from services.marketdata.app.provider import get_historical_prices

USERS_URL = os.getenv("USERS_URL", "http://127.0.0.1:8002")
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "3.0"))
ENABLE_SCHEDULER = os.getenv("ENABLE_SCHEDULER", "true").lower() == "true"
NY_TZ = ZoneInfo("America/New_York")

Base.metadata.create_all(bind=engine)


def check_user_exists(user_id: int) -> bool:
    for attempt in range(3):
        try:
            response = httpx.get(
                f"{USERS_URL}/users/id/{user_id}/exists",
                timeout=HTTP_TIMEOUT
            )
            if response.status_code < 500:
                response.raise_for_status()
                return bool(response.json().get("exists", False))
        except httpx.RequestError:
            pass

        if attempt < 2:
            time.sleep(0.3 * (attempt + 1))

    raise HTTPException(
        status_code=503,
        detail="Il servizio Users non è al momento raggiungibile"
    )


def update_stock_prices(symbol: str, db: Session, period: str = "1mo") -> int:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    status_row = db.query(CollectionStatus).filter(
        CollectionStatus.symbol == symbol
    ).first()
    if status_row is None:
        status_row = CollectionStatus(symbol=symbol)
        db.add(status_row)

    status_row.last_attempt_at = now

    try:
        prices = get_historical_prices(symbol, period)
    except Exception as exc:
        status_row.last_status = "FAILED"
        status_row.last_error = str(exc)
        db.commit()
        raise HTTPException(
            status_code=502,
            detail=f"Errore durante il recupero dei prezzi di {symbol}"
        )

    if not prices:
        status_row.last_status = "FAILED"
        status_row.last_error = "Simbolo inesistente o nessun dato restituito dal provider"
        db.commit()
        raise HTTPException(
            status_code=404,
            detail=f"Simbolo inesistente o prezzi non disponibili per {symbol}"
        )

    existing_prices = db.query(StockPrice.date).filter(
        StockPrice.symbol == symbol
    ).all()
    existing_dates = {price.date for price in existing_prices}

    new_prices_count = 0
    for price in prices:
        if price["date"] not in existing_dates:
            new_price = StockPrice(
                symbol=symbol,
                date=price["date"],
                open=price["open"],
                high=price["high"],
                low=price["low"],
                close=price["close"],
                volume=price["volume"]
            )
            db.add(new_price)
            existing_dates.add(price["date"])
            new_prices_count += 1

    status_row.last_status = "OK"
    status_row.last_success_at = now
    status_row.last_error = None

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Errore durante il salvataggio dei prezzi"
        )

    return new_prices_count


def collect_all_watched_symbols(db: Session, period: str = "5d") -> CollectResponse:
    rows = db.query(Watchlist.symbol).distinct().all()
    symbols = [row.symbol for row in rows]

    collected = []
    failed = {}
    total_new_rows = 0

    for symbol in symbols:
        try:
            saved = update_stock_prices(symbol, db, period=period)
            collected.append(symbol)
            total_new_rows += saved
        except HTTPException as exc:
            failed[symbol] = str(exc.detail)
        except Exception as exc:
            failed[symbol] = str(exc)

    return CollectResponse(
        collected_symbols=collected,
        failed_symbols=failed,
        new_rows_saved=total_new_rows
    )


def get_last_expected_nyse_close_date(now_utc: datetime | None = None) -> date:
    if now_utc is None:
        now_ny = datetime.now(NY_TZ)
    else:
        now_ny = now_utc.replace(tzinfo=timezone.utc).astimezone(NY_TZ)

    # NYSE chiude alle 16:00 NY; consideriamo disponibili i dati dalle 16:15 NY
    day = now_ny.date()
    if now_ny.weekday() >= 5:
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        return day

    if (now_ny.hour, now_ny.minute) < (16, 15):
        day -= timedelta(days=1)
        while day.weekday() >= 5:
            day -= timedelta(days=1)
    return day


def compute_is_stale(latest_price_date: date, status_row: CollectionStatus | None) -> bool:
    if status_row is not None and status_row.last_status == "FAILED":
        return True

    expected_date = get_last_expected_nyse_close_date()
    if latest_price_date >= expected_date:
        return False

    # Se la raccolta è riuscita dopo l'ultima chiusura attesa (es. giorno festivo USA), il dato è comunque aggiornato
    if status_row is not None and status_row.last_status == "OK" and status_row.last_success_at is not None:
        success_ny = status_row.last_success_at.replace(tzinfo=timezone.utc).astimezone(NY_TZ)
        if success_ny.date() > expected_date:
            return False
        if success_ny.date() == expected_date and (success_ny.hour, success_ny.minute) >= (16, 15):
            return False

    return True


def daily_scheduler_loop(stop_event: threading.Event):
    last_run_ny_date = None

    while not stop_event.is_set():
        now_ny = datetime.now(NY_TZ)
        is_weekday = now_ny.weekday() < 5
        after_close = (now_ny.hour, now_ny.minute) >= (16, 15)

        if is_weekday and after_close and last_run_ny_date != now_ny.date():
            db = SessionLocal()
            try:
                collect_all_watched_symbols(db, period="5d")
            except Exception:
                pass
            finally:
                db.close()
            last_run_ny_date = now_ny.date()

        stop_event.wait(60)


@asynccontextmanager
async def lifespan(app: FastAPI):
    stop_event = threading.Event()
    scheduler_thread = None

    if ENABLE_SCHEDULER:
        scheduler_thread = threading.Thread(
            target=daily_scheduler_loop,
            args=(stop_event,),
            daemon=True
        )
        scheduler_thread.start()

    yield

    if scheduler_thread is not None:
        stop_event.set()
        scheduler_thread.join(timeout=2)


app = FastAPI(
    title="Market Data Service",
    description="Microservizio per la gestione dei dati di mercato",
    version="1.0.0",
    lifespan=lifespan
)


@app.get("/")
def home():
    return {"message": "Market Data Service is running!"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post(
    "/watchlist",
    response_model=WatchlistResponse,
    status_code=status.HTTP_201_CREATED
)
def add_to_watchlist(
    request: WatchlistCreate,
    db: Session = Depends(get_db)
):
    symbol = request.symbol.strip().upper()
    if not symbol:
        raise HTTPException(
            status_code=400,
            detail="Simbolo non valido"
        )

    if not check_user_exists(request.user_id):
        raise HTTPException(
            status_code=404,
            detail="Utente non trovato"
        )

    existing = db.query(Watchlist).filter(
        Watchlist.user_id == request.user_id,
        Watchlist.symbol == symbol
    ).first()

    if existing:
        raise HTTPException(
            status_code=409,
            detail="Titolo già presente nella watchlist"
        )

    # Quando un utente inizia a seguire un titolo, recuperiamo lo storico degli ultimi 30 giorni
    has_prices = db.query(StockPrice.id).filter(
        StockPrice.symbol == symbol
    ).first()
    if has_prices is None:
        update_stock_prices(symbol, db, period="1mo")

    new_item = Watchlist(
        user_id=request.user_id,
        symbol=symbol
    )
    db.add(new_item)

    try:
        db.commit()
        db.refresh(new_item)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Titolo già presente nella watchlist"
        )

    return new_item


@app.get(
    "/watchlist/{user_id}",
    response_model=list[WatchlistResponse]
)
def get_watchlist(
    user_id: int,
    db: Session = Depends(get_db)
):
    items = db.query(Watchlist).filter(
        Watchlist.user_id == user_id
    ).all()

    return items


@app.delete("/watchlist/{user_id}/{symbol}")
def remove_from_watchlist(
    user_id: int,
    symbol: str,
    db: Session = Depends(get_db)
):
    symbol = symbol.strip().upper()

    item = db.query(Watchlist).filter(
        Watchlist.user_id == user_id,
        Watchlist.symbol == symbol
    ).first()

    if item is None:
        raise HTTPException(
            status_code=404,
            detail="Titolo non presente nella watchlist"
        )

    db.delete(item)
    db.commit()

    return {
        "message": "Titolo rimosso dalla watchlist",
        "user_id": user_id,
        "symbol": symbol
    }


@app.post("/prices/collect", response_model=CollectResponse)
def trigger_collection(
    symbol: str | None = None,
    period: str = "1mo",
    db: Session = Depends(get_db)
):
    if symbol is not None:
        clean_symbol = symbol.strip().upper()
        try:
            saved = update_stock_prices(clean_symbol, db, period=period)
            return CollectResponse(
                collected_symbols=[clean_symbol],
                failed_symbols={},
                new_rows_saved=saved
            )
        except HTTPException as exc:
            return CollectResponse(
                collected_symbols=[],
                failed_symbols={clean_symbol: str(exc.detail)},
                new_rows_saved=0
            )

    return collect_all_watched_symbols(db, period=period)


@app.get(
    "/prices/{symbol}/latest",
    response_model=StockPriceResponse
)
def get_latest_price(
    symbol: str,
    db: Session = Depends(get_db)
):
    symbol = symbol.strip().upper()

    price = db.query(StockPrice).filter(
        StockPrice.symbol == symbol
    ).order_by(
        StockPrice.date.desc()
    ).first()

    if price is None:
        raise HTTPException(
            status_code=404,
            detail="Prezzi non disponibili per questo titolo"
        )

    status_row = db.query(CollectionStatus).filter(
        CollectionStatus.symbol == symbol
    ).first()

    return StockPriceResponse(
        symbol=price.symbol,
        date=price.date,
        open=price.open,
        high=price.high,
        low=price.low,
        close=price.close,
        volume=price.volume,
        is_stale=compute_is_stale(price.date, status_row),
        collection_status=status_row.last_status if status_row else None,
        last_collected_at=status_row.last_success_at if status_row else None
    )


@app.get(
    "/prices/{symbol}/average",
    response_model=AveragePriceResponse
)
def get_average_price(
    symbol: str,
    days: int = 5,
    db: Session = Depends(get_db)
):
    symbol = symbol.strip().upper()

    if days <= 0:
        raise HTTPException(
            status_code=400,
            detail="Il numero di giorni deve essere maggiore di zero"
        )

    prices = db.query(StockPrice).filter(
        StockPrice.symbol == symbol
    ).order_by(
        StockPrice.date.desc()
    ).limit(days).all()

    if not prices:
        raise HTTPException(
            status_code=404,
            detail="Prezzi non disponibili per questo titolo"
        )

    average = sum(price.close for price in prices) / len(prices)
    status_row = db.query(CollectionStatus).filter(
        CollectionStatus.symbol == symbol
    ).first()

    return AveragePriceResponse(
        symbol=symbol,
        days=len(prices),
        average_close=round(average, 2),
        is_stale=compute_is_stale(prices[0].date, status_row),
        collection_status=status_row.last_status if status_row else None,
        last_collected_at=status_row.last_success_at if status_row else None
    )
