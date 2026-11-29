import logging
import re
import time
import urllib.parse
from typing import Any, Dict, List, Optional

import aiohttp
import discord
from bs4 import BeautifulSoup
from discord import app_commands
from discord.ext import commands

import config

logger = logging.getLogger("orionXn.cogs.anime")
HTML_PARSER = "html.parser"


async def _inspect_jkplayer(session: aiohttp.ClientSession, player_url: str, p_headers: dict) -> Optional[str]:
    try:
        async with session.get(player_url, headers=p_headers, timeout=aiohttp.ClientTimeout(total=6)) as p_resp:
            if p_resp.status == 200:
                p_text = await p_resp.text()
                m3u8_matches = re.findall(r'https?://[^\s"\'<>]+\.m3u8[^\s"\'<>]*', p_text)
                if m3u8_matches:
                    return m3u8_matches[0]
    except Exception:
        pass
    return None


class JKAnimeClient:
    """Cliente y Scraper para streaming directo HD desde JKAnime (jkanime.net)."""

    BASE_URL = "https://jkanime.net"
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }

    @classmethod
    async def search(cls, query: str) -> List[Dict[str, Any]]:
        """Busca animes en el catálogo de JKAnime."""
        clean_q = query.strip().replace(" ", "_").lower()
        url = f"{cls.BASE_URL}/buscar/{clean_q}/"
        results = []
        try:
            async with (
                aiohttp.ClientSession(headers=cls.HEADERS) as session,
                session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp,
            ):
                if resp.status == 200:
                    soup = BeautifulSoup(await resp.text(), HTML_PARSER)
                    items = soup.select(".anime__item")
                    for it in items:
                        a = it.select_one("a")
                        title_el = it.select_one("h5")
                        img_el = it.select_one(".anime__item__pic")
                        if a:
                            href = a.get("href", "")
                            slug = href.strip("/").split("/")[-1]
                            title = title_el.text.strip() if title_el else slug.replace("-", " ").title()
                            img = img_el.get("data-setbg", "") if img_el else ""
                            results.append(
                                {
                                    "title": title,
                                    "slug": slug,
                                    "url": href if href.startswith("http") else f"{cls.BASE_URL}{href}",
                                    "img": img,
                                    "source": "JKAnime",
                                }
                            )
        except Exception as e:
            logger.exception(f"Error buscando en JKAnime: {e}")
        return results

    @classmethod
    async def get_stream_url(cls, slug: str, episode: int = 1) -> Optional[Dict[str, Any]]:
        """Extrae el stream directo HLS (.m3u8) de un episodio de JKAnime."""
        ep_url = f"{cls.BASE_URL}/{slug}/{episode}/"
        try:
            async with (
                aiohttp.ClientSession(headers=cls.HEADERS) as session,
                session.get(ep_url, timeout=aiohttp.ClientTimeout(total=8)) as resp,
            ):
                if resp.status != 200:
                    return None
                text = await resp.text()
                soup = BeautifulSoup(text, HTML_PARSER)
                title = soup.title.string if soup.title else f"{slug.replace('-', ' ').title()} - Episodio {episode}"

                # Extraer enlaces de jkplayer
                jkplayers = re.findall(r'https://jkanime\.net/jkplayer/[^"\'\s<>]+', text)
                if not jkplayers:
                    return None

                # Inspeccionar servidores de jkplayer
                p_headers = {**cls.HEADERS, "Referer": ep_url}
                for player_url in jkplayers:
                    m3u8 = await _inspect_jkplayer(session, player_url, p_headers)
                    if m3u8:
                        return {
                            "title": title,
                            "slug": slug,
                            "episode": episode,
                            "page_url": ep_url,
                            "player_url": player_url,
                            "stream_url": m3u8,
                            "source": "JKAnime",
                        }
        except Exception as e:
            logger.exception(f"Error extrayendo stream de JKAnime ({slug}/{episode}): {e}")
        return None


class AnimeAV1Client:
    """Cliente y Scraper para el catálogo de AnimeAV1 (animeav1.com)."""

    BASE_URL = "https://animeav1.com"
    HEADERS = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://animeav1.com/",
    }

    @classmethod
    async def search(cls, query: str) -> List[Dict[str, Any]]:
        """Busca animes en el catálogo de AnimeAV1."""
        url = f"{cls.BASE_URL}/catalogo?search={urllib.parse.quote(query)}"
        results = []
        try:
            async with (
                aiohttp.ClientSession(headers=cls.HEADERS) as session,
                session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp,
            ):
                if resp.status == 200:
                    text = await resp.text()
                    soup = BeautifulSoup(text, HTML_PARSER)
                    for a in soup.find_all("a", href=True):
                        href = a["href"]
                        if href.startswith("/media/") and "/" not in href[7:]:
                            title = a.text.strip().replace("Ver ", "")
                            img = a.find("img")
                            img_url = img.get("src") if img else ""
                            if title and not any(r["slug"] == href for r in results):
                                results.append(
                                    {
                                        "title": title,
                                        "slug": href,
                                        "url": f"{cls.BASE_URL}{href}",
                                        "img": img_url,
                                        "source": "AnimeAV1",
                                    }
                                )
        except Exception as e:
            logger.exception(f"Error buscando en AnimeAV1: {e}")
        return results

    @classmethod
    async def get_latest_episodes(cls) -> List[Dict[str, Any]]:
        """Obtiene los episodios más recientes emitidos en AnimeAV1."""
        results = []
        try:
            async with (
                aiohttp.ClientSession(headers=cls.HEADERS) as session,
                session.get(cls.BASE_URL, timeout=aiohttp.ClientTimeout(total=8)) as resp,
            ):
                if resp.status == 200:
                    text = await resp.text()
                    soup = BeautifulSoup(text, HTML_PARSER)
                    for a in soup.find_all("a", href=True):
                        href = a["href"]
                        match = re.match(r"^/media/([^/]+)/(\d+)", href)
                        if match:
                            slug, ep_num = match.groups()
                            title = a.text.strip().replace("Ver ", "")
                            if not any(r["url"] == href for r in results):
                                results.append(
                                    {
                                        "title": title or slug.replace("-", " ").title(),
                                        "slug": slug,
                                        "episode": int(ep_num),
                                        "url": f"{cls.BASE_URL}{href}",
                                        "source": "AnimeAV1",
                                    }
                                )
        except Exception as e:
            logger.exception(f"Error extrayendo episodios recientes de AnimeAV1: {e}")
        return results[:15]

    @classmethod
    async def get_episode_stream(cls, slug_or_url: str, episode_num: int = 1) -> Optional[Dict[str, Any]]:
        """Extrae el stream directo HLS (.m3u8) o reproductor de un episodio específico."""
        if slug_or_url.startswith("http"):
            ep_url = slug_or_url if re.search(r"/\d+$", slug_or_url) else f"{slug_or_url}/{episode_num}"
        else:
            clean_slug = slug_or_url.strip("/").replace("media/", "")
            ep_url = f"{cls.BASE_URL}/media/{clean_slug}/{episode_num}"

        try:
            async with (
                aiohttp.ClientSession(headers=cls.HEADERS) as session,
                session.get(ep_url, timeout=aiohttp.ClientTimeout(total=8)) as resp,
            ):
                if resp.status == 200:
                    text = await resp.text()
                    soup = BeautifulSoup(text, HTML_PARSER)
                    title = soup.title.string if soup.title else f"Episodio {episode_num}"

                    iframe_src = None
                    for ifr in soup.find_all("iframe"):
                        src = ifr.get("src")
                        if src and ("player" in src or "zilla" in src or "embed" in src):
                            iframe_src = src
                            break
                    if not iframe_src:
                        first_ifr = soup.find("iframe")
                        if first_ifr:
                            iframe_src = first_ifr.get("src")

                    player_url = iframe_src or ep_url
                    direct_m3u8 = None
                    if player_url and "player.zilla-networks.com/play/" in player_url:
                        play_hash = player_url.split("/play/")[-1].split("?")[0].strip("/")
                        if play_hash:
                            direct_m3u8 = f"https://player.zilla-networks.com/m3u8/{play_hash}"

                    return {
                        "title": title,
                        "page_url": ep_url,
                        "player_url": player_url,
                        "stream_url": direct_m3u8 or player_url,
                        "episode": episode_num,
                        "source": "AnimeAV1",
                    }
        except Exception as e:
            logger.exception(f"Error extrayendo stream de {ep_url}: {e}")
        return None


def _filter_season_slugs(valid_slugs: List[str], season: int) -> List[str]:
    candidate_slugs = []
    if season == 2:
        s2_slugs = [
            sl
            for sl in valid_slugs
            if any(
                k in sl.lower()
                for k in ["season-2", "2nd-season", "-2nd", "-season-ii", "-part-2", "-2", "arise-from-the-shadow"]
            )
        ]
        if s2_slugs:
            candidate_slugs.extend(s2_slugs)
    elif season >= 3:
        s3_slugs = [
            sl
            for sl in valid_slugs
            if any(
                k in sl.lower()
                for k in [
                    f"season-{season}",
                    f"{season}rd-season",
                    f"{season}th-season",
                    f"-part-{season}",
                    f"-{season}",
                ]
            )
        ]
        if s3_slugs:
            candidate_slugs.extend(s3_slugs)
    else:
        s1_slugs = [
            sl
            for sl in valid_slugs
            if not any(
                k in sl.lower()
                for k in ["season-2", "season-3", "season-4", "2nd", "3rd", "4th", "reawakening", "beyond-the-system"]
            )
        ]
        if s1_slugs:
            candidate_slugs.extend(s1_slugs)

    for sl in valid_slugs:
        if sl not in candidate_slugs:
            candidate_slugs.append(sl)
    return candidate_slugs


async def _probe_jkplayer_stream(s: aiohttp.ClientSession, p: str, ep_url: str) -> Optional[str]:
    try:
        async with s.get(p, headers={"Referer": ep_url}, timeout=aiohttp.ClientTimeout(total=4)) as pr:
            if pr.status == 200:
                p_text = await pr.text()
                m3u8_match = re.search(r'https?://[^\s"\'<>]+\.m3u8[^\s"\'<>]*', p_text)
                if m3u8_match:
                    return m3u8_match.group(0)
    except Exception:
        pass
    return None


async def _probe_jk_episode(
    s: aiohttp.ClientSession, slug: str, episode: int, season: int, title: str
) -> Optional[Dict[str, Any]]:
    ep_url = f"https://jkanime.net/{slug}/{episode}/"
    try:
        async with s.get(ep_url, timeout=aiohttp.ClientTimeout(total=5)) as er:
            if er.status != 200:
                return None
            e_html = await er.text()
            jkplayers = re.findall(r'https:\/\/jkanime\.net\/jkplayer\/[^\s"\'<>]+', e_html)
            for p in jkplayers:
                m3u8_url = await _probe_jkplayer_stream(s, p, ep_url)
                if m3u8_url:
                    season_tag = f"T{season} • " if season > 1 else ""
                    return {
                        "title": f"{title.title()} ({season_tag}Ep. {episode})",
                        "stream_url": m3u8_url,
                        "player_url": p,
                        "page_url": ep_url,
                        "episode": episode,
                        "season": season,
                        "source": "JKAnime HD",
                        "slug": slug,
                        "img": "",
                    }
    except Exception:
        pass
    return None


class AnimeControlView(discord.ui.View):
    def __init__(self, stream_url: str, act_link: str):
        super().__init__(timeout=3600)
        self.add_item(
            discord.ui.Button(
                label="🚀 Abrir Actividad en Discord", url=act_link, style=discord.ButtonStyle.link, emoji="📺"
            )
        )
        self.add_item(discord.ui.Button(label="🍿 Stream HD", url=stream_url, style=discord.ButtonStyle.link))

    @discord.ui.button(label="⏹️ Finalizar Sesión", style=discord.ButtonStyle.danger)
    async def stop_session(self, btn_interaction: discord.Interaction, button: discord.ui.Button):
        await btn_interaction.response.send_message("⏹️ **Sesión de anime finalizada en la sala.**", ephemeral=True)
        self.stop()


def _pick_season_result(results: List[Dict[str, Any]], season: int) -> Dict[str, Any]:
    if season == 1:
        return next(
            (
                r
                for r in results
                if not any(
                    k in r["slug"].lower() for k in ["season-2", "2nd", "arise-from-the-shadow", "season-3", "3rd"]
                )
            ),
            results[0],
        )
    if season == 2:
        return next(
            (r for r in results if any(k in r["slug"].lower() for k in ["season-2", "2nd", "arise-from-the-shadow"])),
            results[0],
        )
    return results[0]


async def _fallback_jkanime(nombre: str, ep_num: int, season_num: int, slug: str) -> Optional[Dict[str, Any]]:
    search_jk = await JKAnimeClient.search(nombre)
    if search_jk:
        real_slug = _pick_season_result(search_jk, season_num)["slug"]
        stream = await JKAnimeClient.get_stream_url(real_slug, ep_num)
        if stream:
            return stream
    return await JKAnimeClient.get_stream_url(slug, ep_num)


async def _fallback_animeav1(nombre: str, ep_num: int, season_num: int, slug: str) -> Optional[Dict[str, Any]]:
    search_av1 = await AnimeAV1Client.search(nombre)
    if search_av1:
        real_slug = _pick_season_result(search_av1, season_num)["slug"].replace("/media/", "")
        stream = await AnimeAV1Client.get_episode_stream(real_slug, ep_num)
        if stream:
            return stream
    return await AnimeAV1Client.get_episode_stream(slug, ep_num)


async def _resolve_play_stream(nombre: str, ep_num: int, season_num: int, slug: str, cog) -> Optional[Dict[str, Any]]:
    stream_data = await cog.resolve_hd_stream(nombre, ep_num, season_num)
    if stream_data:
        return stream_data
    stream_data = await _fallback_jkanime(nombre, ep_num, season_num, slug)
    if stream_data:
        return stream_data
    return await _fallback_animeav1(nombre, ep_num, season_num, slug)


async def _sync_anime_room_state(voice_channel_id: int, payload: dict):
    try:
        async with aiohttp.ClientSession(headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}) as s:
            await s.post(
                f"https://orion-activity.pages.dev/api/room/{voice_channel_id}",
                json=payload,
                timeout=aiohttp.ClientTimeout(total=5),
            )
            await s.post(
                "https://orion-activity.pages.dev/api/room/global", json=payload, timeout=aiohttp.ClientTimeout(total=5)
            )
    except Exception as se:
        logger.debug(f"Room state sync warning: {se}")


class AnimeCog(commands.Cog, name="Anime & AnimeAV1"):
    """Comandos para buscar, ver y transmitir anime en Go Live."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    anime_group = app_commands.Group(name="anime", description="Comandos de Anime y Streaming Go Live en HD.")

    @anime_group.command(name="search", description="Busca animes en el catálogo de AnimeAV1 y JKAnime.")
    @app_commands.describe(nombre="Nombre o palabra clave del anime")
    async def anime_search(self, interaction: discord.Interaction, nombre: str):
        """Busca animes en AnimeAV1 y JKAnime."""
        await interaction.response.defer(thinking=True)

        # 1. Buscar en JKAnime (catálogo más completo y ordenado por temporadas)
        results = await JKAnimeClient.search(nombre)

        # 2. Complementar con AnimeAV1
        av1_results = await AnimeAV1Client.search(nombre)
        if av1_results:
            for r in av1_results:
                if not any(x["title"].lower() == r["title"].lower() for x in results):
                    results.append(r)

        if not results:
            await interaction.followup.send(f"❌ No encontré animes que coincidan con **'{nombre}'**.")
            return

        # Priorizar Temporada 1 a menos que el usuario haya especificado explícitamente temporada 2+
        has_s2_intent = any(
            k in nombre.lower() for k in ["season 2", "season-2", "2nd", "temporada 2", "parte 2", "part 2", "t2", " 2"]
        )
        if not has_s2_intent:
            results.sort(
                key=lambda r: (
                    1
                    if any(
                        k in r["title"].lower() or k in r.get("slug", "").lower()
                        for k in ["season 2", "season-2", "2nd", "temporada 2", "part-2", "arise-from-the-shadow"]
                    )
                    else 0
                )
            )

        embed = discord.Embed(
            title=f"🌸 Catálogo Anime: Resultados para '{nombre}'",
            description="Usa `/anime play <nombre> [episodio]` para transmitirlo en tu canal de voz.",
            color=0xE91E63,
        )
        for r in results[:5]:
            embed.add_field(
                name=f"📺 {r['title']}",
                value=f"🌐 **Fuente:** `{r.get('source', 'Anime')}` • [Ver Ficha]({r['url']})",
                inline=False,
            )
        if results[0].get("img"):
            embed.set_thumbnail(url=results[0]["img"])
        embed.set_footer(text="OrionXn Anime Studio • Reproductor HD Nativo")

        await interaction.followup.send(embed=embed)

    @anime_group.command(name="latest", description="Muestra los episodios de anime más recientes estrenados.")
    async def anime_latest(self, interaction: discord.Interaction):
        """Muestra los episodios más recientes agregados."""
        await interaction.response.defer(thinking=True)
        latest = await AnimeAV1Client.get_latest_episodes()

        if not latest:
            await interaction.followup.send("❌ No se pudieron cargar los episodios recientes en este momento.")
            return

        embed = discord.Embed(
            title="🌸 Anime: Últimos Episodios Estrenados",
            description="Novedades del catálogo en emisión:",
            color=0xE91E63,
        )

        for ep in latest[:8]:
            embed.add_field(
                name=f"📺 {ep['title']} (Ep. {ep['episode']})",
                value=f'🔗 [Ver Episodio]({ep["url"]})\n▶️ `/anime play nombre:"{ep["slug"]}" episodio:{ep["episode"]}`',
                inline=False,
            )

    @classmethod
    async def resolve_hd_stream(cls, title: str, episode: int = 1, season: int = 1) -> Optional[Dict[str, Any]]:
        """Busca y resuelve un stream HD nativo y directo para el anime desde el catálogo oficial de JKAnime con filtro de temporada."""
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": "https://jkanime.net/",
        }
        clean_title = title.strip()
        parts = clean_title.rsplit(" ", 1)
        if len(parts) == 2 and parts[1].isdigit():
            clean_title = parts[0].rstrip()
        clean_query = clean_title.lower().replace(" ", "_")
        ignore_slugs = {
            "buscar",
            "horario",
            "top",
            "directorio",
            "genero",
            "tipo",
            "estado",
            "notificaciones",
            "guardado",
            "historial",
            "comunidad",
            "perfil",
            "configuracion",
            "dash",
            "usuario",
            "login",
            "registro",
            "panel",
            "admin",
            "app",
            "aplicacion",
            "politicas",
            "dmca",
            "privacidad",
            "terminos",
            "contacto",
            "pedidos",
            "estrenos",
            "assets",
            "img",
            "css",
            "js",
            "favicon.ico",
            "index.php",
        }

        try:
            async with aiohttp.ClientSession(headers=headers) as s:
                search_url = f"https://jkanime.net/buscar/{urllib.parse.quote(clean_query)}/"
                candidate_slugs = []
                try:
                    async with s.get(search_url, timeout=aiohttp.ClientTimeout(total=6)) as r:
                        if r.status == 200:
                            html = await r.text()
                            item_slugs = re.findall(
                                r'<div class="anime__item"[^>]*>[\s\S]*?href="https://jkanime\.net/([a-zA-Z0-9_-]+)/?"',
                                html,
                            )
                            all_found = (
                                item_slugs
                                if item_slugs
                                else re.findall(r'href="https:\/\/jkanime\.net\/([a-zA-Z0-9_-]+)\/?"', html)
                            )
                            valid_slugs = [sl for sl in all_found if sl and sl not in ignore_slugs]
                            candidate_slugs = _filter_season_slugs(valid_slugs, season)
                except Exception as search_err:
                    logger.debug(f"JKAnime search lookup error: {search_err}")

                normalized_slug = re.sub(r"[^a-z0-9]+", "-", clean_title.lower()).strip("-")
                if normalized_slug and normalized_slug not in candidate_slugs and normalized_slug not in ignore_slugs:
                    candidate_slugs.append(normalized_slug)

                for slug in candidate_slugs:
                    res = await _probe_jk_episode(s, slug, episode, season, title)
                    if res:
                        return res
        except Exception as e:
            logger.debug(f"JKAnime stream resolution error: {e}")
        return None

    @anime_group.command(name="play", description="Transmite un episodio de anime en HD en tu canal de voz.")
    @app_commands.describe(
        nombre="Nombre del anime a buscar",
        temporada="Número de temporada (default: 1)",
        episodio="Número de episodio (default: 1)",
    )
    async def anime_play(
        self, interaction: discord.Interaction, nombre: str, temporada: Optional[int] = 1, episodio: Optional[int] = 1
    ):
        """Busca un anime y lo reproduce en sincronía en la Actividad de Discord."""
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message(
                "❌ Debes estar en un canal de voz para iniciar la sesión de anime.", ephemeral=True
            )
            return

        await interaction.response.defer(thinking=True)

        ep_num = episodio or 1
        season_num = temporada or 1
        slug = nombre.strip().lower().replace(" ", "-")

        stream_data = await _resolve_play_stream(nombre, ep_num, season_num, slug, self)
        if not stream_data:
            await interaction.followup.send(
                f"❌ No se encontró el episodio **{ep_num}** (Temporada {season_num}) de **'{nombre}'**."
            )
            return

        voice_channel = interaction.user.voice.channel
        target_stream = stream_data.get("stream_url") or stream_data.get("player_url")

        payload = {
            "title": stream_data["title"],
            "streamUrl": target_stream,
            "episode": stream_data["episode"],
            "source": stream_data.get("source", "JKAnime HD"),
            "cover": stream_data.get("img", ""),
            "channelId": str(voice_channel.id),
            "updatedAt": int(time.time() * 1000),
        }
        await _sync_anime_room_state(voice_channel.id, payload)

        from cogs.activity import KNOWN_ACTIVITIES, create_activity_invite

        app_id = KNOWN_ACTIVITIES["orion_custom"]["id"]
        bot_token = getattr(config, "DISCORD_TOKEN", "") or getattr(config, "DISCORD_BOT_TOKEN", "")
        activity_invite = await create_activity_invite(voice_channel.id, app_id, bot_token)
        act_url = (
            activity_invite
            or f"https://orion-activity.pages.dev?channel_id={voice_channel.id}&guild_id={interaction.guild_id or ''}"
        )

        embed = discord.Embed(
            title=f"🌸 Reproduciendo Anime: {stream_data['title']}",
            description=(
                f"🎬 **Orion Anime activo en `{voice_channel.name}`**\n\n"
                f"📺 **Episodio:** `{stream_data['episode']}`\n"
                f"🌐 **Fuente:** `{stream_data.get('source', 'Anime')}`\n"
                f"🔗 **Ficha:** [Ver en Catálogo]({stream_data['page_url']})\n\n"
                f"🚀 **Discord Activity:** Haz clic en **'Abrir Actividad'** abajo para sincronizar la sala en la llamada."
            ),
            color=0x111319,
        )
        embed.add_field(
            name="🍿 Stream Directo", value=f"[Abrir Reproductor HD]({stream_data['player_url']})", inline=False
        )
        embed.set_footer(text=f"Iniciado por {interaction.user.display_name} • Discord Embedded App SDK")

        msg_content = (
            f"🚀 **Haz clic aquí para iniciar la actividad en la llamada:** {act_url}" if activity_invite else None
        )
        await interaction.followup.send(
            content=msg_content, embed=embed, view=AnimeControlView(stream_data["player_url"], act_url)
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(AnimeCog(bot))
