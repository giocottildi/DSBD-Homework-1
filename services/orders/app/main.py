import os
import time
import uuid
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

import grpc
import httpx
from fastapi import FastAPI, Depends, Header, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from services.orders.app.database import Base, engine, get_db
from services.orders.app.grpc_client import apply_trade_grpc
from services.orders.app.models import Order
from services.orders.app.schemas import OrderCreate, OrderResponse


MARKETDATA_URL = os.getenv("MARKETDATA_URL", "http://127.0.0.1:8001")
PORTFOLIO_URL = os.getenv("PORTFOLIO_URL", "http://127.0.0.1:8003")
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "3.0"))
COLLECT_TIMEOUT = float(os.getenv("COLLECT_TIMEOUT", "15.0"))

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Orders Service",
    description="Microservizio per la ricezione e l'esecuzione degli ordini",
    version="1.0.0"
)


def http_request_with_retry(
    method: str,
    url: str,
    timeout: float = HTTP_TIMEOUT
) -> httpx.Response:
    last_error = None

    for attempt in range(3):
        try:
            response = httpx.request(method, url, timeout=timeout)
            if response.status_code < 500:
                return response
            last_error = httpx.HTTPStatusError(
                f"Errore {response.status_code}",
                request=response.request,
                response=response
            )
        except httpx.RequestError as exc:
            last_error = exc

        if attempt < 2:
            time.sleep(0.3 * (attempt + 1))

    raise HTTPException(
        status_code=503,
        detail=f"Servizio esterno temporaneamente non raggiungibile: {last_error}"
    )


def get_portfolio(user_id: int) -> dict | None:
    response = http_request_with_retry("GET", f"{PORTFOLIO_URL}/portfolios/{user_id}")
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def get_latest_price(symbol: str) -> dict | None:
    response = http_request_with_retry("GET", f"{MARKETDATA_URL}/prices/{symbol}/latest")
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def collect_symbol_price(symbol: str, period: str = "1mo") -> dict:
    response = http_request_with_retry(
        "POST",
        f"{MARKETDATA_URL}/prices/collect?symbol={symbol}&period={period}",
        timeout=COLLECT_TIMEOUT
    )
    response.raise_for_status()
    return response.json()


def same_order_payload(order: Order, req: OrderCreate) -> bool:
    return (
        order.user_id == req.user_id
        and order.symbol == req.symbol
        and order.side == req.side
        and order.quantity == req.quantity
    )


def mark_rejected(db: Session, order: Order, reason: str) -> Order:
    order.status = "REJECTED"
    order.reason = reason
    db.commit()
    db.refresh(order)
    return order


@app.get("/")
def home():
    return {"message": "Orders Service is running!"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post(
    "/orders",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED
)
def create_order(
    order_req: OrderCreate,
    response: Response,
    idempotency_key: str = Header(alias="Idempotency-Key"),
    db: Session = Depends(get_db)
):
    key = idempotency_key.strip()
    if not key:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Idempotency-Key non può essere vuota"
        )

    # 1. Controllo idempotenza: se la chiave esiste già, gestiamo replay o conflitto
    existing = db.query(Order).filter(
        Order.idempotency_key == key
    ).with_for_update().first()

    if existing is not None:
        if not same_order_payload(existing, order_req):
            raise HTTPException(
                status_code=409,
                detail="Idempotency-Key già utilizzata con parametri diversi"
            )
        if existing.status in ("EXECUTED", "REJECTED"):
            response.status_code = status.HTTP_200_OK
            return existing
        if existing.status == "PENDING":
            raise HTTPException(
                status_code=409,
                detail="Ordine con questa Idempotency-Key già in elaborazione"
            )
        # Se era RETRYABLE (es. 503 o prezzo aggiornato da 409), riprendiamo con lo stesso order_id
        order = existing
        order.status = "PENDING"
        db.commit()
    else:
        order = Order(
            id=str(uuid.uuid4()),
            idempotency_key=key,
            user_id=order_req.user_id,
            symbol=order_req.symbol,
            side=order_req.side,
            quantity=order_req.quantity,
            status="PENDING",
        )
        db.add(order)
        try:
            db.commit()
            db.refresh(order)
        except IntegrityError:
            db.rollback()
            concurrent = db.query(Order).filter(Order.idempotency_key == key).first()
            if concurrent is None:
                raise HTTPException(status_code=500, detail="Errore salvataggio ordine")
            if not same_order_payload(concurrent, order_req):
                raise HTTPException(
                    status_code=409,
                    detail="Idempotency-Key già utilizzata con parametri diversi"
                )
            if concurrent.status in ("EXECUTED", "REJECTED"):
                response.status_code = status.HTTP_200_OK
                return concurrent
            raise HTTPException(
                status_code=409,
                detail="Ordine con questa Idempotency-Key già in elaborazione"
            )

    # Se l'ordine aveva già risolto il prezzo (retry dopo errore gRPC), riusiamo lo stesso price_cents
    if order.price_cents is not None:
        price_cents = order.price_cents
    else:
        # 3. Se SELL, verifichiamo che il portafoglio esista e possieda il titolo
        if order.side == "SELL":
            try:
                portfolio = get_portfolio(order.user_id)
            except HTTPException as exc:
                order.status = "RETRYABLE"
                order.reason = exc.detail
                db.commit()
                raise

            if portfolio is None:
                return mark_rejected(db, order, "Portafoglio non trovato")

            holding = next(
                (h for h in portfolio.get("holdings", []) if h["symbol"] == order.symbol),
                None
            )
            if holding is None:
                return mark_rejected(db, order, "Non possiedi questo titolo")
            if holding["quantity"] < order.quantity:
                return mark_rejected(db, order, "Quantità di azioni insufficiente")

        # 4. Controllo esistenza simbolo e prezzo di mercato aggiornato
        try:
            price_data = get_latest_price(order.symbol)
        except HTTPException as exc:
            order.status = "RETRYABLE"
            order.reason = exc.detail
            db.commit()
            raise

        if price_data is None:
            # Simbolo assente in marketdata.db: proviamo a verificarlo e scaricarlo da Yahoo Finance
            try:
                collect_res = collect_symbol_price(order.symbol, period="1mo")
            except HTTPException as exc:
                order.status = "RETRYABLE"
                order.reason = exc.detail
                db.commit()
                raise

            if order.symbol not in collect_res.get("collected_symbols", []):
                err_msg = collect_res.get("failed_symbols", {}).get(
                    order.symbol,
                    f"Simbolo inesistente o prezzi non disponibili per {order.symbol}"
                )
                if "Errore durante il recupero" in err_msg:
                    order.status = "RETRYABLE"
                    order.reason = err_msg
                    db.commit()
                    raise HTTPException(status_code=503, detail=err_msg)
                return mark_rejected(db, order, err_msg)

            try:
                price_data = get_latest_price(order.symbol)
            except HTTPException as exc:
                order.status = "RETRYABLE"
                order.reason = exc.detail
                db.commit()
                raise

            if price_data is None:
                return mark_rejected(
                    db, order, f"Simbolo inesistente o prezzi non disponibili per {order.symbol}"
                )

        # Se il prezzo salvato NON è aggiornato, lo aggiorniamo e restituiamo errore 409
        if price_data.get("is_stale", False):
            updated = False
            try:
                collect_res = collect_symbol_price(order.symbol, period="5d")
                updated = order.symbol in collect_res.get("collected_symbols", [])
            except HTTPException:
                updated = False

            order.status = "RETRYABLE"
            if updated:
                msg = "Prezzo non aggiornato, raccolta eseguita: riprova l'ordine"
                status_code = 409
            else:
                msg = "Prezzo non aggiornato e aggiornamento fallito, riprova più tardi"
                status_code = 503
            order.reason = msg
            db.commit()
            raise HTTPException(status_code=status_code, detail=msg)

        price_cents = int(
            (Decimal(str(price_data["close"])) * Decimal("100")).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
        order.price_cents = price_cents
        order.price_date = date.fromisoformat(price_data["date"])
        order.price_is_stale = False
        db.commit()

    # 5. Chiamata gRPC verso Portfolio passando order.id per l'idempotenza at-most-once
    try:
        trade_result = apply_trade_grpc(
            order_id=order.id,
            user_id=order.user_id,
            symbol=order.symbol,
            quantity=order.quantity,
            price_cents=price_cents,
            side=order.side,
        )
    except grpc.RpcError as exc:
        if exc.code() in (grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED):
            order.status = "RETRYABLE"
            order.reason = f"Portfolio temporaneamente non raggiungibile ({exc.code().name})"
            db.commit()
            raise HTTPException(
                status_code=503,
                detail="Portfolio non raggiungibile, ritenta con la stessa Idempotency-Key"
            )
        return mark_rejected(db, order, exc.details() or "Errore gRPC da Portfolio")

    if trade_result["success"]:
        order.status = "EXECUTED"
    else:
        order.status = "REJECTED"

    order.reason = trade_result["message"]
    db.commit()
    db.refresh(order)

    return order


@app.get("/orders/{order_id}", response_model=OrderResponse)
def get_order(order_id: str, db: Session = Depends(get_db)):
    order = db.query(Order).filter(Order.id == order_id).first()
    if order is None:
        raise HTTPException(
            status_code=404,
            detail="Ordine non trovato"
        )
    return order


@app.get("/orders/user/{user_id}", response_model=list[OrderResponse])
def get_user_orders(user_id: int, db: Session = Depends(get_db)):
    orders = db.query(Order).filter(
        Order.user_id == user_id
    ).order_by(
        Order.created_at.desc()
    ).all()
    return orders
