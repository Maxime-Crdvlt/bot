import asyncio
import json
import os
from datetime import datetime
import httpx
import websockets
from dotenv import load_dotenv
from log import log
from discord import send_live_notification

# Charge les variables depuis le fichier .env
load_dotenv()
CLIENT_ID = os.getenv("TWITCH_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("TWITCH_CLIENT_SECRET", "").strip()
REFRESH_TOKEN = os.getenv("TWITCH_REFRESH_TOKEN", "").strip()
if not all([CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
    raise SystemExit("Erreur : une variable Twitch manque dans le .env")

EVENTSUB_WS_URL = "wss://eventsub.wss.twitch.tv/ws"
KEEPALIVE_TIMEOUT = 15
KEEPALIVE_MARGIN = 5
HTTP_TIMEOUT = 10.0

async def get_auth(client):
    # 1. Échanger le refresh_token contre un access_token
    token_resp = await client.post(
        "https://id.twitch.tv/oauth2/token",
        data={
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "grant_type": "refresh_token",
            "refresh_token": REFRESH_TOKEN,
        },
    )
    if not token_resp.is_success:
        log(f"Erreur token ({token_resp.status_code}) : {token_resp.text}")
        token_resp.raise_for_status()
    access_token = token_resp.json()["access_token"]
    headers = {
        "Client-Id": CLIENT_ID,
        "Authorization": f"Bearer {access_token}",
    }
    # 2. Récupérer l'ID numérique de ta chaîne (sans paramètre = le compte du token)
    user_resp = await client.get("https://api.twitch.tv/helix/users", headers=headers)
    if not user_resp.is_success:
        log(f"Erreur users ({user_resp.status_code}) : {user_resp.text}")
        user_resp.raise_for_status()
    broadcaster_id = user_resp.json()["data"][0]["id"]
    return headers, broadcaster_id


async def subscribe_stream_online(client, headers, session_id, broadcaster_id):
    resp = await client.post(
        "https://api.twitch.tv/helix/eventsub/subscriptions",
        headers=headers,
        json={
            "type": "stream.online",
            "version": "1",
            "condition": {"broadcaster_user_id": broadcaster_id},
            "transport": {
                "method": "websocket",
                "session_id": session_id,
            },
        },
    )
    if not resp.is_success:
        log(f"Erreur abonnement ({resp.status_code}) : {resp.text}")
        resp.raise_for_status()
    log(f"Abonné à stream.online (statut {resp.status_code})")

async def get_stream_info(client, headers, broadcaster_id):
    stream = None
    for essai in range(3):
        resp = await client.get(
            "https://api.twitch.tv/helix/streams",
            headers=headers,
            params={"user_id": broadcaster_id},
        )
        if not resp.is_success:
            log(f"Erreur streams ({resp.status_code}) : {resp.text}")
            break

        data = resp.json()["data"]
        if data:
            stream = data[0]
            break

        # Petit délai possible entre stream.online et l'apparition dans Helix
        if essai < 2:
            await asyncio.sleep(3)

    if not stream:
        return "En live !", "Aucune catégorie", None

    stream_title = stream["title"] or "En live !"
    stream_category = stream["game_name"] or "Aucune catégorie"
    stream_category_image = None

    if stream.get("game_id"):
        game_resp = await client.get(
            "https://api.twitch.tv/helix/games",
            headers=headers,
            params={"id": stream["game_id"]},
        )
        if not game_resp.is_success:
            log(f"Erreur games ({game_resp.status_code}) : {game_resp.text}")
        else:
            game_data = game_resp.json()["data"]
            if game_data:
                box_art_url = game_data[0]["box_art_url"]
                stream_category_image = (
                    box_art_url.replace("{width}", "285").replace("{height}", "380")
                )

    return stream_title, stream_category, stream_category_image

async def main():
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        while True:
            headers, broadcaster_id = await get_auth(client)
            log(f"ID de chaîne : {broadcaster_id}")

            ws = await websockets.connect(EVENTSUB_WS_URL)
            log("Connecté à Twitch EventSub. En attente de messages...")
            keepalive_timeout = KEEPALIVE_TIMEOUT

            try:
                while True:
                    try:
                        raw_message = await asyncio.wait_for(
                            ws.recv(),
                            timeout=keepalive_timeout + KEEPALIVE_MARGIN,
                        )
                    except asyncio.TimeoutError:
                        log("Keepalive manqué (timeout) -> reconnexion...")
                        break

                    data = json.loads(raw_message)
                    msg_type = data["metadata"]["message_type"]

                    if msg_type == "session_welcome":
                        session_id = data["payload"]["session"]["id"]
                        keepalive_timeout = data["payload"]["session"]["keepalive_timeout_seconds"]
                        log(f"Session id : {session_id} - Timeout : {keepalive_timeout}")
                        await subscribe_stream_online(client, headers, session_id, broadcaster_id)

                    elif msg_type == "notification":
                        if data["metadata"].get("subscription_type") == "stream.online":
                            event = data["payload"]["event"]
                            if event["type"] != "live":
                                continue

                            # Renouvelle l'access_token (utile si le bot tourne depuis plus de 4h)
                            headers, _ = await get_auth(client)
                            stream_title, stream_category, stream_category_image = await get_stream_info(
                                client, headers, broadcaster_id
                            )
                            stream_url = f"https://www.twitch.tv/{event['broadcaster_user_login']}"

                            log(f"Live détecté : {stream_title} ({stream_category})")
                            await send_live_notification(
                                client,
                                stream_url,
                                stream_title,
                                stream_category,
                                stream_category_image,
                                event["started_at"],
                            )

                    elif msg_type == "session_reconnect":
                        reconnect_url = data["payload"]["session"]["reconnect_url"]
                        log("session_reconnect reçu -> ouverture du nouveau tunnel...")
                        new_ws = None
                        try:
                            new_ws = await websockets.connect(reconnect_url)
                            welcome_raw = await asyncio.wait_for(new_ws.recv(), timeout=KEEPALIVE_TIMEOUT)
                            welcome_data = json.loads(welcome_raw)
                            if welcome_data["metadata"]["message_type"] != "session_welcome":
                                raise ValueError(
                                    f"Attendu session_welcome, reçu : {welcome_data['metadata']['message_type']}"
                                )
                        except Exception as err:
                            log(f"Échec du basculement ({err}) -> reconnexion complète...")
                            if new_ws is not None:
                                await new_ws.close()
                            break
                        # On ferme l'ancien tunnel SEULEMENT après le session_welcome du nouveau
                        old_ws = ws
                        ws = new_ws
                        keepalive_timeout = welcome_data["payload"]["session"]["keepalive_timeout_seconds"]
                        await old_ws.close()
                        log(f"Bascule OK -> nouvelle session : {welcome_data['payload']['session']['id']}")

                    elif msg_type == "revocation":
                        sub = data["payload"]["subscription"]
                        log(f"Abonnement révoqué : {sub['type']} ({sub['status']}) -> arrêt.")
                        return

            except websockets.ConnectionClosed as err:
                log(f"Connexion fermée par Twitch : {err} -> reconnexion...")
            finally:
                await ws.close()

            await asyncio.sleep(5)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log("Arrêt propre (Ctrl+C).")