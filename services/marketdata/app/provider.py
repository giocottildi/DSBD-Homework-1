import math
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

import yfinance as yf


def _fetch_from_yfinance(symbol: str, period: str):
    ticker = yf.Ticker(symbol)
    data = ticker.history(
        period=period,
        interval="1d",
        auto_adjust=False
    )
    if data.empty:
        return []

    prices = []
    for index, row in data.iterrows():
        values = [row["Open"], row["High"], row["Low"], row["Close"], row["Volume"]]
        if any(v is None or (isinstance(v, float) and math.isnan(v)) for v in values):
            continue

        prices.append({
            "date": index.date(),
            "open": float(row["Open"]),
            "high": float(row["High"]),
            "low": float(row["Low"]),
            "close": float(row["Close"]),
            "volume": int(row["Volume"])
        })
    return prices


def get_historical_prices(
    symbol: str,
    period: str = "1mo",
    timeout: float = 10.0,
    retries: int = 3
):
    last_error = None

    for attempt in range(retries):
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_fetch_from_yfinance, symbol, period)
        try:
            result = future.result(timeout=timeout)
            executor.shutdown(wait=False)
            return result
        except FuturesTimeoutError:
            last_error = TimeoutError(f"Timeout recupero prezzi per {symbol} dopo {timeout}s")
            executor.shutdown(wait=False)
        except Exception as exc:
            last_error = exc
            executor.shutdown(wait=False)

        if attempt < retries - 1:
            time.sleep(0.5 * (attempt + 1))

    if last_error:
        raise last_error
    return []
