import os

import httpx
from fastapi import FastAPI, Header, HTTPException, Response

from services.client.app.schemas import OrderCreate, UserCreate, WatchlistCreate

USERS_URL = os.getenv("USERS_URL", "http://users:8002")
MARKETDATA_URL = os.getenv("MARKETDATA_URL", "http://marketdata:8001")
PORTFOLIO_URL = os.getenv("PORTFOLIO_URL", "http://portfolio:8003")
ORDERS_URL = os.getenv("ORDERS_URL", "http://orders:8004")

HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "5.0"))
COLLECT_TIMEOUT = float(os.getenv("COLLECT_TIMEOUT", "30.0"))


app = FastAPI(
    title="Paper Trading Client Gateway",
    description="Unico punto di accesso esterno per le operazioni end-to-end sui microservizi",
    version="1.0.0",
)


def forward_request(
    method: str,
    url: str,
    *,
    json_body: dict | None = None,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: float = HTTP_TIMEOUT,
) -> Response:
    """Inoltra una richiesta HTTP a un microservizio interno preservando status e body."""
    try:
        upstream = httpx.request(
            method=method,
            url=url,
            json=json_body,
            params=params,
            headers=headers,
            timeout=timeout,
        )
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail=f"Timeout durante la comunicazione con il servizio interno: {exc}",
        ) from exc
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Servizio interno non raggiungibile: {exc}",
        ) from exc

    content_type = upstream.headers.get("content-type", "application/json")
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=content_type.split(";")[0],
    )


@app.get("/")
def home():
    """Endpoint informativo del gateway client."""
    return {"message": "Paper Trading Client Gateway is running!"}


@app.get("/health")
def health():
    """Endpoint di healthcheck del container gateway."""
    return {"status": "ok"}


# --- Users ---


@app.post("/users")
def create_user(payload: UserCreate):
    return forward_request(
        "POST",
        f"{USERS_URL}/users",
        json_body=payload.model_dump(mode="json"),
    )


@app.delete("/users/{email}")
def delete_user(email: str):
    return forward_request(
        "DELETE",
        f"{USERS_URL}/users/{email}",
    )


# --- Portfolio ---


@app.post("/portfolios/{user_id}")
def create_portfolio(user_id: int):
    return forward_request(
        "POST",
        f"{PORTFOLIO_URL}/portfolios/{user_id}",
    )


@app.get("/portfolios/{user_id}")
def get_portfolio(user_id: int):
    return forward_request(
        "GET",
        f"{PORTFOLIO_URL}/portfolios/{user_id}",
    )


# --- Market Data ---


@app.post("/watchlist")
def add_to_watchlist(payload: WatchlistCreate):
    return forward_request(
        "POST",
        f"{MARKETDATA_URL}/watchlist",
        json_body=payload.model_dump(mode="json"),
        timeout=COLLECT_TIMEOUT,
    )


@app.get("/watchlist/{user_id}")
def get_watchlist(user_id: int):
    return forward_request(
        "GET",
        f"{MARKETDATA_URL}/watchlist/{user_id}",
    )


@app.delete("/watchlist/{user_id}/{symbol}")
def remove_from_watchlist(user_id: int, symbol: str):
    return forward_request(
        "DELETE",
        f"{MARKETDATA_URL}/watchlist/{user_id}/{symbol}",
    )


@app.post("/prices/collect")
def collect_prices(
    symbol: str | None = None,
    period: str = "1mo",
):
    params = {"period": period}
    if symbol is not None:
        params["symbol"] = symbol
    return forward_request(
        "POST",
        f"{MARKETDATA_URL}/prices/collect",
        params=params,
        timeout=COLLECT_TIMEOUT,
    )


@app.get("/prices/{symbol}/latest")
def get_latest_price(symbol: str):
    return forward_request(
        "GET",
        f"{MARKETDATA_URL}/prices/{symbol}/latest",
    )


@app.get("/prices/{symbol}/average")
def get_average_price(symbol: str, days: int = 5):
    return forward_request(
        "GET",
        f"{MARKETDATA_URL}/prices/{symbol}/average",
        params={"days": days},
    )


# --- Orders ---


@app.post("/orders")
def create_order(
    payload: OrderCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
    return forward_request(
        "POST",
        f"{ORDERS_URL}/orders",
        json_body=payload.model_dump(mode="json"),
        headers=headers,
        timeout=COLLECT_TIMEOUT,
    )


@app.get("/orders/{order_id}")
def get_order(order_id: str):
    return forward_request(
        "GET",
        f"{ORDERS_URL}/orders/{order_id}",
    )


@app.get("/orders/user/{user_id}")
def get_user_orders(user_id: int):
    return forward_request(
        "GET",
        f"{ORDERS_URL}/orders/user/{user_id}",
    )
