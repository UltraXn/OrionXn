import asyncio
import contextlib
import functools
import logging
import os
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import config
from scripts.clipper_pipeline import process_clip

logger = logging.getLogger("orionXn.cogs.clipper")


class ClipperCog(commands.Cog, name="Orion Clipper"):
    """
    Motor autónomo de post-producción y recorte vertical 9:16 (1080x1920)
    para monetización en campañas de Clipeamos, TikTok, YouTube Shorts y Reels.
    """

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        base_dir = Path(getattr(config, "BASE_DIR", Path.cwd()))
        self.output_dir = str(base_dir / "clips")
        os.makedirs(self.output_dir, exist_ok=True)

    @staticmethod
    def _build_clip_embed(result: dict, style: str) -> discord.Embed:
        duration = result.get("duration_sec", 0.0)
        size_mb = result.get("size_mb", 0.0)
        viral_meta = result.get("viral_meta", {})
        embed = discord.Embed(
            title="🎬 Orion Clipper • Clip Vertical 9:16 Listo",
            description=f"**Título:** {viral_meta.get('title', 'Clip Viral')}",
            color=0x00E5FF,
        )
        embed.add_field(name="⏱️ Duración", value=f"`{duration}s`", inline=True)
        embed.add_field(name="📦 Tamaño", value=f"`{size_mb} MB`", inline=True)
        embed.add_field(name="📐 Resolución", value="`1080x1920 (9:16)`", inline=True)
        embed.add_field(name="🎨 Encuadre", value=f"`{style}`", inline=True)
        embed.add_field(name="🔊 Audio", value="`EBU R128 (-14 LUFS)`", inline=True)
        embed.add_field(name="🛡️ Armadura", value="`Sony FX3 + Anti-C2PA`", inline=True)

        if viral_meta.get("suggested_hooks"):
            embed.add_field(name="💡 Hook Sugerido para Redes", value=viral_meta["suggested_hooks"][0], inline=False)
        if viral_meta.get("hashtags"):
            embed.add_field(name="🏷️ Hashtags (Clipeamos / TikTok / Shorts)", value=viral_meta["hashtags"], inline=False)

        embed.set_footer(text="OrionXn Creative Production Engine • Renderizado en OCI")
        return embed

    @staticmethod
    async def _send_reply(
        ctx: commands.Context,
        status_msg: Optional[discord.Message],
        content: Optional[str] = None,
        embed: Optional[discord.Embed] = None,
        file: Optional[discord.File] = None,
    ):
        if ctx.interaction:
            kwargs = {}
            if content:
                kwargs["content"] = content
            if embed:
                kwargs["embed"] = embed
            if file:
                kwargs["file"] = file
            await ctx.interaction.followup.send(**kwargs)
            return

        if file:
            if status_msg:
                with contextlib.suppress(Exception):
                    await status_msg.delete()
            await ctx.send(content=content, embed=embed, file=file)
        elif status_msg:
            await status_msg.edit(content=content, embed=embed)
        else:
            await ctx.send(content=content, embed=embed)

    @commands.hybrid_command(
        name="clip",
        description="Transforma cualquier podcast o stream a un clip viral 9:16 (1080x1920) con armadura anti-shadowban.",
    )
    @app_commands.describe(
        url="Enlace del video (YouTube, Twitch, directo)",
        start="Tiempo de inicio (ej. '00:15:30', '1:30' o '90')",
        end="Tiempo de fin (ej. '00:16:15', '2:15' o '135')",
        titulo="Título de gancho para el zócalo superior (opcional)",
        subtitulo="Subtítulo inferior o llamada a la acción (opcional)",
        estilo="Estilo de encuadre vertical ('blur_fit' con fondo desenfocado o 'crop' centrado)",
        silencios="Poda automática de silencios muertos (dead air)",
    )
    @app_commands.choices(
        estilo=[
            app_commands.Choice(name="Fondo Desenfocado Cinematográfico (blur_fit)", value="blur_fit"),
            app_commands.Choice(name="Recorte Centrado Directo (crop)", value="crop"),
        ]
    )
    async def clip(
        self,
        ctx: commands.Context,
        url: str,
        start: str,
        end: str,
        titulo: Optional[str] = None,
        subtitulo: Optional[str] = None,
        estilo: str = "blur_fit",
        silencios: bool = False,
    ):
        """Genera un clip vertical 9:16 con masterización de audio y metadatos reales Sony FX3."""
        if ctx.interaction:
            await ctx.interaction.response.defer(thinking=True)
            status_msg = None
        else:
            status_msg = await ctx.send("⏳ **[Orion Clipper]** Iniciando extracción y renderizado vertical en OCI...")

        user_id = ctx.author.id if ctx.author else ctx.interaction.user.id
        logger.info(f"🎬 Usuario {user_id} solicitó clip de {url} [{start} -> {end}] (estilo: {estilo})")

        loop = asyncio.get_running_loop()
        fn = functools.partial(
            process_clip,
            url=url.strip(),
            start=start.strip(),
            end=end.strip(),
            output_dir=self.output_dir,
            title=titulo.strip() if titulo else None,
            subtitle=subtitulo.strip() if subtitulo else None,
            style=estilo,
            remove_silence=silencios,
            cleanup_temp=True,
        )

        try:
            result = await loop.run_in_executor(None, fn)
        except Exception as e:
            logger.exception(f"Error crítico en el pipeline de Clipper: {e}")
            await self._send_reply(
                ctx, status_msg, content=f"❌ Ocurrió un error inesperado al procesar el clip: `{str(e)[:200]}`"
            )
            return

        if result.get("status") != "success":
            err_text = (
                f"❌ **Fallo en la producción del clip**\n"
                f"• **Fase:** `{result.get('step', 'unknown')}`\n"
                f"• **Detalle:** ```\n{result.get('message', 'Error no especificado')[:1000]}\n```"
            )
            await self._send_reply(ctx, status_msg, content=err_text)
            return

        video_path = result.get("video_path")
        size_mb = result.get("size_mb", 0.0)
        embed = self._build_clip_embed(result, estilo)

        if not video_path or not os.path.isfile(video_path):
            await self._send_reply(ctx, status_msg, content="❌ El archivo renderizado no fue localizado en disco.")
            return

        if size_mb > 24.5:
            notice = f"\n⚠️ *El video pesa {size_mb} MB (excede el límite directo de subida de Discord de 25MB). Disponible en servidor en:* `{video_path}`"
            await self._send_reply(ctx, status_msg, content=notice, embed=embed)
            return

        clip_filename = f"orion_clip_{result.get('clip_id')}.mp4"
        d_file = discord.File(video_path, filename=clip_filename)
        await self._send_reply(ctx, status_msg, embed=embed, file=d_file)


async def setup(bot: commands.Bot):
    await bot.add_cog(ClipperCog(bot))
    logger.info("🧩 [Cog Cargado] cogs.clipper (Orion Clipper Engine)")
