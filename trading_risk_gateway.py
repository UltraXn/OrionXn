"""
🛡️ Orion Trading Risk Gateway (Deterministic Execution & Position Sizing Guard)
Based on r/algotrading consensus: "The Boring Deterministic Gateway"
Enforces strict quantitative mathematical boundaries over any LLM-generated trade proposals.
"""

import logging
import math
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("orionXn.trading.gateway")


class TradingRiskGateway:
    """
    Gateway de riesgo determinista. Ninguna orden pasa al broker (Alpaca / Paper)
    sin cumplir al 100% las reglas matemáticas y los límites de volatilidad.
    """

    def __init__(
        self,
        max_account_risk: float = 0.015,  # 1.5% max risk per trade
        max_concurrent_trades: int = 3,  # Max 3 open positions
        max_weekly_drawdown: float = 0.05,  # 5% circuit breaker
        max_spread_pct: float = 0.008,  # 0.8% max spread
        max_atr_stop_multiplier: float = 2.5,  # Stop Loss <= 2.5x ATR
    ):
        self.max_account_risk = max_account_risk
        self.max_concurrent_trades = max_concurrent_trades
        self.max_weekly_drawdown = max_weekly_drawdown
        self.max_spread_pct = max_spread_pct
        self.max_atr_stop_multiplier = max_atr_stop_multiplier
        self.circuit_breaker_active = False
        self.circuit_breaker_until = None

    def _validate_bid_ask_spread(
        self,
        current_price: float,
        bid_price: Optional[float],
        ask_price: Optional[float],
    ) -> Optional[Tuple[bool, str, Dict[str, Any]]]:
        """Validate bid/ask quotes and spread percentage when either quote is provided."""
        if bid_price is None and ask_price is None:
            return None
        if (
            bid_price is None
            or ask_price is None
            or not math.isfinite(bid_price)
            or not math.isfinite(ask_price)
            or bid_price <= 0
            or ask_price < bid_price
        ):
            return False, "🔴 Precios Bid/Ask inválidos o cruzados para calcular el spread.", {}
        spread_pct = (ask_price - bid_price) / current_price
        if not math.isfinite(spread_pct) or spread_pct > self.max_spread_pct:
            return (
                False,
                f"🔴 Spread excesivo ({spread_pct * 100:.2f}% > {self.max_spread_pct * 100:.2f}% permitido). Mercado ilíquido.",
                {},
            )
        return None

    def validate_proposal(
        self,
        account_equity: float,
        current_price: float,
        proposed_action: str,  # "BUY", "SELL", "HOLD"
        proposed_entry: float,
        proposed_stop_loss: Optional[float],
        atr_value: float,
        open_positions_count: int,
        bid_price: Optional[float] = None,
        ask_price: Optional[float] = None,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        """
        Valida rigurosamente la propuesta del agente de trading antes de permitir la orden.
        Retorna (aprobado: bool, razon: str, metadata: dict).
        """
        if not isinstance(proposed_action, str):
            return False, "Acción inválida: debe ser una cadena (BUY, SELL o HOLD).", {}

        action = proposed_action.strip().upper()
        if action == "HOLD":
            return False, "La recomendación es HOLD (sin ejecución requerida).", {}

        if action not in ("BUY", "SELL"):
            return False, f"Acción inválida '{action}'. Solo se permite BUY, SELL o HOLD.", {}

        # 1. Chequeo de Circuit Breaker
        if self.circuit_breaker_active:
            now = datetime.now(timezone.utc)
            if self.circuit_breaker_until and now < self.circuit_breaker_until:
                return False, "🔴 Circuit Breaker ACTIVO: Compras congeladas por límite de drawdown semanal.", {}
            self.circuit_breaker_active = False
            self.circuit_breaker_until = None

        # 2. Límite de Posiciones Concurrentes y Validación de Límites Numéricos
        if open_positions_count < 0:
            return False, "Conteo de posiciones abiertas inválido (negativo).", {}

        if open_positions_count >= self.max_concurrent_trades:
            return (
                False,
                f"🔴 Límite de posiciones concurrentes alcanzado ({open_positions_count}/{self.max_concurrent_trades}).",
                {},
            )

        if not math.isfinite(account_equity) or account_equity <= 0:
            return False, "Equity de cuenta inválido (no finito o menor o igual a 0).", {}

        if not math.isfinite(current_price) or current_price <= 0:
            return False, "Precio actual inválido (no finito o menor o igual a 0).", {}

        if not math.isfinite(atr_value) or atr_value < 0:
            return False, "ATR inválido (no finito o negativo).", {}

        # 3. Validación de Stop Loss y Niveles Lógicos
        if proposed_stop_loss is None or not math.isfinite(proposed_stop_loss) or proposed_stop_loss <= 0:
            return False, "🔴 RECHAZADO: Toda operación requiere Stop Loss numérico finito y positivo.", {}

        if action == "BUY" and proposed_stop_loss >= current_price:
            return (
                False,
                f"🔴 Lógica de Stop Loss inválida: En compra, Stop Loss ({proposed_stop_loss}) debe ser inferior al precio ({current_price}).",
                {},
            )

        if action == "SELL" and proposed_stop_loss <= current_price:
            return (
                False,
                f"🔴 Lógica de Stop Loss inválida: En venta corta, Stop Loss ({proposed_stop_loss}) debe ser superior al precio ({current_price}).",
                {},
            )

        # 4. Chequeo de Spread Bid/Ask
        spread_rejection = self._validate_bid_ask_spread(current_price, bid_price, ask_price)
        if spread_rejection is not None:
            return spread_rejection

        # 5. Chequeo de Coherencia ATR
        risk_per_share = abs(current_price - proposed_stop_loss)
        if not math.isfinite(risk_per_share) or risk_per_share <= 0:
            return False, "🔴 Riesgo por acción inválido o nulo.", {}

        if atr_value > 0 and risk_per_share > (self.max_atr_stop_multiplier * atr_value):
            return (
                False,
                f"🔴 Stop Loss demasiado amplio respecto a la volatilidad ({risk_per_share:.2f} > {self.max_atr_stop_multiplier}x ATR de {atr_value:.2f}).",
                {},
            )

        # 6. Cálculo Determinista de Position Sizing (Fórmula de Capital en Riesgo)
        max_loss_capital = account_equity * self.max_account_risk
        calculated_shares = max_loss_capital / risk_per_share

        # Protección adicional: No invertir más del 35% del equity total en una sola acción
        max_notional_capital = account_equity * 0.35
        shares_by_notional = max_notional_capital / current_price
        final_shares = min(calculated_shares, shares_by_notional)

        if not math.isfinite(final_shares) or not math.isfinite(final_shares * 10_000):
            return False, "Dimensionamiento de posición fuera de rango finito.", {}

        floored_shares = math.floor(final_shares * 10_000) / 10_000
        estimated_notional_raw = floored_shares * current_price
        if not math.isfinite(floored_shares) or floored_shares <= 0.0001 or not math.isfinite(estimated_notional_raw):
            return False, "Capital insuficiente para el dimensionamiento mínimo de la posición.", {}

        trade_metadata = {
            "approved": True,
            "action": action,
            "entry_price": current_price,
            "stop_loss": proposed_stop_loss,
            "atr": atr_value,
            "risk_per_share": risk_per_share,
            "capital_at_risk": max_loss_capital,
            "shares": floored_shares,
            "estimated_notional": round(estimated_notional_raw, 2),
            "equity_risk_pct": f"{self.max_account_risk * 100:.1f}%",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        return True, "✅ Propuesta validada por el Gateway Determinista de Riesgo.", trade_metadata


# Instancia global del gateway determinista
risk_gateway = TradingRiskGateway()
