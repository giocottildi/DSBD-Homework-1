from sqlalchemy.orm import Session
from services.portfolio.app.models import Portfolio, Holding, AppliedTrade


class OrderConflictError(ValueError):
    """Sollevata quando lo stesso order_id viene riusato con parametri diversi."""


def apply_trade(
    db: Session,
    user_id: int,
    symbol: str,
    quantity: int,
    price_cents: int,
    side: str,
    order_id: str | None = None
) -> dict:
    symbol = symbol.strip().upper()
    side = side.strip().upper()
    clean_order_id = order_id.strip() if order_id else None

    if quantity <= 0 or price_cents <= 0 or not symbol:
        raise ValueError("Simbolo, quantità e prezzo devono essere validi")

    if side not in ("BUY", "SELL"):
        raise ValueError("Lato dell'operazione non valido")

    # Controllo idempotenza: se questo order_id è già stato elaborato, restituiamo lo stesso esito
    if clean_order_id:
        existing_trade = db.query(AppliedTrade).filter(
            AppliedTrade.order_id == clean_order_id
        ).first()
        if existing_trade is not None:
            same_params = (
                existing_trade.user_id == user_id
                and existing_trade.symbol == symbol
                and existing_trade.side == side
                and existing_trade.quantity == quantity
                and existing_trade.price_cents == price_cents
            )
            if not same_params:
                raise OrderConflictError(
                    "Conflitto: order_id già utilizzato con parametri diversi"
                )
            return {
                "success": existing_trade.success,
                "message": existing_trade.message,
                "cash_balance_cents": existing_trade.cash_balance_cents,
                "already_applied": True,
            }

    portfolio = db.query(Portfolio).filter(
        Portfolio.user_id == user_id
    ).first()

    if portfolio is None:
        return _save_and_return_rejection(
            db=db,
            order_id=clean_order_id,
            user_id=user_id,
            symbol=symbol,
            side=side,
            quantity=quantity,
            price_cents=price_cents,
            message="Portafoglio non trovato",
            cash_balance_cents=0,
        )

    total_value = quantity * price_cents

    if side == "BUY":
        if portfolio.cash_balance_cents < total_value:
            return _save_and_return_rejection(
                db=db,
                order_id=clean_order_id,
                user_id=user_id,
                symbol=symbol,
                side=side,
                quantity=quantity,
                price_cents=price_cents,
                message="Saldo insufficiente",
                cash_balance_cents=portfolio.cash_balance_cents,
            )

        holding = db.query(Holding).filter(
            Holding.portfolio_id == portfolio.id,
            Holding.symbol == symbol
        ).first()

        if holding:
            holding.quantity += quantity
        else:
            holding = Holding(
                portfolio_id=portfolio.id,
                symbol=symbol,
                quantity=quantity
            )
            db.add(holding)

        portfolio.cash_balance_cents -= total_value

    else:  # SELL
        holding = db.query(Holding).filter(
            Holding.portfolio_id == portfolio.id,
            Holding.symbol == symbol
        ).first()

        if holding is None:
            return _save_and_return_rejection(
                db=db,
                order_id=clean_order_id,
                user_id=user_id,
                symbol=symbol,
                side=side,
                quantity=quantity,
                price_cents=price_cents,
                message="Non possiedi questo titolo",
                cash_balance_cents=portfolio.cash_balance_cents,
            )

        if holding.quantity < quantity:
            return _save_and_return_rejection(
                db=db,
                order_id=clean_order_id,
                user_id=user_id,
                symbol=symbol,
                side=side,
                quantity=quantity,
                price_cents=price_cents,
                message="Quantità di azioni insufficiente",
                cash_balance_cents=portfolio.cash_balance_cents,
            )

        holding.quantity -= quantity
        portfolio.cash_balance_cents += total_value

        if holding.quantity == 0:
            db.delete(holding)

    if clean_order_id:
        applied = AppliedTrade(
            order_id=clean_order_id,
            user_id=user_id,
            symbol=symbol,
            side=side,
            quantity=quantity,
            price_cents=price_cents,
            success=True,
            message="Operazione completata",
            cash_balance_cents=portfolio.cash_balance_cents,
        )
        db.add(applied)

    try:
        db.commit()
        db.refresh(portfolio)
    except Exception:
        db.rollback()
        raise

    return {
        "success": True,
        "message": "Operazione completata",
        "cash_balance_cents": portfolio.cash_balance_cents,
        "already_applied": False,
    }


def _save_and_return_rejection(
    db: Session,
    order_id: str | None,
    user_id: int,
    symbol: str,
    side: str,
    quantity: int,
    price_cents: int,
    message: str,
    cash_balance_cents: int,
) -> dict:
    if order_id:
        applied = AppliedTrade(
            order_id=order_id,
            user_id=user_id,
            symbol=symbol,
            side=side,
            quantity=quantity,
            price_cents=price_cents,
            success=False,
            message=message,
            cash_balance_cents=cash_balance_cents,
        )
        db.add(applied)
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise

    return {
        "success": False,
        "message": message,
        "cash_balance_cents": cash_balance_cents,
        "already_applied": False,
    }
