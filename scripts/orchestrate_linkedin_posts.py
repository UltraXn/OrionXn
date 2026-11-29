import contextlib
import sys
from pathlib import Path

if sys.platform == "win32":
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Asegurar que el root del proyecto esté en sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
import logging
import os

import aiohttp

import config
from careers import posts, radar
from careers.profile import load_profile
from careers.tool import get_store

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("orchestrate_linkedin")


async def main():
    profile = load_profile()
    store = get_store()

    print(f"[*] Perfil cargado: queries={profile.queries[: posts.POSTS_MAX_QUERIES]}")
    print(f"[*] Exclude companies={profile.exclude_companies}")

    # 1. Buscar en linkedin_posts
    res = await radar.search_jobs(
        profile.queries[: posts.POSTS_MAX_QUERIES],
        profile,
        source_names=["linkedin_posts"],
        fresh_posts=True,
        store=store,
    )

    print(f"[*] Total ofertas encontradas: {len(res.jobs)}")
    print(f"[*] Counts: {res.counts}")
    print(f"[*] Errores: {res.errors}")

    visible = [j for j in res.jobs if j.gate != "FAIL" and j.score >= radar.MIN_SHOW_SCORE]
    top = visible[:5]

    print(f"[*] Ofertas visibles ({len(visible)}):")
    for i, j in enumerate(top, 1):
        print(f"  {i}. [{j.score} pts | {j.gate}] {j.title} — {j.company} ({j.url})")

    if not top:
        print("[-] No se encontraron ofertas visibles para enviar.")
        return None

    # 2. Registrar en store y obtener app_ids
    apps = [store.app_for_job(j.key) for j in top]
    app_ids = [int(a["id"]) for a in apps]
    print(f"[*] Applications registradas: {app_ids}")

    # 3. Formatear mensaje
    header = f"💼 **Publicaciones de LinkedIn ({len(visible)} encontradas):**"
    lines = [header]
    for i, j in enumerate(top, 1):
        lines.append(radar.format_job_line(j, i))
    if len(visible) > len(top):
        lines.append(f"… y {len(visible) - len(top)} más guardadas en store.")
    lines.append("_Toca **Preparar 1..N** para adaptar CV y carta, o **Panel CV** (`!panel_cv #id`) para auditarla._")
    full_content = "\n".join(lines)

    # 4. Construir componentes Discord interactivos
    components = [
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 1,  # Primary (azul)
                    "label": f"Preparar {i}",
                    "custom_id": f"job:prep:{app_id}",
                }
                for i, app_id in enumerate(app_ids, 1)
            ],
        },
        {
            "type": 1,
            "components": [
                {
                    "type": 2,
                    "style": 2,  # Secondary (gris)
                    "label": f"Descartar {i}",
                    "custom_id": f"job:skip:{app_id}",
                }
                for i, app_id in enumerate(app_ids, 1)
            ],
        },
    ]

    # 5. Enviar mensaje por Discord REST API
    token = getattr(config, "DISCORD_TOKEN", "") or os.getenv("DISCORD_TOKEN", "")
    creator_id = getattr(config, "CREATOR_ID", 256492108041551873)

    if not token:
        print("[-] ERROR: No hay DISCORD_TOKEN.")
        return None

    async with aiohttp.ClientSession() as session:
        headers = {
            "Authorization": f"Bot {token}",
            "Content-Type": "application/json",
        }
        # Abrir canal de DM con el Creador
        async with session.post(
            "https://discord.com/api/v10/users/@me/channels",
            json={"recipient_id": str(creator_id)},
            headers=headers,
        ) as dm_resp:
            if dm_resp.status >= 400:
                body = await dm_resp.text()
                print(f"[-] Error abriendo DM ({dm_resp.status}): {body}")
                return None
            dm_channel = await dm_resp.json()
            channel_id = dm_channel["id"]
            print(f"[*] Canal DM obtenido: {channel_id}")

        # Enviar el mensaje con componentes
        payload = {
            "content": full_content,
            "components": components,
        }
        async with session.post(
            f"https://discord.com/api/v10/channels/{channel_id}/messages",
            json=payload,
            headers=headers,
        ) as msg_resp:
            if msg_resp.status >= 400:
                body = await msg_resp.text()
                print(f"[-] Error enviando mensaje ({msg_resp.status}): {body}")
                return None
            msg_data = await msg_resp.json()
            print(f"[+] Mensaje enviado exitosamente al DM de Nero! Message ID: {msg_data.get('id')}")

    # Retornar resumen
    print("[+] Orquestación completada exitosamente.")
    return {
        "total_found": len(res.jobs),
        "visible_count": len(visible),
        "top_sent": [
            {"idx": i, "app_id": a_id, "title": j.title, "company": j.company, "score": j.score, "url": j.url}
            for i, (a_id, j) in enumerate(zip(app_ids, top, strict=False), 1)
        ],
    }


if __name__ == "__main__":
    result = asyncio.run(main())
