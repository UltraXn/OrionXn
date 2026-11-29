import contextlib
import json
import logging
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import discord
from discord import app_commands
from discord.ext import commands

import config
from inference import engine

logger = logging.getLogger("orionXn.cogs.cinema")

DB_PATH = Path(getattr(config, "DB_PATH", "hermes_memory.db"))
VAULT_MOVIES_DIR = Path("Vault/30-Memoria-IA/Cine/Peliculas")
MOVIES_MEDIA_DIR = Path("media/movies")
MOVIES_MEDIA_DIR.mkdir(parents=True, exist_ok=True)


class MovieDatabase:
    """Maneja la persistencia de películas en SQLite y el Vault de Obsidian."""

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self._init_db()

    def _get_conn(self):
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=30000;")
        return conn

    def _init_db(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS movies (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    year INTEGER,
                    genre TEXT,
                    director TEXT,
                    synopsis TEXT,
                    rating REAL,
                    poster_url TEXT,
                    stream_url TEXT,
                    status TEXT DEFAULT 'pendiente',
                    user_rating INTEGER,
                    user_review TEXT,
                    added_by TEXT,
                    added_by_id INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()

    def add_movie(self, movie_data: Dict[str, Any]) -> int:
        with self._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO movies (title, year, genre, director, synopsis, rating, poster_url, stream_url, status, user_rating, user_review, added_by, added_by_id)
                VALUES (:title, :year, :genre, :director, :synopsis, :rating, :poster_url, :stream_url, :status, :user_rating, :user_review, :added_by, :added_by_id)
            """,
                movie_data,
            )
            conn.commit()
            movie_id = cur.lastrowid

        # Sincronizar con Obsidian
        self.sync_to_obsidian(movie_data)
        return movie_id

    def get_movies(
        self, status: Optional[str] = None, genre: Optional[str] = None, search: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        query = "SELECT id, title, year, genre, director, synopsis, rating, poster_url, stream_url, status, user_rating, user_review, added_by, added_by_id, created_at FROM movies WHERE 1=1"
        params = []

        if status and status != "todas":
            query += " AND status = ?"
            params.append(status)
        if genre:
            query += " AND genre LIKE ?"
            params.append(f"%{genre}%")
        if search:
            query += " AND (title LIKE ? OR synopsis LIKE ? OR director LIKE ?)"
            params.extend([f"%{search}%", f"%{search}%", f"%{search}%"])

        query += " ORDER BY id DESC"

        with self._get_conn() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute(query, params)
            rows = cur.fetchall()
            return [dict(r) for r in rows]

    def get_movie_by_id(self, movie_id: int) -> Optional[Dict[str, Any]]:
        with self._get_conn() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM movies WHERE id = ?", (movie_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def get_movie_by_title(self, title: str) -> Optional[Dict[str, Any]]:
        with self._get_conn() as conn:
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT * FROM movies WHERE title LIKE ? ORDER BY id DESC LIMIT 1", (f"%{title}%",))
            row = cur.fetchone()
            return dict(row) if row else None

    def update_rating(self, movie_id: int, user_rating: int, user_review: str) -> bool:
        with self._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE movies
                SET user_rating = ?, user_review = ?, status = 'vista'
                WHERE id = ?
            """,
                (user_rating, user_review, movie_id),
            )
            conn.commit()

        movie = self.get_movie_by_id(movie_id)
        if movie:
            self.sync_to_obsidian(movie)
        return True

    def delete_movie(self, movie_id: int) -> bool:
        movie = self.get_movie_by_id(movie_id)
        with self._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM movies WHERE id = ?", (movie_id,))
            conn.commit()

        if movie:
            safe_title = re.sub(r'[\\/*?:"<>|]', "", movie.get("title", ""))
            obsidian_file = VAULT_MOVIES_DIR / f"{safe_title}.md"
            if obsidian_file.exists():
                with contextlib.suppress(Exception):
                    obsidian_file.unlink()
        return True

    def sync_to_obsidian(self, movie_data: Dict[str, Any]):
        """Crea o actualiza la ficha de la película en el Vault de Obsidian."""
        try:
            VAULT_MOVIES_DIR.mkdir(parents=True, exist_ok=True)
            title = movie_data.get("title", "Sin Titulo")
            safe_title = re.sub(r'[\\/*?:"<>|]', "", title)
            file_path = VAULT_MOVIES_DIR / f"{safe_title}.md"

            genres = [g.strip() for g in str(movie_data.get("genre", "")).split(",") if g.strip()]
            tags = ["#cine", "#pelicula"] + [f"#{re.sub(r'[^a-zA-Z0-9]', '', g.lower())}" for g in genres if g]

            md_content = f"""---
titulo: "{title}"
año: {movie_data.get("year") or 0}
director: "{movie_data.get("director") or "Desconocido"}"
género: {json.dumps(genres, ensure_ascii=False)}
rating_critica: {movie_data.get("rating") or 0.0}
mi_calificacion: {movie_data.get("user_rating") or "null"}
estado: "{movie_data.get("status", "pendiente")}"
stream_url: "{movie_data.get("stream_url") or ""}"
agregado_por: "{movie_data.get("added_by", "")}"
tags: {json.dumps(tags, ensure_ascii=False)}
fecha_registro: "{datetime.now().strftime("%Y-%m-%d %H:%M")}"
---

# 🎬 {title} ({movie_data.get("year") or "N/A"})

{f"![Póster]({movie_data['poster_url']})" if movie_data.get("poster_url") else ""}

* **Director:** {movie_data.get("director") or "Desconocido"}
* **Género:** {movie_data.get("genre") or "N/A"}
* **Calificación Crítica:** ⭐ {movie_data.get("rating") or "N/A"}/10
* **Estado:** `{movie_data.get("status", "pendiente").upper()}`
{f"* **Mi Calificación:** 🌟 {movie_data['user_rating']}/10" if movie_data.get("user_rating") else ""}
{f"* **Enlace de Reproducción:** [Ver Película / Stream]({movie_data['stream_url']})" if movie_data.get("stream_url") else ""}

## 📖 Sinopsis
{movie_data.get("synopsis") or "Sin sinopsis registrada."}

## 📝 Reseña y Notas de Nero
{movie_data.get("user_review") or "Aún no se ha registrado una reseña para esta película."}
"""
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(md_content)
        except Exception as e:
            logger.error(f"Error sincronizando película con Obsidian: {e}")


db = MovieDatabase()


async def enrich_movie_with_ai(query: str) -> Dict[str, Any]:
    """Usa IA para autocompletar metadatos de la película (sinopsis, año, director, géneros, rating)."""
    prompt = f"""Eres un experto en cine y bases de datos cinematográficas (TMDB/IMDb).
Dado el nombre de la película o serie "{query}", extrae sus metadatos exactos en formato JSON estricto:
{{
  "title": "Título oficial exacto",
  "year": 2024,
  "genre": "Géneros separados por coma (ej: Sci-Fi, Drama, Misterio)",
  "director": "Nombre del director",
  "synopsis": "Sinopsis atractiva y concisa en español (3 a 5 líneas)",
  "rating": 8.5,
  "poster_url": "URL pública de imagen de alta calidad del póster oficial (ej: de TMDB o Wikipedia/IMDb, si no estás 100% seguro pon '')"
}}
Responde SOLO con el bloque JSON."""

    try:
        res = await engine.chat_completion(
            messages=[{"role": "user", "content": prompt}], temperature=0.2, forced_provider="omniroute"
        )
        content = res["choices"][0]["message"]["content"].strip()
        json_match = re.search(r"\{[\s\S]*\}", content)
        if json_match:
            data = json.loads(json_match.group(0))
            return data
    except Exception as e:
        logger.warning(f"Error enriqueciendo película con IA: {e}")

    return {
        "title": query,
        "year": None,
        "genre": "Cine",
        "director": "Desconocido",
        "synopsis": "Sinopsis pendiente.",
        "rating": None,
        "poster_url": "",
    }


class MovieListView(discord.ui.View):
    """Vista interactiva con paginación para explorar la cartelera de películas."""

    def __init__(self, movies: List[Dict[str, Any]], user_id: int):
        super().__init__(timeout=180)
        self.movies = movies
        self.user_id = user_id
        self.current_page = 0
        self.total_pages = max(1, len(movies))
        self._update_buttons()

    def _update_buttons(self):
        self.prev_btn.disabled = self.current_page == 0
        self.next_btn.disabled = self.current_page >= self.total_pages - 1

    def get_current_embed(self) -> discord.Embed:
        if not self.movies:
            embed = discord.Embed(
                title="🎬 Catálogo de Películas Vacío",
                description="No se encontraron películas con los filtros seleccionados.\nUsa `/movie add <título>` para agregar la primera.",
                color=0xE74C3C,
            )
            return embed

        movie = self.movies[self.current_page]
        title = movie.get("title", "Sin Título")
        year = f" ({movie['year']})" if movie.get("year") else ""
        status_emoji = "✅" if movie.get("status") == "vista" else ("⭐" if movie.get("status") == "favorita" else "⏳")

        embed = discord.Embed(
            title=f"🎬 {title}{year}",
            description=movie.get("synopsis", "Sin sinopsis."),
            color=0x3498DB if movie.get("status") == "pendiente" else 0x2ECC71,
        )

        embed.add_field(name="🎭 Género", value=movie.get("genre") or "N/A", inline=True)
        embed.add_field(name="🎬 Director", value=movie.get("director") or "N/A", inline=True)
        embed.add_field(name="⭐ Calificación Crítica", value=f"{movie.get('rating') or 'N/A'}/10", inline=True)
        embed.add_field(
            name="📌 Estado", value=f"{status_emoji} {movie.get('status', 'pendiente').capitalize()}", inline=True
        )

        if movie.get("user_rating"):
            embed.add_field(name="🌟 Calificación de Nero", value=f"{movie['user_rating']}/10", inline=True)
        if movie.get("user_review"):
            embed.add_field(name="📝 Reseña", value=movie["user_review"], inline=False)
        if movie.get("stream_url"):
            embed.add_field(
                name="🍿 Enlace Stream / Sala", value=f"[Abrir Reproductor]({movie['stream_url']})", inline=False
            )

        if movie.get("poster_url"):
            embed.set_image(url=movie["poster_url"])

        embed.set_footer(
            text=f"Película {self.current_page + 1} de {self.total_pages} • Agregada por {movie.get('added_by', 'Desconocido')}"
        )
        return embed

    @discord.ui.button(label="◀️ Anterior", style=discord.ButtonStyle.secondary, custom_id="prev_movie")
    async def prev_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page > 0:
            self.current_page -= 1
            self._update_buttons()
            await interaction.response.edit_message(embed=self.get_current_embed(), view=self)

    @discord.ui.button(label="Siguiente ▶️", style=discord.ButtonStyle.primary, custom_id="next_movie")
    async def next_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._update_buttons()
            await interaction.response.edit_message(embed=self.get_current_embed(), view=self)

    @discord.ui.button(label="🎲 Aleatoria", style=discord.ButtonStyle.success, custom_id="random_movie")
    async def random_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        import random

        if len(self.movies) > 1:
            new_page = random.randint(0, len(self.movies) - 1)
            while new_page == self.current_page and len(self.movies) > 1:
                new_page = random.randint(0, len(self.movies) - 1)
            self.current_page = new_page
            self._update_buttons()
            await interaction.response.edit_message(embed=self.get_current_embed(), view=self)


class CinemaControlView(discord.ui.View):
    def __init__(self, vc: Optional[discord.VoiceClient], stream_link: Optional[str], act_url: Optional[str] = None):
        super().__init__(timeout=3600)
        self.vc = vc
        if act_url:
            self.add_item(
                discord.ui.Button(
                    label="🚀 Abrir Actividad en Discord", url=act_url, style=discord.ButtonStyle.link, emoji="📺"
                )
            )
        if stream_link and stream_link.startswith("http"):
            self.add_item(discord.ui.Button(label="🍿 Stream HD", url=stream_link, style=discord.ButtonStyle.link))

    @discord.ui.button(label="⏸️ Pausar / Reanudar", style=discord.ButtonStyle.primary)
    async def pause_resume(self, btn_interaction: discord.Interaction, button: discord.ui.Button):
        if self.vc and self.vc.is_connected():
            if self.vc.is_playing():
                self.vc.pause()
                await btn_interaction.response.send_message("⏸️ Audio de la película pausado.", ephemeral=True)
            elif self.vc.is_paused():
                self.vc.resume()
                await btn_interaction.response.send_message("▶️ Audio de la película reanudado.", ephemeral=True)
            else:
                await btn_interaction.response.send_message(
                    "ℹ️ No hay audio reproduciéndose actualmente.", ephemeral=True
                )
        else:
            await btn_interaction.response.send_message("❌ Orion no está conectado al canal de voz.", ephemeral=True)

    @discord.ui.button(label="⏹️ Finalizar Sesión", style=discord.ButtonStyle.danger)
    async def stop_session(self, btn_interaction: discord.Interaction, button: discord.ui.Button):
        if self.vc and self.vc.is_connected():
            if self.vc.is_playing():
                self.vc.stop()
            await self.vc.disconnect()
        await btn_interaction.response.send_message("⏹️ Sesión de cine finalizada. Orion salió del canal de voz.")
        self.stop()


class CinemaCog(commands.Cog, name="Orion Cinema & Películas"):
    """Gestor de Películas, Catálogo de Streaming y Watch Parties de OrionXn."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    movie_group = app_commands.Group(
        name="movie", description="Comandos de cartelera, streaming y guardado de películas de OrionXn."
    )

    @movie_group.command(
        name="add", description="Guarda una película en tu catálogo de Orion con autocompletado inteligente de IA."
    )
    @app_commands.describe(
        titulo="Nombre de la película o serie a guardar",
        stream_url="Enlace de streaming, video directo o sala compartida (opcional)",
        estado="Estado inicial de la película (pendiente, vista, favorita)",
        notas="Notas personales o por qué la quieres ver",
    )
    @app_commands.choices(
        estado=[
            app_commands.Choice(name="⏳ Pendiente por ver", value="pendiente"),
            app_commands.Choice(name="✅ Ya la vi", value="vista"),
            app_commands.Choice(name="⭐ Favorita", value="favorita"),
        ]
    )
    async def movie_add(
        self,
        interaction: discord.Interaction,
        titulo: str,
        stream_url: Optional[str] = None,
        estado: Optional[str] = "pendiente",
        notas: Optional[str] = None,
    ):
        """Agrega una película enriqueciendo automáticamente con IA."""
        await interaction.response.defer(thinking=True)

        meta = await enrich_movie_with_ai(titulo)
        movie_data = {
            "title": meta.get("title") or titulo,
            "year": meta.get("year"),
            "genre": meta.get("genre") or "Cine",
            "director": meta.get("director") or "Desconocido",
            "synopsis": meta.get("synopsis") or "Sinopsis pendiente.",
            "rating": meta.get("rating"),
            "poster_url": meta.get("poster_url") or "",
            "stream_url": stream_url or "",
            "status": estado or "pendiente",
            "user_rating": None,
            "user_review": notas or "",
            "added_by": interaction.user.display_name,
            "added_by_id": interaction.user.id,
        }

        movie_id = db.add_movie(movie_data)

        embed = discord.Embed(
            title=f"🎬 Película Guardada: {movie_data['title']} ({movie_data['year'] or 'N/A'})",
            description=movie_data["synopsis"],
            color=0x2ECC71,
        )
        embed.add_field(name="🎭 Género", value=movie_data["genre"], inline=True)
        embed.add_field(name="🎬 Director", value=movie_data["director"], inline=True)
        embed.add_field(name="⭐ IMDb / Crítica", value=f"{movie_data['rating'] or 'N/A'}/10", inline=True)
        if stream_url:
            embed.add_field(name="🍿 Stream", value=f"[Abrir Enlace]({stream_url})", inline=True)
        if movie_data["poster_url"]:
            embed.set_thumbnail(url=movie_data["poster_url"])

        embed.set_footer(text=f"ID #{movie_id} • Sincronizada con el Vault de Obsidian")
        await interaction.followup.send(embed=embed)

    @movie_group.command(
        name="list", description="Explora tu catálogo de películas con filtros y reproductor interactivo."
    )
    @app_commands.describe(
        estado="Filtrar por estado (pendientes, vistas, favoritas, todas)",
        genero="Filtrar por género (ej: Sci-Fi, Terror, Acción, Animación)",
        busqueda="Buscar por título o palabras clave",
    )
    @app_commands.choices(
        estado=[
            app_commands.Choice(name="⏳ Pendientes por ver", value="pendiente"),
            app_commands.Choice(name="✅ Ya vistas", value="vista"),
            app_commands.Choice(name="⭐ Favoritas", value="favorita"),
            app_commands.Choice(name="🌐 Todas las películas", value="todas"),
        ]
    )
    async def movie_list(
        self,
        interaction: discord.Interaction,
        estado: Optional[str] = "pendiente",
        genero: Optional[str] = None,
        busqueda: Optional[str] = None,
    ):
        """Muestra la lista de películas."""
        movies = db.get_movies(status=estado, genre=genero, search=busqueda)
        view = MovieListView(movies, interaction.user.id)
        await interaction.response.send_message(embed=view.get_current_embed(), view=view)

    @movie_group.command(
        name="recommend", description="Orion analiza tu lista y te recomienda una película según tu estado de ánimo."
    )
    @app_commands.describe(
        animo="¿Qué vibra o estado de ánimo buscas? (ej: algo oscuro, comedia ligera, ciencia ficción profunda)",
        genero="Género específico (opcional)",
    )
    async def movie_recommend(self, interaction: discord.Interaction, animo: str, genero: Optional[str] = None):
        """Recomienda una película de la lista o sugiere una joya."""
        await interaction.response.defer(thinking=True)

        movies = db.get_movies(status="pendiente", genre=genero)
        movies_summary = "\n".join(
            [
                f"- #{m['id']} {m['title']} ({m.get('year')}): {m.get('genre')}. {m.get('synopsis', '')[:100]}..."
                for m in movies[:15]
            ]
        )

        prompt = f"""El usuario pide una recomendación de cine para ver hoy.
Estado de ánimo / Preferencia: "{animo}"
Género preferido: "{genero or "Cualquiera"}"

Películas pendientes en su catálogo de Orion:
{movies_summary if movies_summary else "(No hay películas en su lista actualmente)"}

Instrucciones:
1. Si alguna película de su lista encaja bien con la vibra, recomiéndala con entusiasmo justificando por qué es la ideal para su estado de ánimo.
2. Si ninguna de la lista encaja o la lista está vacía, recomienda una joya cinematográfica brillante que cumpla con su petición.
3. Responde con la personalidad de Orion / Hermes: culto, cinéfilo, directo y entretenido."""

        try:
            res = await engine.chat_completion(
                messages=[{"role": "user", "content": prompt}], temperature=0.7, forced_provider="omniroute"
            )
            recommendation = res["choices"][0]["message"]["content"]

            embed = discord.Embed(
                title="🍿 Recomendación de Cine de Orion", description=recommendation[:3900], color=0xF39C12
            )
            embed.set_footer(text=f"Vibra solicitada: {animo}")
            await interaction.followup.send(embed=embed)
        except Exception as e:
            await interaction.followup.send(f"❌ Error al generar recomendación: {e}")

    @movie_group.command(name="rate", description="Califica una película que ya viste y guarda tu reseña en Obsidian.")
    @app_commands.describe(
        titulo="Nombre de la película a calificar",
        calificacion="Tu puntuación del 1 al 10",
        resena="Tu opinión, crítica o notas personales sobre la película",
    )
    async def movie_rate(
        self,
        interaction: discord.Interaction,
        titulo: str,
        calificacion: app_commands.Range[int, 1, 10],
        resena: Optional[str] = None,
    ):
        """Califica una película y actualiza el Vault."""
        movie = db.get_movie_by_title(titulo)
        if not movie:
            await interaction.response.send_message(
                f"❌ No encontré la película **'{titulo}'** en tu catálogo.", ephemeral=True
            )
            return

        db.update_rating(movie["id"], calificacion, resena or "Sin reseña.")

        embed = discord.Embed(
            title=f"🌟 Calificación Registrada: {movie['title']}",
            description=f"**Tu Puntuación:** ⭐ `{calificacion}/10`\n**Estado:** `VISTA`\n\n**Reseña:**\n{resena or 'Sin reseña detallada.'}",
            color=0xF1C40F,
        )
        if movie.get("poster_url"):
            embed.set_thumbnail(url=movie["poster_url"])
        embed.set_footer(text="Actualizado en la base de datos y en tu Vault de Obsidian")

        await interaction.response.send_message(embed=embed)

    @staticmethod
    def _find_local_movie_file(target_url: Optional[str], movie: Optional[Dict[str, Any]]) -> Optional[str]:
        if target_url and os.path.exists(target_url):
            return target_url
        if movie:
            for ext in (".mp4", ".mkv", ".avi", ".webm", ".mov"):
                potential = MOVIES_MEDIA_DIR / f"{movie['title']}{ext}"
                if potential.exists():
                    return str(potential)
        return None

    @staticmethod
    def _play_movie_audio(voice_client: discord.VoiceClient, local_file: Optional[str], target_url: Optional[str]):
        if local_file:
            try:
                if voice_client.is_playing():
                    voice_client.stop()
                source = discord.FFmpegPCMAudio(local_file)
                voice_client.play(source)
            except Exception as e:
                logger.warning(f"Error reproduciendo archivo local: {e}")
        elif target_url and target_url.startswith(("http://", "https://", "rtmp://")):
            ffmpeg_options = {
                "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5",
                "options": "-vn",
            }
            try:
                if voice_client.is_playing():
                    voice_client.stop()
                source = discord.FFmpegPCMAudio(target_url, **ffmpeg_options)
                voice_client.play(source)
            except Exception as e:
                logger.warning(f"No se pudo reproducir stream directo con FFmpeg: {e}")

    @staticmethod
    def _build_cinema_embed(
        display_title: str,
        target_url: Optional[str],
        movie: Optional[Dict[str, Any]],
        channel_name: str,
        author_name: str,
    ) -> discord.Embed:
        desc = (
            f"🎬 **Orion Cinema conectado en `{channel_name}`**\n\n"
            f"{(movie.get('synopsis') if movie else 'Transmisión iniciada por ' + author_name)}\n\n"
            f"🚀 **Discord Activity:** Haz clic en **'Abrir Actividad'** abajo para sincronizar la película en la llamada."
        )
        embed = discord.Embed(title=f"🍿 Sala de Cine Activa: {display_title}", description=desc, color=0xE74C3C)
        if target_url:
            val = (
                f"[Abrir Stream HD / Watch Room]({target_url})" if target_url.startswith("http") else f"`{target_url}`"
            )
            embed.add_field(name="🌐 Enlace de Transmisión / Sincronización", value=val, inline=False)
        if movie and movie.get("genre"):
            embed.add_field(name="🎭 Género", value=movie["genre"], inline=True)
        if movie and movie.get("rating"):
            embed.add_field(name="⭐ Calificación", value=f"{movie['rating']}/10", inline=True)
        if movie and movie.get("poster_url"):
            embed.set_thumbnail(url=movie["poster_url"])
        embed.set_footer(text=f"Iniciado por {author_name} • Discord Embedded App SDK")
        return embed

    @movie_group.command(
        name="play", description="Orion entra a tu canal de voz e inicia la sesión de cine/transmisión de la película."
    )
    @app_commands.describe(
        titulo="Nombre de la película a transmitir",
        stream_url="Enlace de stream directo, m3u8 o watch room (opcional, si no está en el catálogo)",
    )
    async def movie_play(self, interaction: discord.Interaction, titulo: str, stream_url: Optional[str] = None):
        """Inicia la transmisión de la película en el canal de voz."""
        movie = db.get_movie_by_title(titulo)
        target_url = stream_url or (movie.get("stream_url") if movie else None)

        if not target_url and not movie:
            await interaction.response.send_message(
                f"❌ No encontré la película **'{titulo}'** ni proporcionaste una URL de transmisión.", ephemeral=True
            )
            return

        display_title = movie["title"] if movie else titulo

        # Verificar si el usuario está en un canal de voz
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message(
                "❌ Debes estar en un canal de voz para iniciar la sesión de cine.", ephemeral=True
            )
            return

        await interaction.response.defer(thinking=True)

        voice_channel = interaction.user.voice.channel
        guild = interaction.guild
        voice_client = guild.voice_client

        # Conexión de Voz Oficial y Transmisión de Audio
        try:
            if not voice_client:
                voice_client = await voice_channel.connect()
            elif voice_client.channel != voice_channel:
                await voice_client.move_to(voice_channel)
        except Exception as e:
            logger.warning(f"Error al conectar bot a voz: {e}")

        local_file = self._find_local_movie_file(target_url, movie)
        if voice_client:
            self._play_movie_audio(voice_client, local_file, target_url)

        # Generar Actividad Oficial de Discord en el Canal de Voz
        from cogs.activity import KNOWN_ACTIVITIES, create_activity_invite

        app_id = KNOWN_ACTIVITIES["orion_custom"]["id"]
        bot_token = getattr(config, "DISCORD_TOKEN", "") or getattr(config, "DISCORD_BOT_TOKEN", "")
        activity_invite = await create_activity_invite(voice_channel.id, app_id, bot_token)

        embed = self._build_cinema_embed(
            display_title, target_url, movie, voice_channel.name, interaction.user.display_name
        )
        view = CinemaControlView(voice_client, target_url, activity_invite)
        await interaction.followup.send(embed=embed, view=view)

    @movie_group.command(
        name="scan", description="Escanea la carpeta de películas en el servidor OCI y las indexa automáticamente."
    )
    async def movie_scan(self, interaction: discord.Interaction):
        """Escanea media/movies y agrega películas automáticamente."""
        await interaction.response.defer(thinking=True)

        valid_exts = {".mp4", ".mkv", ".avi", ".webm", ".mov"}
        found_files = (
            [f for f in MOVIES_MEDIA_DIR.iterdir() if f.is_file() and f.suffix.lower() in valid_exts]
            if MOVIES_MEDIA_DIR.exists()
            else []
        )

        if not found_files:
            await interaction.followup.send(
                f"📂 No se encontraron archivos de video en `{MOVIES_MEDIA_DIR}` en el servidor OCI.\nPuedes subir películas vía SCP/SFTP a esa carpeta."
            )
            return

        added_count = 0
        for f in found_files:
            clean_name = re.sub(r"[\._]", " ", f.stem)
            clean_name = re.sub(
                r"(1080p|720p|4k|2160p|bluray|web-dl|x264|x265|hevc|aac|dvdrip).*", "", clean_name, flags=re.IGNORECASE
            ).strip()

            existing = db.get_movie_by_title(clean_name)
            if not existing:
                meta = await enrich_movie_with_ai(clean_name)
                movie_data = {
                    "title": meta.get("title") or clean_name,
                    "year": meta.get("year"),
                    "genre": meta.get("genre") or "Cine",
                    "director": meta.get("director") or "Desconocido",
                    "synopsis": meta.get("synopsis") or f"Archivo local: {f.name}",
                    "rating": meta.get("rating"),
                    "poster_url": meta.get("poster_url") or "",
                    "stream_url": str(f),
                    "status": "pendiente",
                    "user_rating": None,
                    "user_review": f"Archivo local en OCI: {f.name}",
                    "added_by": interaction.user.display_name,
                    "added_by_id": interaction.user.id,
                }
                db.add_movie(movie_data)
                added_count += 1

        await interaction.followup.send(
            f"✅ Escaneo completado: Se indexaron **{added_count}** películas nuevas desde el almacenamiento de la OCI."
        )

    @movie_group.command(
        name="stop", description="Detiene la transmisión de la película y saca a Orion del canal de voz."
    )
    async def movie_stop(self, interaction: discord.Interaction):
        """Detiene la sesión de cine."""
        voice_client = interaction.guild.voice_client if interaction.guild else None
        if voice_client and voice_client.is_connected():
            if voice_client.is_playing():
                voice_client.stop()
            await voice_client.disconnect()
            await interaction.response.send_message("⏹️ Transmisión detenida. Orion salió del canal de voz.")
        else:
            await interaction.response.send_message(
                "ℹ️ Orion no está transmitiendo en ningún canal de voz.", ephemeral=True
            )

    @movie_group.command(name="delete", description="Elimina una película de tu catálogo de Orion.")
    @app_commands.describe(titulo="Nombre de la película a eliminar")
    async def movie_delete(self, interaction: discord.Interaction, titulo: str):
        """Elimina una película."""
        movie = db.get_movie_by_title(titulo)
        if not movie:
            await interaction.response.send_message(f"❌ No encontré la película **'{titulo}'**.", ephemeral=True)
            return

        db.delete_movie(movie["id"])
        await interaction.response.send_message(
            f"🗑️ Película **'{movie['title']}'** eliminada de la cartelera y de Obsidian."
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(CinemaCog(bot))
