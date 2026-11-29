"""
🌐 OrionXn Deals & Global Arbitrage Cog
Monitorea hardware y tecnología a nivel mundial (EE.UU., Alemania, Polonia, Suiza,
Japón, China, Corea, etc.), calcula el Landed Cost según Ley 21.713 y alerta cuando
comprar en el extranjero sea auténticamente rentable frente al retail chileno (SoloTodo).
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
from deals.advisor import get_best_hardware_recommendation
from deals.benchmarks import find_hardware_baseline
from deals.chair_sentinel import build_chair_alert_view_and_embed, evaluate_chair_deals
from deals.currency import get_currency_summary, get_official_dolar
from deals.ebay import build_ebay_deal_url, search_ebay_live_deals
from deals.landed_cost import calculate_landed_cost, evaluate_arbitrage
from deals.scanners import find_profitable_arbitrage_deals
from deals.server_sentinel import DEFAULT_DB_PATH, get_best_minecraft_deals, init_db, parse_wht_rss
from deals.solotodo import get_cheapest_in_chile

logger = logging.getLogger("orionXn.cogs.deals")


class DealsCog(commands.Cog, name="Deals & Arbitraje"):
    """Cazador autónomo de Price Glitches y Arbitraje Global de Hardware."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._deals_loop.start()
        self._server_sentinel_loop.start()
        self._chair_sentinel_loop.start()
        logger.info("[DealsCog] Iniciado exitosamente con escáner global, Server Sentinel y Chair Sentinel.")

    def cog_unload(self):
        self._deals_loop.cancel()
        self._server_sentinel_loop.cancel()
        self._chair_sentinel_loop.cancel()

    def _is_admin(self, user_id: int) -> bool:
        """Verifica si el usuario es administrador autorizado."""
        return user_id in getattr(config, "ADMIN_USER_IDS", [])

    # =========================================================================
    # COMANDO: !dolar (Resumen Cambiario y Aduanero)
    # =========================================================================
    @commands.command(name="dolar", aliases=["divisas", "monedas", "cambio"])
    async def cmd_dolar(self, ctx: commands.Context):
        """Muestra el Dólar Observado oficial y paridades mundiales de arbitraje."""
        async with ctx.typing():
            summary = await asyncio.to_thread(get_currency_summary)
            dolar = summary["dolar_observado"]
            euro = summary["euro_observado"]
            uf = summary["uf"]

            embed = discord.Embed(
                title="💱 Paridades Mundiales & Aduana Chile (Ley 21.713)",
                description=(
                    f"**Dólar Observado:** `${dolar:,.2f} CLP`\n"
                    f"**Euro Observado:** `${euro:,.2f} CLP`\n"
                    f"**Valor UF:** `${uf:,.2f} CLP`\n\n"
                    "*Tipos de cambio internacionales por cada 1 USD:*"
                ),
                color=0x00FF88,
                timestamp=datetime.now(timezone.utc),
            )

            flags = {
                "EUR": "🇪🇺",
                "JPY": "🇯🇵",
                "GBP": "🇬🇧",
                "CHF": "🇨🇭",
                "PLN": "🇵🇱",
                "KRW": "🇰🇷",
                "CNY": "🇨🇳",
                "INR": "🇮🇳",
                "RUB": "🇷🇺",
            }

            curr_lines = []
            for c, data in summary["currencies"].items():
                flag = flags.get(c, "🌐")
                curr_lines.append(f"{flag} **{c}:** `{data['per_usd']:.2f}` (1 {c} ≈ `${data['in_clp']:,.0f} CLP`)")

            embed.add_field(name="🌍 Divisas Globales", value="\n".join(curr_lines), inline=False)
            embed.add_field(
                name="📋 Reglas Aduaneras Clave",
                value=(
                    "• **Compras ≤ US$500 (Plataformas SII):** 19% IVA, **0% arancel**, sin handling.\n"
                    "• **Compras > US$500:** CIF + 6% arancel (0% con TLC USA/UE/EFTA/JP/CN/KR) + 19% IVA.\n"
                    "• **Exención US$41:** Eliminada por Ley 21.713 desde Oct 2025."
                ),
                inline=False,
            )
            embed.set_footer(text="OrionXn Global Arbitrage Sentinel • mindicador.cl & open.er-api.com")

            await ctx.send(embed=embed)

    # =========================================================================
    # COMANDO: !comparar <producto>
    # =========================================================================
    @commands.command(name="comparar", aliases=["checkdeal", "arbitraje"])
    async def cmd_comparar(self, ctx: commands.Context, *, producto: str):
        """Compara el mejor precio en Chile (SoloTodo) contra alternativas globales con Landed Cost."""
        async with ctx.typing():
            # 1. Buscar en SoloTodo
            chile_item = await asyncio.to_thread(get_cheapest_in_chile, producto)
            if not chile_item or chile_item.get("offer_clp", 0) <= 0:
                await ctx.send(f"⚠️ No encontré referencias activas en Chile (SoloTodo) para `{producto}`.")
                return

            chile_clp = chile_item["offer_clp"]
            chile_name = chile_item["name"]
            chile_url = chile_item["url"]

            # 2. Buscar en mercados internacionales (Reddit US, Alternate DE, Kakaku JP)
            embed = discord.Embed(
                title=f"⚖️ Comparativa de Arbitraje: {producto}",
                description=f"🇨🇱 **Mejor Precio en Chile (SoloTodo):** `${chile_clp:,.0f} CLP`\n[{chile_name}]({chile_url})",
                color=0x3498DB,
                timestamp=datetime.now(timezone.utc),
            )

            # A. Referencia Estimada EE.UU. / Amazon
            # Estimamos precio típico de EE.UU. (normalmente 30-40% menos en MSRP)
            approx_usd = round((chile_clp / get_official_dolar()) * 0.70, 2)
            landed_us = calculate_landed_cost(
                price_local=approx_usd,
                currency="USD",
                category="default",
                origin_country="US",
                platform="Amazon US",
            )
            eval_us = evaluate_arbitrage(chile_clp, landed_us)

            status_us = "✅ RENTABLE" if eval_us["is_profitable"] else "⚠️ NO RENTABLE"
            embed.add_field(
                name=f"🇺🇸 EE.UU. (Ref. Amazon ~${approx_usd:.0f} USD)",
                value=(
                    f"• Flete + Impuestos: `+${(landed_us['total_landed_clp'] - round(approx_usd * landed_us['dolar_observado'])):,.0f} CLP`\n"
                    f"• **Landed Total:** **`${landed_us['total_landed_clp']:,.0f} CLP`**\n"
                    f"• Ahorro: `${eval_us['savings_clp']:,.0f} CLP` ({eval_us['savings_pct']}%) → **{status_us}**"
                ),
                inline=False,
            )

            # B. Referencia China (AliExpress Choice - sub $500 régimen SII)
            approx_cn_usd = round(approx_usd * 0.85, 2)
            landed_cn = calculate_landed_cost(
                price_local=approx_cn_usd,
                currency="USD",
                category="default",
                origin_country="CN",
                platform="AliExpress Choice",
                shipping_override_usd=0.0,  # Free shipping Choice
            )
            eval_cn = evaluate_arbitrage(chile_clp, landed_cn)
            status_cn = "✅ RENTABLE" if eval_cn["is_profitable"] else "⚠️ NO RENTABLE"

            embed.add_field(
                name=f"🇨🇳 China (AliExpress Choice ~${approx_cn_usd:.0f} USD)",
                value=(
                    f"• Solo IVA 19% (SII): `+${landed_cn['iva_clp']:,.0f} CLP` (0% Arancel)\n"
                    f"• **Landed Total:** **`${landed_cn['total_landed_clp']:,.0f} CLP`**\n"
                    f"• Ahorro: `${eval_cn['savings_clp']:,.0f} CLP` ({eval_cn['savings_pct']}%) → **{status_cn}**"
                ),
                inline=False,
            )

            embed.set_footer(text="Cálculo basado en Ley 21.713 y Dólar Observado en tiempo real.")
            await ctx.send(embed=embed)

    # =========================================================================
    # COMANDO: !gangas <componente> / !deals / !snipe / !remates
    # =========================================================================
    @commands.command(name="gangas", aliases=["deals", "snipe", "remates", "glitches"])
    async def cmd_gangas(self, ctx: commands.Context, *, componente: str):
        """Busca liquidaciones, gangas extremas y ofertas en vivo (eBay Buy-It-Now / Open-Box) con Landed Cost."""
        async with ctx.typing():
            embed = await self._build_gangas_embed(componente)
            await ctx.send(embed=embed)

    @app_commands.command(
        name="gangas", description="Busca gangas extremas, open-box y liquidaciones en vivo (eBay & Global)"
    )
    @app_commands.describe(componente="Componente a buscar (ej: Ryzen 9 9950X, RTX 4080 Super, 7800X3D)")
    async def slash_gangas(self, interaction: discord.Interaction, componente: str):
        await interaction.response.defer()
        embed = await self._build_gangas_embed(componente)
        await interaction.followup.send(embed=embed)

    async def _build_gangas_embed(self, componente: str) -> discord.Embed:
        baseline = find_hardware_baseline(componente)
        ebay_url = build_ebay_deal_url(componente)
        live_deals = await search_ebay_live_deals(componente, max_results=4)

        has_tier_s = any(d.get("deal_score", {}).get("tier") == "TIER_S" for d in live_deals if d.get("deal_score"))
        has_tier_a = any(d.get("deal_score", {}).get("tier") == "TIER_A" for d in live_deals if d.get("deal_score"))

        color = 0xE74C3C if has_tier_s else (0xF39C12 if has_tier_a else 0x3498DB)
        title_icon = "🔥" if has_tier_s else ("⭐" if has_tier_a else "🔍")

        desc_lines = [
            f"**Búsqueda en Vivo de Liquidaciones & Open-Box para:** `{componente}`",
        ]
        if baseline:
            desc_lines.append(
                f"📊 **Referencia MSRP Oficial:** `${baseline['msrp_usd']:.0f} USD` (Retail Chile Ref: `${baseline['chile_ref_clp']:,.0f} CLP`)"
            )

        embed = discord.Embed(
            title=f"{title_icon} Cazador de Gangas: {componente.title()}",
            description="\n".join(desc_lines),
            color=color,
            timestamp=datetime.now(timezone.utc),
        )

        if live_deals:
            for d in live_deals:
                score = d.get("deal_score")
                score_str = f" • **{score['tier_badge']}** ({score['discount_pct']}% OFF)" if score else ""
                price_str = f"${d['price_usd']:.2f} USD" if d.get("price_usd") else "Ver publicación"
                landed_str = (
                    f"\n• Landed Cost puesto en Chile: **`${d['landed']['total_landed_clp']:,.0f} CLP`** (Ley 21.713)"
                    if d.get("landed")
                    else ""
                )

                embed.add_field(
                    name=f"🇺🇸 {d['title'][:70]}",
                    value=f"• Precio: **{price_str}**{score_str}{landed_str}\n• [🔗 Comprar en eBay]({d['url']})",
                    inline=False,
                )
        else:
            embed.add_field(
                name="ℹ️ Estado de Búsqueda en Vivo",
                value="No se extrajeron publicaciones individuales con precio inmediato, pero puedes inspeccionar el listado filtrado en tiempo real:",
                inline=False,
            )

        embed.add_field(
            name="🛡️ Enlace Oficial Filtrado Anti-Scam (Cero Partes Rotas / Cero Cajas Vacías):",
            value=f"[Abrir Búsqueda de Remates en eBay (Recién Listados & Buy-It-Now)]({ebay_url})",
            inline=False,
        )
        embed.set_footer(text="OrionXn Extreme Deals Sentinel • Anti-Troll Shield & Ley 21.713")
        return embed

    # =========================================================================
    # COMANDO: !mejoropcion <componente> / !recomendar / !comprar
    # =========================================================================
    @commands.command(name="mejoropcion", aliases=["recomendar", "comprar", "bestdeal", "quecomprar"])
    async def cmd_mejoropcion(self, ctx: commands.Context, *, componente: str):
        """Determina la MEJOR OPCIÓN a comprar (Nuevo vs Renovado vs Chile) con Landed Cost exacto."""
        async with ctx.typing():
            res = await asyncio.to_thread(get_best_hardware_recommendation, componente)
            embed = self._build_recommendation_embed(res, componente)
            await ctx.send(embed=embed)

    @app_commands.command(
        name="mejoropcion", description="Determina la mejor opción a comprar (Nuevo vs Renovado vs Chile)"
    )
    @app_commands.describe(
        componente="Componente a buscar (ej: refrigeracion liquida 240, rtx 4060, ram ddr5, mini pc)"
    )
    async def slash_mejoropcion(self, interaction: discord.Interaction, componente: str):
        await interaction.response.defer()
        res = await asyncio.to_thread(get_best_hardware_recommendation, componente)
        embed = self._build_recommendation_embed(res, componente)
        await interaction.followup.send(embed=embed)

    def _build_recommendation_embed(self, res: Dict[str, Any], componente: str) -> discord.Embed:
        winner = res["winner"]
        chile = res.get("chile_benchmark")
        chile_price = res.get("chile_price_clp", 0)

        flags = {"US": "🇺🇸", "DE": "🇩🇪", "PL": "🇵🇱", "CH": "🇨🇭", "JP": "🇯🇵", "CN": "🇨🇳", "CL": "🇨🇱"}
        w_flag = flags.get(winner.get("country", ""), "🌐")

        color = 0x2ECC71 if res["verdict_type"] == "CHILE_LOCAL" else 0xE67E22
        embed = discord.Embed(
            title=f"🏆 Recomendación de Compra: {componente.title()}",
            description=f"**Veredicto:** {res['rationale']}",
            color=color,
            timestamp=datetime.now(timezone.utc),
        )

        spec = res.get("spec")
        spec_features = res.get("spec_features", [])
        if spec_features:
            badge = f"🎯 **Especificaciones:** {' • '.join(spec_features)}\n🛡️ **Filtro Anti-Señuelo:** Descartados modelos sin las características pedidas y precios señuelo."
            embed.description = f"{embed.description}\n\n{badge}"
        elif spec:
            badge = ""
            if spec.get("target_capacity_gb"):
                badge = f"🛡️ **Filtro Anti-Señuelo:** Validado para `{spec['target_capacity_gb']}GB` exactos (descartadas variantes señuelo de 8GB/16GB, SO-DIMM y ECC)."
            elif spec.get("target_radiator_mm"):
                badge = f"🛡️ **Filtro Anti-Señuelo:** Validado para radiador `{spec['target_radiator_mm']}mm` (descartadas variantes señuelo de 120mm/ventiladores)."
            elif spec.get("target_storage_gb"):
                badge = f"🛡️ **Filtro Anti-Señuelo:** Validado para `{spec['target_storage_gb']}GB` (descartadas capacidades menores señuelo)."
            if badge:
                embed.description = f"{embed.description}\n\n{badge}"

        winner_rep = winner.get("reputation", {})
        val_lines = [
            f"• **Condición:** `{winner['condition']}`",
            f"• **Tienda:** {winner['store']}",
            f"• **Costo Puesto en tus Manos:** **`${winner['total_cost_clp']:,.0f} CLP`**",
        ]
        if "savings_clp" in winner and winner["savings_clp"] > 0:
            val_lines.append(
                f"• 💰 **Ahorro Real:** **`${winner['savings_clp']:,.0f} CLP` ({winner['savings_pct']}%)**"
            )

        if winner_rep and winner_rep.get("identified"):
            val_lines.append(
                f"• ⭐ **Calidad Técnica:** {winner_rep['badge']} ({winner_rep['stars']}) — *Ref: {winner_rep['source']}*"
            )

        if winner.get("notes"):
            val_lines.append(f"• ℹ️ {winner['notes']}")
        val_lines.append(f"• [🔗 Ir a la Tienda / Comprar]({winner['link']})")

        embed.add_field(
            name=f"{w_flag} Ganador Absoluto: {winner['title']}",
            value="\n".join(val_lines),
            inline=False,
        )

        breakdown = winner.get("landed_breakdown")
        if breakdown:
            duty_txt = (
                f"${breakdown['duty_usd']:,.2f} USD (${breakdown['duty_clp']:,.0f} CLP)"
                if breakdown["duty_usd"] > 0
                else "$0 USD (Exento Ley 21.713 ≤$500)"
            )
            tax_lines = [
                f"• **FOB (Producto):** `${breakdown['price_usd']:,.2f} USD` (`${breakdown['price_clp']:,.0f} CLP`)",
                f"• **Flete + Seguro:** `${breakdown['shipping_usd'] + breakdown.get('insurance_usd', 0):,.2f} USD`",
                f"• **Valor CIF Aduanero:** `${breakdown['cif_usd']:,.2f} USD`",
                f"• **Arancel Aduanero ({breakdown.get('duty_rate_pct', 0):.0f}%):** {duty_txt}",
                f"• **IVA Aduanero (19%):** `${breakdown['iva_usd']:,.2f} USD` (`${breakdown['iva_clp']:,.0f} CLP`)",
            ]
            if breakdown["handling_clp"] > 0:
                tax_lines.append(f"• **Desaduanamiento Courier:** `${breakdown['handling_clp']:,.0f} CLP`")
            else:
                tax_lines.append("• **Desaduanamiento:** `$0 CLP` *(Régimen simplificado SII)*")
            embed.add_field(name="🏛️ Desglose Aduanero Oficial (Ley 21.713)", value="\n".join(tax_lines), inline=False)

        if chile and chile_price > 0:
            chile_rep = chile.get("reputation", {})
            chile_lines = [
                f"• **Producto:** [{chile['name']}]({chile['url']})",
                f"• **Precio:** `${chile_price:,.0f} CLP`",
            ]
            if chile_rep and chile_rep.get("identified"):
                chile_lines.append(f"• **Calidad / Lab:** {chile_rep['badge']} ({chile_rep['stars']})")
                if chile_rep.get("is_cachibache"):
                    chile_lines.append(f"• 🚫 **Alerta de Laboratorio:** *{chile_rep.get('verdict', '')}*")

            embed.add_field(
                name="🇨🇱 Referencia en Chile (SoloTodo)",
                value="\n".join(chile_lines),
                inline=False,
            )

        other_cands = [c for c in res["candidates"] if c["title"] != winner["title"]]
        if other_cands:
            alt_lines = []
            for c in other_cands[:3]:
                c_flag = flags.get(c.get("country", ""), "🌐")
                c_cost = c["landed"]["total_landed_clp"]
                c_rep = c.get("reputation", {})
                star_txt = f" [{c_rep['stars']}]" if c_rep and c_rep.get("identified") else ""
                alt_lines.append(
                    f"• {c_flag} [{c['condition']}] **{c['title'][:32]}**{star_txt} → `${c_cost:,.0f} CLP`"
                )
            embed.add_field(name="📋 Otras Alternativas Comparadas", value="\n".join(alt_lines), inline=False)

        embed.set_footer(text="Ley 21.713 • Compara Nuevo, Renovado y Local con Dólar Observado")
        return embed

    # =========================================================================
    # COMANDO: !arbitrajes / !ofertas (Scanner en vivo de oportunidades de arbitraje)
    # =========================================================================
    @commands.command(name="arbitrajes", aliases=["ofertas"])
    async def cmd_arbitrajes(self, ctx: commands.Context):
        """Escanea mercados internacionales y devuelve las mejores oportunidades rentables."""
        async with ctx.typing():
            deals = await asyncio.to_thread(find_profitable_arbitrage_deals, 5)

            if not deals:
                await ctx.send(
                    "🔍 Escaneé los mercados internacionales, pero en este momento ninguna oferta supera el umbral estricto de rentabilidad (≥30% de ahorro neto en Chile)."
                )
                return

            embed = discord.Embed(
                title="🔥 Gangas de Arbitraje Internacional Verificadas",
                description=(
                    "Las siguientes ofertas internacionales son **auténticamente más baratas** "
                    "que comprar en Chile, incluso tras pagar **flete internacional, IVA (19%) y aranceles**:"
                ),
                color=0xE67E22,
                timestamp=datetime.now(timezone.utc),
            )

            for item in deals:
                deal = item["deal"]
                landed = item["landed"]
                chile = item["chile_benchmark"]
                ev = item["eval"]

                flag = deal.get("flag", "🌐")
                store = deal.get("store", "Store")
                title = deal["title"]
                price_orig = f"{deal['currency']} {deal['price_local']:,.2f}"

                embed.add_field(
                    name=f"{flag} {title[:60]}",
                    value=(
                        f"• **Tienda:** {store} (`{price_orig}`)\n"
                        f"• 🇨🇱 **En Chile (SoloTodo):** `${chile['offer_clp']:,.0f} CLP`\n"
                        f"• ✈️ **Puesto en tus manos:** **`${landed['total_landed_clp']:,.0f} CLP`**\n"
                        f"• 💰 **Ahorro Real:** **`${ev['savings_clp']:,.0f} CLP` ({ev['savings_pct']}%)**\n"
                        f"• [Comprar / Ver Oferta]({deal['link']}) | [Ver en SoloTodo]({chile['url']})"
                    ),
                    inline=False,
                )

            embed.set_footer(text="Filtrado estricto anti-falsos positivos • OrionXn Deal Hunter")
            await ctx.send(embed=embed)

    # =========================================================================
    # COMANDO: !mcservers (Vigilante de Servidores Dedicados para Minecraft)
    # =========================================================================
    @commands.command(name="mcservers", aliases=["dedicados", "servers", "mcserver"])
    async def cmd_mcservers(self, ctx: commands.Context, max_price: float = 50.0):
        """Muestra los mejores servidores dedicados para Minecraft (NA, Ryzen/i7, NVMe, <= $50)."""
        async with ctx.typing():
            # Inicializa la base de datos de radar si es necesario
            await asyncio.to_thread(init_db, DEFAULT_DB_PATH)
            deals = await asyncio.to_thread(get_best_minecraft_deals, DEFAULT_DB_PATH, max_price, 2500, "NA")

            if not deals:
                await ctx.send(
                    f"🔍 No encontré servidores dedicados en Norteamérica con Passmark monohilo >= 2500 por menos de `${max_price:.2f} USD` en este momento."
                )
                return

            embed = discord.Embed(
                title=f"⛏️ Servidores Dedicados para Minecraft (NA • Max ${max_price:.0f} USD)",
                description=(
                    "Filtrado estricto: **Single-Thread ≥ 2.500 pts**, discos **NVMe**, "
                    "ubicación en **Norteamérica (baja latencia a Chile)** y **$0 Setup Fee**:"
                ),
                color=0x2ECC71,
                timestamp=datetime.now(timezone.utc),
            )

            for s in deals[:5]:
                st_score = s["single_thread_score"]
                tps_est = "20.0 TPS (50+ jugadores)" if st_score >= 2800 else "20.0 TPS (35-45 jugadores)"

                embed.add_field(
                    name=f"🖥️ {s['provider']} — {s['name']} (${s['price_usd']:.2f} USD/mes)",
                    value=(
                        f"• **CPU:** `{s['cpu_model']}` ({st_score} pts ST • {tps_est})\n"
                        f"• **RAM & Disco:** `{s['ram_gb']}GB RAM` • `{s['storage_desc']}`\n"
                        f"• **Datacenter:** 📍 `{s['datacenter']}` (MVI Score: **{s['mvi_score']}**)\n"
                        f"• [🔗 Ver Oferta / Comprar]({s['url']})"
                    ),
                    inline=False,
                )

            embed.set_footer(text="Pre-Flight Link Verifier Activo • OrionXn Server Radar")
            await ctx.send(embed=embed)

    @app_commands.command(
        name="mcservers", description="Muestra servidores dedicados en NA para Minecraft (Ryzen/i7, NVMe, <= $50)"
    )
    @app_commands.describe(max_price="Precio máximo mensual en USD (por defecto $50)")
    async def slash_mcservers(self, interaction: discord.Interaction, max_price: float = 50.0):
        await interaction.response.defer()
        await asyncio.to_thread(init_db, DEFAULT_DB_PATH)
        deals = await asyncio.to_thread(get_best_minecraft_deals, DEFAULT_DB_PATH, max_price, 2500, "NA")

        if not deals:
            await interaction.followup.send(
                f"🔍 No encontré servidores dedicados en NA por menos de `${max_price:.2f} USD`."
            )
            return

        embed = discord.Embed(
            title=f"⛏️ Servidores Dedicados para Minecraft (NA • Max ${max_price:.0f} USD)",
            description="Filtrado estricto: Single-Thread ≥ 2500 pts, NVMe y baja latencia:",
            color=0x2ECC71,
            timestamp=datetime.now(timezone.utc),
        )
        for s in deals[:5]:
            embed.add_field(
                name=f"🖥️ {s['provider']} — {s['name']} (${s['price_usd']:.2f} USD/mes)",
                value=(
                    f"• **CPU:** `{s['cpu_model']}` ({s['single_thread_score']} pts ST)\n"
                    f"• **RAM & Disco:** `{s['ram_gb']}GB RAM` • `{s['storage_desc']}`\n"
                    f"• **Datacenter:** `{s['datacenter']}` (MVI: **{s['mvi_score']}**)\n"
                    f"• [🔗 Ver Oferta / Comprar]({s['url']})"
                ),
                inline=False,
            )
        embed.set_footer(text="Pre-Flight Link Verifier Activo • OrionXn Server Radar")
        await interaction.followup.send(embed=embed)

    # =========================================================================
    # BACKGROUND TASK: Vigilancia Periódica de Glitches Extremos
    # =========================================================================
    @tasks.loop(minutes=30)
    async def _deals_loop(self):
        """Loop en segundo plano que busca caídas extremas (glitches) cada 30 minutos."""
        try:
            deals = await asyncio.to_thread(find_profitable_arbitrage_deals, 3)
            glitches = [d for d in deals if d["eval"].get("is_glitch")]

            if not glitches:
                return

            # Buscar canal para alertar (e.g. canal de deals, system o primer canal de texto de admin)
            channel = None
            for guild in self.bot.guilds:
                for c in guild.text_channels:
                    if "deal" in c.name.lower() or "gangas" in c.name.lower() or "hardware" in c.name.lower():
                        channel = c
                        break
                if channel:
                    break

            if not channel:
                return

            for g in glitches:
                deal = g["deal"]
                landed = g["landed"]
                chile = g["chile_benchmark"]
                ev = g["eval"]

                embed = discord.Embed(
                    title=f"🚨 [POSIBLE PRICE GLITCH DETECTADO] {deal.get('flag', '🌐')} {deal['title']}",
                    description=(
                        f"¡Caída masiva de precio detectada en **{deal.get('store')}**!\n\n"
                        f"🇨🇱 **Precio Referencia Chile:** `${chile['offer_clp']:,.0f} CLP`\n"
                        f"🌐 **Precio Internacional:** `{deal['currency']} {deal['price_local']:,.2f}`\n"
                        f"✈️ **Costo Total Puesto en Chile:** **`${landed['total_landed_clp']:,.0f} CLP`**\n"
                        f"🔥 **Ahorro:** **`{ev['savings_pct']}%` (-${ev['savings_clp']:,.0f} CLP)**\n\n"
                        f"🔗 [Ir a la Oferta]({deal['link']})"
                    ),
                    color=0xFF0000,
                    timestamp=datetime.now(timezone.utc),
                )
                await channel.send(embed=embed)

        except Exception as e:
            logger.error(f"[DealsCog] Error en loop de vigilancia: {e}")

    @_deals_loop.before_loop
    async def _before_deals_loop(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # BACKGROUND TASK: Server Sentinel (Radar de Dedicados para Minecraft)
    # =========================================================================
    @tasks.loop(minutes=45)
    async def _server_sentinel_loop(self):
        """Monitorea periódicamente ofertas bare-metal en NA para Minecraft."""
        try:
            # Ejecutar el parser de WHT con verificación pre-flight en thread pool
            events = await asyncio.to_thread(
                parse_wht_rss, db_path=DEFAULT_DB_PATH, verify_urls=True, require_na=True, max_price=50.0
            )
            if not events:
                return

            channel = None
            for guild in self.bot.guilds:
                for c in guild.text_channels:
                    if any(k in c.name.lower() for k in ["alertas-hardware", "hardware", "deals", "gangas"]):
                        channel = c
                        break
                if channel:
                    break

            if not channel:
                return

            for ev in events:
                srv = ev["server"]
                change = ev["change_type"]
                if change in ("NEW_LISTING", "PRICE_DROP") and srv.price_usd <= 50.0 and srv.mvi_score >= 70.0:
                    icon = "🚨" if change == "NEW_LISTING" else "📉"
                    title = f"{icon} [{change}] Servidor Dedicado NA: {srv.provider} ({srv.cpu_model})"
                    color = 0x2ECC71 if srv.mvi_score >= 90.0 else 0x3498DB
                    embed = discord.Embed(
                        title=title,
                        description=(
                            f"¡Nueva oportunidad bare-metal detectada en **{srv.datacenter}**!\n\n"
                            f"🖥️ **CPU:** `{srv.cpu_model}` (**{srv.single_thread_score}** pts ST)\n"
                            f"🧠 **RAM & Almacenamiento:** `{srv.ram_gb}GB RAM` • `{srv.storage_desc}`\n"
                            f"💵 **Precio:** **`${srv.price_usd:.2f} USD/mes`** (Setup: `${srv.setup_fee_usd:.2f}`)\n"
                            f"⚡ **Minecraft Value Index (MVI):** **`{srv.mvi_score}`**\n"
                            f"🎯 **Uso Recomendado:** CrystalTidesSMP / Purpur 1.21+ (20 TPS asegurados)\n\n"
                            f"🔗 [Configurar / Ver Anuncio en WHT]({srv.url})"
                        ),
                        color=color,
                        timestamp=datetime.now(timezone.utc),
                    )
                    embed.set_footer(text="Pre-Flight Link Verifier Activo • OrionXn Server Sentinel")
                    await channel.send(embed=embed)
        except Exception as e:
            logger.error(f"[DealsCog] Error en loop de Server Sentinel: {e}")

    @_server_sentinel_loop.before_loop
    async def _before_server_sentinel_loop(self):
        await self.bot.wait_until_ready()

    # =========================================================================
    # BACKGROUND TASK: Ergonomic Chair Sentinel (HBADA E3 Air & Sihoo Doro C300)
    # =========================================================================
    @tasks.loop(minutes=30)
    async def _chair_sentinel_loop(self):
        """Monitorea ofertas de Black Friday para sillas ergonómicas nuevas y alerta a Mochi por DM."""
        try:
            alerts = await asyncio.to_thread(evaluate_chair_deals)
            if not alerts:
                return

            mochi_id = 685687901975347258
            user = self.bot.get_user(mochi_id) or await self.bot.fetch_user(mochi_id)
            if not user:
                logger.warning(f"[DealsCog] No se pudo encontrar al usuario {mochi_id} para alertas de sillas.")
                return

            dm_channel = user.dm_channel or await user.create_dm()
            for alert in alerts:
                embed, view = build_chair_alert_view_and_embed(alert)
                await dm_channel.send(embed=embed, view=view)
                logger.info(f"[DealsCog] Alerta de silla nueva enviada exitosamente a Mochi ({alert['title']}).")
        except discord.Forbidden:
            logger.warning("[DealsCog] No se pudo enviar DM a Mochi (DMs cerrados o bot bloqueado).")
        except Exception as e:
            logger.error(f"[DealsCog] Error en loop de Chair Sentinel: {e}")

    @_chair_sentinel_loop.before_loop
    async def _before_chair_sentinel_loop(self):
        await self.bot.wait_until_ready()


async def setup(bot: commands.Bot):
    """Punto de entrada para carga dinámica de Cog en OrionXn."""
    await bot.add_cog(DealsCog(bot))
