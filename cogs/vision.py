import base64
import contextlib
import logging
import re
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger("orionXn.cogs.vision")


class VisionCog(commands.Cog, name="Visión Multimodal"):
    """Comandos y herramientas de Visión Multimodal con Gemini y Playwright."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Registrar Context Menu para analizar imágenes con click derecho en mensajes
        self.context_menu = app_commands.ContextMenu(name="👁️ Analizar con Orion", callback=self.context_analyze_image)
        self.bot.tree.add_command(self.context_menu)

    async def cog_unload(self):
        self.bot.tree.remove_command(self.context_menu.name, type=self.context_menu.type)

    async def _process_image_bytes(
        self,
        img_bytes: bytes,
        content_type: str,
        prompt: str,
        user_name: str,
        user_id: int,
        channel: discord.abc.Messageable,
    ) -> str:
        """Convierte los bytes a data URL y ejecuta el loop del agente con Gemini Vision."""
        from orion_bot import run_agent_loop

        b64 = base64.b64encode(img_bytes).decode("utf-8")
        data_url = f"data:{content_type};base64,{b64}"

        response = await run_agent_loop(
            channel=channel,
            user_message=prompt,
            user_name=user_name,
            user_id=user_id,
            status_msg=None,
            is_creator_private_dm=False,
            image_urls=[data_url],
            forced_provider="omniroute",
        )
        return response

    @app_commands.command(
        name="vision", description="Analiza visualmente una imagen o captura de pantalla con Gemini Multimodal."
    )
    @app_commands.describe(
        imagen="Imagen o captura a analizar (PNG, JPG, WEBP, GIF)",
        pregunta="Pregunta específica sobre la imagen (opcional)",
        modo="Enfoque de análisis (General, Extraer Código/OCR, Explicar Meme, Auditoría UI)",
    )
    @app_commands.choices(
        modo=[
            app_commands.Choice(name="🔍 Análisis General", value="general"),
            app_commands.Choice(name="💻 Extraer Código / OCR de Texto", value="ocr"),
            app_commands.Choice(name="🎭 Explicar Meme o Humor", value="meme"),
            app_commands.Choice(name="🎨 Auditoría de Diseño / UI / UX", value="ui_audit"),
            app_commands.Choice(name="🏗️ Arquitectura de Software / Diagrama", value="diagram"),
        ]
    )
    async def vision(
        self,
        interaction: discord.Interaction,
        imagen: discord.Attachment,
        pregunta: Optional[str] = None,
        modo: Optional[str] = "general",
    ):
        """Comando slash para analizar imágenes."""
        if not imagen.content_type or not imagen.content_type.startswith("image/"):
            await interaction.response.send_message(
                "❌ El archivo adjunto debe ser una imagen válida (PNG, JPG, WEBP, etc.).", ephemeral=True
            )
            return

        if imagen.size > 15 * 1024 * 1024:
            await interaction.response.send_message("❌ La imagen es demasiado pesada (máximo 15MB).", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)

        # Construir prompt según el modo
        mode_prompts = {
            "general": pregunta
            or "Describe y analiza detalladamente lo que ves en esta imagen, resaltando elementos clave.",
            "ocr": f"{pregunta or 'Extrae todo el texto o código visible en esta imagen con formato Markdown exacto.'}\nSi es código, especifica el lenguaje y destaca si hay errores visibles.",
            "meme": f"{pregunta or 'Explica el chiste o contexto de este meme, identificando personajes y remate cómico.'}",
            "ui_audit": f"{pregunta or 'Realiza una auditoría visual de UI/UX de esta captura: jerarquía visual, espaciado, contraste, tipografía y mejoras recomendadas.'}",
            "diagram": f"{pregunta or 'Analiza este diagrama de arquitectura o flujo de datos: componentes, conexiones, protocolos y lógica de diseño.'}",
        }
        target_prompt = mode_prompts.get(modo, mode_prompts["general"])

        try:
            img_bytes = await imagen.read()
            analysis = await self._process_image_bytes(
                img_bytes=img_bytes,
                content_type=imagen.content_type,
                prompt=target_prompt,
                user_name=interaction.user.display_name,
                user_id=interaction.user.id,
                channel=interaction.channel,
            )

            # Formatear respuesta con embed estético
            embed = discord.Embed(
                title=f"👁️ Análisis Visual ({modo.upper()})",
                description=analysis[:3900] + ("..." if len(analysis) > 3900 else ""),
                color=0x2ECC71 if modo == "ocr" else (0x9B59B6 if modo == "meme" else 0x3498DB),
            )
            embed.set_thumbnail(url=imagen.url)
            embed.set_footer(text=f"Solicitado por {interaction.user.display_name} • Motor: Gemini Multimodal")

            await interaction.followup.send(embed=embed)
        except Exception as e:
            logger.error(f"Error en /vision: {e}", exc_info=True)
            await interaction.followup.send(f"❌ Error al procesar la imagen: {e}")

    @app_commands.command(name="ocr", description="Extrae el texto o bloque de código de una captura de pantalla.")
    @app_commands.describe(imagen="Captura de pantalla o documento con texto")
    async def ocr(self, interaction: discord.Interaction, imagen: discord.Attachment):
        """Comando slash rápido para OCR / extracción de texto."""
        if not imagen.content_type or not imagen.content_type.startswith("image/"):
            await interaction.response.send_message("❌ Debes adjuntar una imagen.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        try:
            img_bytes = await imagen.read()
            prompt = "Extrae el texto y/o bloques de código de esta imagen de forma fiel y exacta en formato Markdown. No agregues saludos ni comentarios innecesarios, solo el contenido transcrito."
            extracted = await self._process_image_bytes(
                img_bytes=img_bytes,
                content_type=imagen.content_type,
                prompt=prompt,
                user_name=interaction.user.display_name,
                user_id=interaction.user.id,
                channel=interaction.channel,
            )

            embed = discord.Embed(
                title="📄 Texto / Código Extraído (OCR)",
                description=extracted[:3900] + ("..." if len(extracted) > 3900 else ""),
                color=0x1ABC9C,
            )
            embed.set_thumbnail(url=imagen.url)
            await interaction.followup.send(embed=embed)
        except Exception as e:
            await interaction.followup.send(f"❌ Error en OCR: {e}")

    @app_commands.command(
        name="web_view", description="Navega a un sitio web en vivo con Playwright, captura la pantalla y la analiza."
    )
    @app_commands.describe(
        url="URL del sitio web a inspeccionar", pregunta="Pregunta sobre lo que hay en la página (opcional)"
    )
    async def web_view(self, interaction: discord.Interaction, url: str, pregunta: Optional[str] = None):
        """Navega a una web con Playwright y analiza visualmente el resultado."""
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"

        await interaction.response.defer(thinking=True)

        import json
        import os

        from tools import tool_take_web_screenshot

        try:
            raw_res = await tool_take_web_screenshot(url=url, full_page=False)
            res = json.loads(raw_res)

            if not res.get("success"):
                await interaction.followup.send(f"❌ No se pudo capturar la web: {res.get('error')}")
                return

            img_path = res.get("image_path")
            if not img_path or not os.path.exists(img_path):
                await interaction.followup.send("❌ Captura no encontrada en el servidor.")
                return

            with open(img_path, "rb") as f:
                img_bytes = f.read()

            prompt = (
                pregunta
                or f"Analiza esta captura de pantalla de la página web {url} ({res.get('title', '')}). Resume qué muestra la página, su estado visual y sus secciones principales."
            )
            analysis = await self._process_image_bytes(
                img_bytes=img_bytes,
                content_type="image/png",
                prompt=prompt,
                user_name=interaction.user.display_name,
                user_id=interaction.user.id,
                channel=interaction.channel,
            )

            discord_file = discord.File(img_path, filename="screenshot.png")
            embed = discord.Embed(
                title=f"🌐 Navegador Visual: {res.get('title', url)[:100]}",
                url=url,
                description=analysis[:3900] + ("..." if len(analysis) > 3900 else ""),
                color=0x3498DB,
            )
            embed.set_image(url="attachment://screenshot.png")
            embed.set_footer(text="Renderizado con Playwright • Analizado con Gemini Vision")

            await interaction.followup.send(file=discord_file, embed=embed)
        except Exception as e:
            logger.error(f"Error en /web_view: {e}", exc_info=True)
            await interaction.followup.send(f"❌ Error al inspeccionar la web: {e}")

    async def context_analyze_image(self, interaction: discord.Interaction, message: discord.Message):
        """Context menu: Click derecho en un mensaje -> Apps -> Analizar con Orion."""
        img_bytes = None
        c_type = "image/png"
        img_url = None

        # 1. Buscar en adjuntos del mensaje
        for att in message.attachments:
            if att.content_type and att.content_type.startswith("image/"):
                img_bytes = await att.read()
                c_type = att.content_type
                img_url = att.url
                break

        # 2. Buscar enlaces directos a imágenes en el texto del mensaje
        if not img_bytes:
            url_match = re.search(r"https?://\S+?\.(?:png|jpe?g|webp|gif)(?:\?\S*)?", message.content, re.IGNORECASE)
            if url_match:
                u = url_match.group(0)
                with contextlib.suppress(Exception):
                    async with aiohttp.ClientSession() as s, s.get(u, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                        if resp.status == 200:
                            img_bytes = await resp.read()
                            c_type = resp.headers.get("Content-Type", "image/png").split(";")[0]
                            img_url = u

        if not img_bytes:
            await interaction.response.send_message("❌ No se encontró ninguna imagen en este mensaje.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        try:
            prompt = f"Analiza esta imagen compartida por {message.author.display_name}. Si el mensaje tenía texto ('{message.clean_content}'), toma ese contexto en cuenta para tu análisis."
            analysis = await self._process_image_bytes(
                img_bytes=img_bytes,
                content_type=c_type,
                prompt=prompt,
                user_name=interaction.user.display_name,
                user_id=interaction.user.id,
                channel=interaction.channel,
            )

            embed = discord.Embed(
                title=f"👁️ Análisis de Imagen de {message.author.display_name}",
                description=analysis[:3900] + ("..." if len(analysis) > 3900 else ""),
                color=0x3498DB,
            )
            if img_url:
                embed.set_thumbnail(url=img_url)
            embed.set_footer(text=f"Analizado para {interaction.user.display_name}")

            await interaction.followup.send(embed=embed)
        except Exception as e:
            await interaction.followup.send(f"❌ Error al analizar la imagen: {e}")


async def setup(bot: commands.Bot):
    await bot.add_cog(VisionCog(bot))
