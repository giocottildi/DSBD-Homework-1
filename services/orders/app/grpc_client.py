import os
import time

import grpc

from services.proto import portfolio_pb2, portfolio_pb2_grpc

PORTFOLIO_GRPC_ADDR = os.getenv("PORTFOLIO_GRPC_ADDR", "127.0.0.1:50051")
GRPC_TIMEOUT = float(os.getenv("GRPC_TIMEOUT", "3.0"))


def apply_trade_grpc(
    order_id: str,
    user_id: int,
    symbol: str,
    quantity: int,
    price_cents: int,
    side: str
):
    """Chiama Portfolio via gRPC con timeout e retry limitati su errori transitori."""
    last_error = None
    retryable_codes = (
        grpc.StatusCode.UNAVAILABLE,
        grpc.StatusCode.DEADLINE_EXCEEDED,
    )

    for attempt in range(3):
        channel = grpc.insecure_channel(PORTFOLIO_GRPC_ADDR)
        stub = portfolio_pb2_grpc.PortfolioServiceStub(channel)
        request = portfolio_pb2.TradeRequest(
            order_id=order_id,
            user_id=user_id,
            symbol=symbol,
            quantity=quantity,
            price_cents=price_cents,
            side=side,
        )
        try:
            response = stub.ApplyTrade(request, timeout=GRPC_TIMEOUT)
            return {
                "success": response.success,
                "message": response.message,
                "cash_balance_cents": response.cash_balance_cents,
                "already_applied": response.already_applied,
            }
        except grpc.RpcError as exc:
            last_error = exc
            if exc.code() not in retryable_codes:
                raise
        finally:
            channel.close()

        if attempt < 2:
            time.sleep(0.3 * (attempt + 1))

    raise last_error
