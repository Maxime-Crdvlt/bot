import asyncio
import json
import os
import httpx
import websockets
from dotenv import load_dotenv
from log import log
from discord import send_live_embed, edit_live_embed

# Charge les variables depuis le fichier .env
load_dotenv()
CLIENT_ID = os.getenv("TWITCH_CLIENT_ID", "").strip()
CLIENT_SECRET = os.getenv("TWITCH_CLIENT_SECRET", "").strip()
REFRESH_TOKEN = os.getenv("TWITCH_REFRESH_TOKEN", "").strip()
if not all([CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
    raise SystemExit("Erreur : une variable Twitch manque dans le .env")

EVENTSUB_WS_URL = "wss://eventsub.wss.twitch.tv/ws"
KEEPALIVE_TIMEOUT = 10
KEEPALIVE_MARGIN = 5
HTTP_TIMEOUT = 10.0

# Retrieve a new valid token - OAUTH
async def get_header(client):
    resp = await client.post(
        "https://id.twitch.tv/oauth2/token",
        data={
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "grant_type": "refresh_token",
            "refresh_token": REFRESH_TOKEN,
        },
    )
    if not resp.is_success:
        log(f"Token error ({resp.status_code}): {resp.text}")
        resp.raise_for_status()
    new_token = resp.json()["access_token"]
    header = {
        "Client-Id": CLIENT_ID,
        "Authorization": f"Bearer {new_token}",
    }
    return header

# Retrieve a user's information - Helix API
async def get_user_information(client, header):
    resp = await client.get("https://api.twitch.tv/helix/users", headers=header)
    if not resp.is_success:
        log(f"Get user error ({resp.status_code}): {resp.text}")
        resp.raise_for_status()
    data = resp.json()["data"]
    if not data:
        raise ValueError("No Twitch users found.")
    return data[0]

# Retrieve information from a stream - Helix API 
async def get_stream_information(client, header, user_id):
    for essai in range(3):
        resp = await client.get("https://api.twitch.tv/helix/streams", headers=header, params={"user_id": user_id})
        if not resp.is_success:
            log(f"Get stream error ({resp.status_code}): {resp.text}")
            resp.raise_for_status()
        else:
            data = resp.json()["data"]
            if data:
                return data[0]
        log(f"No stream data yet - Try {essai + 1}/3")
        if essai < 2:
            await asyncio.sleep(5)
    return None

# Retrieve information from a game - Helix API
async def get_game_information(client, header, game_id):
    if not game_id:
        return None
    resp = await client.get("https://api.twitch.tv/helix/games", headers=header, params={"id": game_id})
    if not resp.is_success:
        log(f"Get game error ({resp.status_code}): {resp.text}")
        resp.raise_for_status()
    data = resp.json()["data"]
    if not data:
        log(f"No Twitch game found for id {game_id}.")
        return None
    return data[0]

# Subscribe to an event - EventSub
async def subscribe_event(client, header, event, condition, session_id, version="1"):
    resp = await client.post(
        "https://api.twitch.tv/helix/eventsub/subscriptions",
        headers=header,
        json={
            "type": event,
            "version": version,
            "condition": condition,
            "transport": {
                "method": "websocket",
                "session_id": session_id,
            },
        },
    )
    if not resp.is_success:
        log(f"Subscribe error ({resp.status_code}): {resp.text}")
        resp.raise_for_status()
    log(f"Subscribed to {event} (status {resp.status_code})")

# Behavior of a notification for the `stream.online` event - HANDLE
async def handle_stream_online(client, header, data, user_id, current_live):
    event = data["payload"]["event"]
    if event["type"] != "live":
        return header, current_live
    
    # Renouvelle l'access_token (utile si le bot tourne depuis plus de 4h)
    header = await get_header(client)

    stream = await get_stream_information(client, header, user_id)
    stream_url = f"https://www.twitch.tv/{event['broadcaster_user_login']}"
    stream_title = "Live en cours !"
    stream_category_id = ""
    stream_category = "Sans catégorie"
    stream_category_image = None
    started_at = event["started_at"]
    if stream:
        stream_title = stream["title"]
        stream_category_id = stream["game_id"]
        stream_category = stream["game_name"] or "Sans catégorie"
        game = await get_game_information(client, header, stream_category_id)
        if game:
            stream_category_image = (
                game["box_art_url"]
                .replace("{width}", "285")
                .replace("{height}", "380")
            )
    
    log(f"Live detected: {stream_title} ({stream_category})")

    message_id = await send_live_embed(
        client,
        stream_url,
        stream_title,
        stream_category,
        stream_category_image,
        started_at,
    )
    current_live = {
        "message_id": message_id,
        "stream_url": stream_url,
        "stream_title": stream_title,
        "stream_category_id": stream_category_id,
        "stream_category": stream_category,
        "stream_category_image": stream_category_image,
        "started_at": started_at,
    }
    return header, current_live

# Behavior of a notification for the `stream.offline` event - HANDLE
async def handle_stream_offline(client, current_live):
    if current_live is None:
        return None
    await edit_live_embed(
        client,
        current_live["message_id"],
        current_live["stream_url"],
        current_live["stream_title"],
        current_live["stream_category"],
        current_live["stream_category_image"],
        current_live["started_at"],
        is_live=False,
    )
    return None

# Behavior of a notification for the `channel.update` event - HANDLE
async def handle_channel_update(client, header, data, current_live):
    if current_live is None:
        return header, None

    event = data["payload"]["event"]
    new_title = event["title"]
    new_category_id = event["category_id"]
    new_category = event["category_name"] or "Sans catégorie"
    new_category_image = current_live["stream_category_image"]

    if new_category_id != current_live["stream_category_id"]:
        header = await get_header(client)
        game = await get_game_information(client, header, new_category_id)
        if game:
            new_category_image = (
                game["box_art_url"]
                .replace("{width}", "285")
                .replace("{height}", "380")
            )
        else: 
            new_category_image = None

    ok = await edit_live_embed(
        client,
        current_live["message_id"],
        current_live["stream_url"],
        new_title,
        new_category,
        new_category_image,
        current_live["started_at"],
        is_live=True,
    )
    if not ok:
        return header, None

    current_live.update({
        "stream_title": new_title,
        "stream_category": new_category,
        "stream_category_id": new_category_id,
        "stream_category_image": new_category_image,
    })
    return header, current_live

async def main():
    current_live = None
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        while True:
            header = await get_header(client)
            user = await get_user_information(client, header)
            user_id = user["id"]

            ws = await websockets.connect(EVENTSUB_WS_URL)
            log(f"==============================================================================")
            log(f"WebSockets - Successful connection to Twitch EventSub. Waiting for messages...")
            log(f"==============================================================================")
            keepalive_timeout = KEEPALIVE_TIMEOUT

            try:
                while True:
                    try:
                        raw_message = await asyncio.wait_for(
                            ws.recv(),
                            timeout=keepalive_timeout + KEEPALIVE_MARGIN,
                        )
                    except asyncio.TimeoutError:
                        log("Keepalive failed (timeout) -> reconnecting...")
                        break

                    data = json.loads(raw_message)
                    msg_type = data["metadata"]["message_type"]

                    if msg_type == "session_welcome":
                        session_id = data["payload"]["session"]["id"]
                        keepalive_timeout = data["payload"]["session"]["keepalive_timeout_seconds"]
                        log(f"Session id : {session_id} - Timeout : {keepalive_timeout}")
                        await subscribe_event(client, header, "stream.online", {"broadcaster_user_id": user_id}, session_id)
                        await subscribe_event(client, header, "stream.offline", {"broadcaster_user_id": user_id}, session_id)
                        await subscribe_event(client, header, "channel.update", {"broadcaster_user_id": user_id}, session_id, version="2")

                    elif msg_type == "notification":
                        sub_type = data["metadata"].get("subscription_type")
                        if sub_type == "stream.online":
                            header, current_live = await handle_stream_online(client, header, data, user_id, current_live)
                        elif sub_type == "stream.offline":
                            current_live = await handle_stream_offline(client, current_live)
                        elif sub_type == "channel.update":
                            header, current_live = await handle_channel_update(client, header, data, current_live)

                    elif msg_type == "session_reconnect":
                        reconnect_url = data["payload"]["session"]["reconnect_url"]
                        log("session_reconnect received -> opening of the new tunnel...")
                        new_ws = None
                        try:
                            new_ws = await websockets.connect(reconnect_url)
                            welcome_raw = await asyncio.wait_for(new_ws.recv(), timeout=KEEPALIVE_TIMEOUT)
                            welcome_data = json.loads(welcome_raw)
                            if welcome_data["metadata"]["message_type"] != "session_welcome":
                                raise ValueError(
                                    f"Expected: session_welcome, received: {welcome_data['metadata']['message_type']}"
                                )
                        except Exception as err:
                            log(f"Failed switchover ({err}) -> full reconnection...")
                            if new_ws is not None:
                                await new_ws.close()
                            break
                        old_ws = ws
                        ws = new_ws
                        keepalive_timeout = welcome_data["payload"]["session"]["keepalive_timeout_seconds"]
                        await old_ws.close()
                        log(f"Successful switchover -> new session : {welcome_data['payload']['session']['id']}")

                    elif msg_type == "revocation":
                        sub = data["payload"]["subscription"]
                        log(f"Subscription Revoked : {sub['type']} ({sub['status']}) -> stop.")
                        return

            except websockets.ConnectionClosed as err:
                log(f"Session ended by Twitch : {err} -> reconnection...")
            finally:
                await ws.close()
            await asyncio.sleep(5)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log("Clean stop (Ctrl+C).")