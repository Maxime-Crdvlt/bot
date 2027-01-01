import os
from datetime import datetime, timezone
from dotenv import load_dotenv
from log import log

# Charge les variables depuis le fichier .env
load_dotenv()
WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
if not WEBHOOK_URL:
    raise SystemExit("Erreur : DISCORD_WEBHOOK_URL est absente ou vide dans le .env")

EMBED_COLOR_LIVE = 0xBDEEFF
EMBED_COLOR_OFFLINE = 0x7D7D7D
LIVE_ICON_URL = "https://raw.githubusercontent.com/Maxime-Crdvlt/bot/main/assets/twitch-live.gif"
OFFLINE_ICON_URL = "https://raw.githubusercontent.com/Maxime-Crdvlt/bot/main/assets/twitch-offline-848494.png"

def build_embed(stream_url, stream_title, stream_category, stream_category_image=None, started_at=None, is_live=True):
    if is_live:
        color = EMBED_COLOR_LIVE
        footer = {
            "text": "EN LIVE DEPUIS",
            "icon_url": LIVE_ICON_URL,
        }
    else:
        color = EMBED_COLOR_OFFLINE
        footer = {
            "text": "LIVE FINI",
            "icon_url": OFFLINE_ICON_URL,
        }
    embed = {
        "title": stream_title,
        "url": stream_url,
        "description": (
            f"Catégorie : **{stream_category}**\n"
            f"[Regarder le live sur Twitch]({stream_url})"
        ),
        "color": color,
        "timestamp": started_at or datetime.now(timezone.utc).isoformat(),
        "footer": footer
    }
    if stream_category_image:
        embed["thumbnail"] = {"url": stream_category_image}
    return embed

async def send_live_embed(client, stream_url, stream_title, stream_category, stream_category_image=None, started_at=None):
    payload = {
        "content": f"@everyone Je suis en live sur <{stream_url}> !",
        "embeds": [build_embed(stream_url, stream_title, stream_category, stream_category_image, started_at, is_live=True)],
    }
    resp = await client.post(WEBHOOK_URL, params={"wait": "true"}, json=payload)
    if not resp.is_success:
        log(f"Discord send error ({resp.status_code}): {resp.text}")
        resp.raise_for_status()
    message_id = resp.json()["id"]
    log(f"Discord embed successfully sent ({message_id})")
    return message_id

async def edit_live_embed(client, message_id, stream_url, stream_title, stream_category, stream_category_image=None, started_at=None, is_live=True):
    embed = build_embed(stream_url, stream_title, stream_category, stream_category_image, started_at, is_live)
    resp = await client.patch(
        f"{WEBHOOK_URL}/messages/{message_id}",
        json={"embeds": [embed]},
    )
    if resp.status_code == 404:
        log(f"Discord message {message_id} not found (deleted?)")
        return False
    if not resp.is_success:
        log(f"Discord edit error ({resp.status_code}): {resp.text}")
        resp.raise_for_status()
    log(f"Discord embed updated ({'live' if is_live else 'offline'}, {message_id})")
    return True