import asyncio
import os
from datetime import datetime, timezone
import httpx
from dotenv import load_dotenv
from log import log

# Charge les variables depuis le fichier .env
load_dotenv()
WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
if not WEBHOOK_URL:
    raise SystemExit("Erreur : DISCORD_WEBHOOK_URL est absente ou vide dans le .env")


async def send_live_notification(client, stream_url, stream_title, stream_category, stream_category_image=None, started_at=None,):
    embed = {
        "title": stream_title,
        "url": stream_url,
        "description": (
            f"Catégorie : **{stream_category}**\n"
            f"[Regarder le live sur Twitch]({stream_url})"
        ),
        "color": 0xBDEEFF,
        "timestamp": started_at or datetime.now(timezone.utc).isoformat(),
    }

    if stream_category_image:
        embed["thumbnail"] = {"url": stream_category_image}

    payload = {
        "content": f"@everyone Je suis en live sur <{stream_url}> !",
        "embeds": [embed],
    }

    try:
        response = await client.post(WEBHOOK_URL, json=payload)
        response.raise_for_status()
        log(f"Message Discord envoyé (statut {response.status_code})")
    except httpx.HTTPError as err:
        log(f"Échec de l'envoi Discord : {err}")


if __name__ == "__main__":
    async def test():
        async with httpx.AsyncClient(timeout=10.0) as client:
            await send_live_notification(
                client,
                "https://www.twitch.tv/dypigzx",
                "TITRE DE LIVE - TEST",
                "CATEGORIE DE LIVE - TEST",
                "https://placehold.co/285x380/png",
            )

    try:
        asyncio.run(test())
    except KeyboardInterrupt:
        log("Arrêt propre du script (Ctrl+C).")