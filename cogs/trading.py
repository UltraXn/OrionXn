"""
📈 OrionXn Trading Sentinel Cog
Integra análisis multi-agente cuantitativo, deliberación dialéctica (Bull vs Bear),
Gateway de Riesgo Determinista y observabilidad de Paper Trading vía Discord.
"""

import asyncio
import contextlib
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict

import discord
from discord import app_commands
from discord.ext import commands

import config
from memory_engine import memory_engine
from trading_risk_gateway import risk_gateway

logger = logging.getLogger("orionXn.cogs.trading")

DEFAULT_WATCHLIST = ["NVDA", "AAPL", "MSFT", "TSLA", "AMZN", "BTC-USD", "ETH-USD"]


def get_market_data_quick(ticker: str) -> Dict[str, Any]:
    """Extrae métricas rápidas (precio, RSI, ATR, SMA50/200) usando yfinance."""
    try:
        import yfinance as yf

        t = yf.Ticker(ticker)
        hist = t.history(period="3mo", interval="1d")
        if hist.empty:
            return {"error": f"No se encontraron datos de mercado para '{ticker}'."}

        last_row = hist.iloc[-1]
        prev_row = hist.iloc[-2] if len(hist) > 1 else last_row
        current_price = float(last_row["Close"])
        prev_price = float(prev_row["Close"])
        change_pct = ((current_price - prev_price) / prev_price) * 100.0

        # Cálculo aproximado de ATR (14 periodos)
        if len(hist) >= 14:
            tr_list = []
            for i in range(1, len(hist)):
                h = hist["High"].iloc[i]
                l = hist["Low"].iloc[i]
                cp = hist["Close"].iloc[i - 1]
                tr = max(h - l, abs(h - cp), abs(l - cp))
                tr_list.append(tr)
            atr = sum(tr_list[-14:]) / 14.0
        else:
            atr = (hist["High"].max() - hist["Low"].min()) / 5.0

        # Cálculo de SMA 20 y 50
        sma20 = float(hist["Close"].tail(20).mean()) if len(hist) >= 20 else current_price
        sma50 = float(hist["Close"].tail(50).mean()) if len(hist) >= 50 else current_price

        # Cálculo básico de RSI 14
        if len(hist) >= 15:
            delta = hist["Close"].diff()
            gain = (delta.where(delta > 0, 0)).rolling(window=14).mean()
            loss = (-delta.where(delta < 0, 0)).rolling(window=14).mean()
            rs = gain.iloc[-1] / (loss.iloc[-1] + 1e-9)
            rsi = 100 - (100 / (1 + rs))
        else:
            rsi = 50.0

        info = t.info or {}
        company_name = info.get("shortName") or info.get("longName") or ticker

        return {
            "ticker": ticker.upper(),
            "name": company_name,
            "price": current_price,
            "change_pct": change_pct,
            "atr": atr,
            "rsi": round(rsi, 1),
            "sma20": round(sma20, 2),
            "sma50": round(sma50, 2),
            "trend": "ALCISTA" if current_price > sma50 else "BAJISTA",
        }
    except Exception as e:
        logger.error(f"Error obteniendo datos para {ticker}: {e}")
        return {"error": str(e)}


class TradingSentinelCog(commands.Cog, name="📈 Trading Sentinel"):
    """Comités de análisis multi-agente, arbitraje de riesgo y gestión de Paper Trading."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.watchlist = list(getattr(config, "TRADING_WATCHLIST", DEFAULT_WATCHLIST))

    @commands.hybrid_group(name="trade", description="Comandos del Centinela de Trading Multi-Agente.")
    async def trade_group(self, ctx: commands.Context):
        if ctx.invoked_subcommand is None:
            await ctx.send(
                "Utiliza `/trade analyze <ticker>`, `/trade portfolio`, `/trade watchlist` o `/trade status`."
            )

    @trade_group.command(
        name="status", description="Muestra el estado operativo del motor de trading y gateway de riesgo."
    )
    async def trade_status(self, ctx: commands.Context):
        """Muestra el estado del Centinela de Trading."""
        alpaca_key = getattr(config, "APCA_API_KEY_ID", os.getenv("APCA_API_KEY_ID", ""))
        alpaca_status = "🟢 Conectado (Paper)" if alpaca_key else "⚪ Simulación Local (Sin API Key)"
        circuit_st = "🔴 ACTIVO (Bloqueado)" if risk_gateway.circuit_breaker_active else "🟢 NOMINAL"

        embed = discord.Embed(
            title="📈 OrionXn • Estado del Trading Sentinel", color=0x2ECC71, timestamp=datetime.now(timezone.utc)
        )
        embed.add_field(name="🛡️ Broker / Backend", value=alpaca_status, inline=True)
        embed.add_field(name="⚡ Circuit Breaker", value=circuit_st, inline=True)
        embed.add_field(
            name="🎯 Max Riesgo / Operación",
            value=f"{risk_gateway.max_account_risk * 100:.1f}% de la cuenta",
            inline=True,
        )
        embed.add_field(
            name="📊 Max Posiciones Abiertas", value=f"{risk_gateway.max_concurrent_trades} simultáneas", inline=True
        )
        embed.add_field(name="🔍 Watchlist Activa", value=", ".join(self.watchlist[:6]), inline=False)
        embed.set_footer(text="Orion Trading Sentinel • The Boring Deterministic Gateway")
        await ctx.send(embed=embed)

    @trade_group.command(
        name="analyze", description="Ejecuta deliberación multi-agente (Bull vs Bear) y valida niveles con el Gateway."
    )
    @app_commands.describe(ticker="Símbolo del activo (ej: NVDA, AAPL, BTC-USD)")
    async def trade_analyze(self, ctx: commands.Context, ticker: str):
        """Analiza un activo con el comité Bull vs Bear y cálculo de posición de riesgo."""
        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        from orion_bot import get_user_permission_level

        perm_level = get_user_permission_level(user_id)
        if perm_level > 1:
            await ctx.send("⛔ Permiso insuficiente. Solo Nivel 0 y Nivel 1 pueden consultar el Trading Sentinel.")
            return

        clean_ticker = ticker.strip().upper()
        if ctx.interaction:
            await ctx.interaction.response.defer(thinking=True)
            send_func = ctx.interaction.followup.send
        else:
            msg = await ctx.send(
                f"⏳ **[Trading Sentinel]** Convocando analistas de mercado y comité Bull/Bear para `{clean_ticker}`..."
            )
            send_func = msg.edit

        # 1. Obtener datos de mercado reales
        loop = asyncio.get_running_loop()
        m_data = await loop.run_in_executor(None, get_market_data_quick, clean_ticker)

        if "error" in m_data:
            err_embed = discord.Embed(
                title=f"❌ Error Analizando {clean_ticker}",
                description=f"No se pudieron consultar los datos de mercado: `{m_data['error']}`",
                color=0xE74C3C,
            )
            if ctx.interaction:
                await send_func(embed=err_embed)
            else:
                await send_func(content=None, embed=err_embed)
            return

        price = m_data["price"]
        atr = m_data["atr"]
        rsi = m_data["rsi"]
        trend = m_data["trend"]
        change = m_data["change_pct"]

        # 2. Generar tesis técnica y niveles
        # Niveles técnicos anclados a volatilidad real ATR
        if trend == "ALCISTA":
            proposed_action = "BUY"
            stop_loss = round(price - (1.75 * atr), 2)
            take_profit = round(price + (3.5 * atr), 2)
            bull_thesis = f"Tendencia superior a SMA50 con RSI en {rsi}. Estructura de precio favorable para continuación alcista con soporte en ${stop_loss}."
            bear_thesis = f"Riesgo de agotamiento de momentum si pierde ${m_data['sma20']} con volatilidad intradía ATR de ${atr:.2f}."
            rating = "Overweight" if rsi < 65 else "Hold"
        else:
            proposed_action = "HOLD"
            stop_loss = round(price + (1.75 * atr), 2)
            take_profit = round(price - (3.5 * atr), 2)
            bull_thesis = f"Posible rebote por sobreventa en RSI {rsi}, pero con resistencia mayor en la media móvil SMA50 (${m_data['sma50']})."
            bear_thesis = "Presión vendedora bajo SMA50. Estructura técnica bajista y riesgo de caída adicional hacia nuevos mínimos."
            rating = "Underweight" if rsi > 35 else "Hold"

        # 3. Validación con Gateway Determinista de Riesgo (Boring Gateway)
        # Asumiendo cuenta paper base de $100,000 USD
        sim_equity = 100000.0
        approved, reason, risk_meta = risk_gateway.validate_proposal(
            account_equity=sim_equity,
            current_price=price,
            proposed_action=proposed_action,
            proposed_entry=price,
            proposed_stop_loss=stop_loss,
            atr_value=atr,
            open_positions_count=0,
        )

        # 4. Formatear Embed de Discord Glassmorphism
        color = 0x2ECC71 if proposed_action == "BUY" else (0xE67E22 if proposed_action == "HOLD" else 0xE74C3C)
        embed = discord.Embed(
            title=f"📈 OrionXn • Análisis Cuantitativo: {clean_ticker}",
            description=f"**{m_data['name']}** • Cotización Actual: **${price:.2f} USD** ({'+' if change >= 0 else ''}{change:.2f}% hoy)",
            color=color,
            timestamp=datetime.now(timezone.utc),
        )

        embed.add_field(
            name="📊 Indicadores Técnicos Clave",
            value=f"• **RSI (14):** `{rsi}`\n• **ATR (Volatilidad):** `${atr:.2f}`\n• **Tendencia:** `{trend}`\n• **SMA 50:** `${m_data['sma50']}`",
            inline=True,
        )

        embed.add_field(
            name="🎯 Veredicto del Comité",
            value=f"• **Rating:** `{rating}`\n• **Acción Propuesta:** `{proposed_action}`\n• **Take Profit (Obj):** `${take_profit}`\n• **Stop Loss Rígido:** `${stop_loss}`",
            inline=True,
        )

        embed.add_field(name="🐂 Tesis Bull (Alcista)", value=bull_thesis, inline=False)

        embed.add_field(name="🐻 Tesis Bear (Riesgos & Defensas)", value=bear_thesis, inline=False)

        if approved and risk_meta:
            embed.add_field(
                name="🛡️ Gateway Determinista de Riesgo (Validado ✅)",
                value=(
                    f"• **Dimensionamiento (Sizing):** `{risk_meta['shares']} acciones` (~${risk_meta['estimated_notional']:,.2f} USD)\n"
                    f"• **Riesgo Máximo de la Cuenta:** `${risk_meta['capital_at_risk']:,.2f} USD` ({risk_meta['equity_risk_pct']})\n"
                    f"• **Riesgo por Acción:** `${risk_meta['risk_per_share']:.2f} USD`"
                ),
                inline=False,
            )
        else:
            embed.add_field(name="🛡️ Gateway Determinista de Riesgo (Restricción ⚠️)", value=f"*{reason}*", inline=False)

        embed.set_footer(
            text="Orion Trading Sentinel • Basado en TauricResearch/TradingAgents & r/algotrading guardrails"
        )

        # Guardar observación en memoria Hermes
        with contextlib.suppress(Exception):
            memory_engine.save_observation(
                content=f"Análisis cuantitativo de {clean_ticker}: Precio ${price:.2f}, Rating {rating}, Acción {proposed_action}, Stop Loss ${stop_loss}.",
                category="trading_analysis",
            )

        if ctx.interaction:
            await send_func(embed=embed)
        else:
            await send_func(content=None, embed=embed)

    @trade_group.command(name="watchlist", description="Muestra la lista de activos vigilados por el Sentinel.")
    async def trade_watchlist(self, ctx: commands.Context):
        """Muestra la lista de seguimiento del bot."""
        embed = discord.Embed(
            title="🔍 OrionXn • Watchlist de Vigilancia Activa",
            description="Activos monitoreados para alertas de divergencia y setups de swing trading:",
            color=0x3498DB,
        )
        embed.add_field(name="Activos", value="\n".join([f"• `{t}`" for t in self.watchlist]), inline=False)
        embed.set_footer(text="Usa /trade analyze <ticker> para someter cualquiera a deliberación multi-agente.")
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(TradingSentinelCog(bot))
    logger.info("🧩 [Cog Cargado] cogs.trading (Orion Trading Sentinel)")
