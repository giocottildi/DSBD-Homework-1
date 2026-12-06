import os
from concurrent import futures

import grpc

from services.proto import portfolio_pb2, portfolio_pb2_grpc
from services.portfolio.app.database import SessionLocal
from services.portfolio.app.operations import OrderConflictError, apply_trade

class PortfolioServicer(
    portfolio_pb2_grpc.PortfolioServiceServicer
):

    def ApplyTrade(self, request, context):
        db = SessionLocal()

        try:
            result = apply_trade(
                db=db,
                user_id=request.user_id,
                symbol=request.symbol,
                quantity=request.quantity,
                price_cents=request.price_cents,
                side=request.side.upper(),
                order_id=request.order_id or None,
            )

            return portfolio_pb2.TradeResponse(
                success=result["success"],
                message=result["message"],
                cash_balance_cents=result["cash_balance_cents"],
                already_applied=result["already_applied"],
            )

        except OrderConflictError as e:
            db.rollback()
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(e))

        except ValueError as e:
            db.rollback()
            return portfolio_pb2.TradeResponse(
                success=False,
                message=str(e),
                cash_balance_cents=0,
                already_applied=False,
            )

        except Exception:
            db.rollback()
            context.abort(
                grpc.StatusCode.INTERNAL,
                "Errore interno durante l'elaborazione dell'operazione"
            )

        finally:
            db.close()


def start_grpc_server():
    grpc_port = os.getenv("PORTFOLIO_GRPC_PORT", "50051")
    server = grpc.server(
        futures.ThreadPoolExecutor(max_workers=10)
    )

    portfolio_pb2_grpc.add_PortfolioServiceServicer_to_server(
        PortfolioServicer(),
        server
    )

    server.add_insecure_port(f"[::]:{grpc_port}")
    server.start()

    print(f"Portfolio gRPC Server in ascolto sulla porta {grpc_port}")

    return server
