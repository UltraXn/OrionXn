import asyncio
import logging

import discord
from discord.ext import commands

import config
from memory_engine import memory_engine

logger = logging.getLogger("orionXn.cogs.memory")


class MemoryCog(commands.Cog, name="Segundo Cerebro & Memoria"):
    """Gestión de memoria semántica, indexación del Vault de Obsidian y grafo de conocimiento."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(
        name="sync_vault", description="Re-indexa las notas del Vault de Obsidian en la memoria semántica y grafo."
    )
    async def sync_vault(self, ctx: commands.Context):
        """Re-indexa todas las notas del Vault de Obsidian en la memoria semántica."""
        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        if int(user_id) not in {int(x) for x in config.TRUSTED_USER_IDS} and int(user_id) != config.CREATOR_ID:
            msg = "❌ No tienes permisos para sincronizar el Vault de Obsidian."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        if ctx.interaction:
            await ctx.interaction.response.defer(ephemeral=False)
            try:
                res = await asyncio.to_thread(memory_engine.index_vault)
                await ctx.interaction.followup.send(
                    f"✅ **Sincronización completada:** {res} fragmentos y grafo actualizados."
                )
            except Exception as e:
                await ctx.interaction.followup.send(f"❌ Error durante la indexación: {e}")
        else:
            status_msg = await ctx.send("🧠 *Indexando notas del Vault de Obsidian en la memoria vectorial y grafo...*")
            try:
                res = await asyncio.to_thread(memory_engine.index_vault)
                await status_msg.edit(
                    content=f"✅ **Sincronización completada:** {res} fragmentos y grafo actualizados."
                )
            except Exception as e:
                await status_msg.edit(content=f"❌ Error durante la indexación del Vault: {e}")

    @commands.hybrid_command(
        name="search_vault", description="Realiza una búsqueda híbrida (semántica + grafo) en el Vault."
    )
    async def search_vault(self, ctx: commands.Context, query: str):
        """Realiza una búsqueda híbrida (semántica + keyword) en el Vault de Obsidian."""
        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        if int(user_id) not in {int(x) for x in config.TRUSTED_USER_IDS} and int(user_id) != config.CREATOR_ID:
            msg = "❌ No tienes permisos para buscar en el Vault privado."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        results = await asyncio.to_thread(memory_engine.search, query, top_k=3)
        if not results:
            msg = f"🔍 No se encontraron notas relevantes para: `{query}`."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        embed = discord.Embed(title=f"📚 Resultados de Búsqueda: '{query[:40]}'", color=0x9B59B6)
        for r in results:
            title = r.get("title", "Nota")
            content = r.get("content", "")[:250] + "..."
            score = r.get("score", 0.0)
            embed.add_field(name=f"📄 {title} (Relevancia: {score:.2f})", value=content, inline=False)

        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="query_episodes", description="Consulta la memoria episódica de tareas pasadas relevantes."
    )
    async def query_episodes(self, ctx: commands.Context, query: str):
        """Busca episodios y experiencias pasadas registradas en la memoria episódica."""
        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        if int(user_id) not in {int(x) for x in config.TRUSTED_USER_IDS} and int(user_id) != config.CREATOR_ID:
            msg = "❌ No tienes permisos para consultar la memoria episódica."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        episodes = await asyncio.to_thread(memory_engine.retrieve_similar_episodes, query, top_k=3)
        if not episodes:
            msg = f"🔍 No se encontraron episodios pasados para: `{query}`."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        embed = discord.Embed(
            title=f"🧠 Memoria Episódica: '{query[:40]}'",
            description="Experiencias y tareas previas recuperadas:",
            color=0x3498DB,
        )
        for ep in episodes:
            t_id = ep.get("task_id", "tarea")
            outcome = ep.get("outcome", "unknown")
            icon = "🟢" if outcome == "success" else "🔴"
            desc = ep.get("task_description", "")
            approach = ep.get("approach", "")
            res = ep.get("resolution", "")
            decisions = ep.get("key_decisions", [])

            val = f"**Descripción:** {desc}\n**Enfoque:** {approach}\n**Resolución:** {res}"
            if decisions:
                val += f"\n**Decisiones Clave:** {', '.join(decisions[:3])}"

            embed.add_field(name=f"{icon} `{t_id}` ({ep.get('task_type', 'general')})", value=val[:1024], inline=False)

        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @commands.hybrid_command(name="active_facts", description="Consulta los hechos semánticos activos de una entidad.")
    async def active_facts(self, ctx: commands.Context, entity: str):
        """Consulta los hechos y relaciones semánticas activas de una entidad."""
        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        if int(user_id) not in {int(x) for x in config.TRUSTED_USER_IDS} and int(user_id) != config.CREATOR_ID:
            msg = "❌ No tienes permisos para consultar la memoria semántica."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        facts = await asyncio.to_thread(memory_engine.get_active_facts_for_entity, entity)
        if not facts:
            msg = f"🔍 No se encontraron hechos activos para la entidad: `{entity}`."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        embed = discord.Embed(title=f"🏷️ Hechos Semánticos: `{entity}`", color=0x2ECC71)
        for f in facts:
            rel = f.get("relation", "")
            val = f.get("value", "")
            e_type = f.get("entity_type", "general")
            embed.add_field(name=f"• -[{rel}]->", value=f"`{val}` *(tipo: {e_type})*", inline=False)

        if ctx.interaction:
            await ctx.interaction.response.send_message(embed=embed)
        else:
            await ctx.send(embed=embed)

    @commands.hybrid_command(
        name="forgetting_cycle", description="Ejecuta manualmente el ciclo de poda del Forgetting Engine."
    )
    async def forgetting_cycle(self, ctx: commands.Context, ttl_days: int = 30):
        """Ejecuta el ciclo de olvido para podar episodios rutinarios expirados."""
        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        if int(user_id) not in {int(x) for x in config.TRUSTED_USER_IDS} and int(user_id) != config.CREATOR_ID:
            msg = "❌ No tienes permisos para ejecutar el Forgetting Engine."
            if ctx.interaction:
                await ctx.interaction.response.send_message(msg, ephemeral=True)
            else:
                await ctx.send(msg)
            return

        res = await asyncio.to_thread(memory_engine.run_forgetting_cycle, ttl_days)
        msg = (
            f"🧹 **Ciclo de Olvido Completado (TTL: {ttl_days} días):**\n"
            f"• Episodios rutinarios expirados: `{res.get('expired_episodes_count', 0)}`\n"
            f"• Hechos obsoletos podados: `{res.get('pruned_facts_count', 0)}`"
        )
        if ctx.interaction:
            await ctx.interaction.response.send_message(msg)
        else:
            await ctx.send(msg)


async def setup(bot: commands.Bot):
    await bot.add_cog(MemoryCog(bot))
