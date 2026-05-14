"""
Discord Bridge Bot — bot.py
============================
Runs a tiny Flask API that your HTML app talks to.
The bot reads messages from Discord and forwards them to the API.
The API also accepts messages FROM your HTML app and sends them to Discord.

SETUP:
  pip install discord.py flask flask-cors requests

ENVIRONMENT VARIABLES (set these, don't hardcode):
  DISCORD_TOKEN   — your bot token
  DISCORD_CHANNEL — the channel ID (integer)
  WEBHOOK_URL     — your Discord webhook URL
  SECRET_KEY      — any random string (shared with your HTML app for auth)
  PORT            — port to run on (default 5000)

DEPLOY FOR FREE:
  - Railway.app  → connect GitHub repo, add env vars, done
  - Render.com   → free tier, same process
  - Fly.io       → `fly launch` then `fly deploy`
  - Replit       → paste code, set secrets, click Run
"""

import os
import asyncio
import threading
import time
from collections import deque
from datetime import datetime

import discord
from flask import Flask, jsonify, request
from flask_cors import CORS
import requests

# ── Config (from environment variables) ──────────────────────────
TOKEN      = os.environ.get("DISCORD_TOKEN", "")
CHANNEL_ID = int(os.environ.get("DISCORD_CHANNEL", "0"))
WEBHOOK    = os.environ.get("WEBHOOK_URL", "")
SECRET     = os.environ.get("SECRET_KEY", "changeme123")  # shared with HTML app
PORT       = int(os.environ.get("PORT", 5000))

# ── In-memory message store (last 100 messages) ──────────────────
message_store = deque(maxlen=100)
store_lock = threading.Lock()

# ── Flask app ────────────────────────────────────────────────────
app = Flask(__name__)
CORS(app, origins="*")  # Allow your HTML app to call this API


def check_secret(req):
    """Simple shared-secret auth. HTML app sends this in the X-Secret header."""
    return req.headers.get("X-Secret") == SECRET


@app.route("/messages", methods=["GET"])
def get_messages():
    """Return all buffered messages as JSON."""
    if not check_secret(request):
        return jsonify({"error": "Unauthorized"}), 401

    after = request.args.get("after")  # optional: only return messages after this ID

    with store_lock:
        msgs = list(message_store)

    if after:
        try:
            msgs = [m for m in msgs if m["id"] > after]
        except Exception:
            pass

    return jsonify(msgs)


@app.route("/send", methods=["POST"])
def send_message():
    """
    Receive a message from the HTML app and forward it to Discord via webhook.
    Body: { "content": "...", "username": "...", "avatar_url": "..." }
    """
    if not check_secret(request):
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    content = str(data.get("content", "")).strip()[:2000]
    username = str(data.get("username", "Bridge User"))[:80]
    avatar_url = data.get("avatar_url", "")

    if not content:
        return jsonify({"error": "Empty message"}), 400

    if not WEBHOOK:
        return jsonify({"error": "Webhook not configured"}), 503

    payload = {
        "content": content,
        "username": f"{username} (web)",
        "allowed_mentions": {"parse": []},
    }
    if avatar_url:
        payload["avatar_url"] = avatar_url

    try:
        r = requests.post(WEBHOOK, json=payload, timeout=5)
        if r.status_code in (200, 204):
            return jsonify({"ok": True})
        return jsonify({"error": f"Discord error {r.status_code}"}), 502
    except Exception as e:
        return jsonify({"error": str(e)}), 503


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "messages": len(message_store)})


# ── Discord bot ───────────────────────────────────────────────────
intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)


def format_message(msg: discord.Message) -> dict:
    """Convert a discord.Message to the dict format we store/return."""
    avatar = None
    if msg.author.avatar:
        avatar = str(msg.author.avatar.url)

    return {
        "id": str(msg.id),
        "author": msg.author.name,
        "displayName": msg.author.display_name,
        "content": msg.content or "[attachment/embed]",
        "avatar": avatar or "",
        "isBot": msg.author.bot,
        "fromDiscord": True,
        "timestamp": msg.created_at.isoformat(),
    }


@client.event
async def on_ready():
    print(f"[Bot] Logged in as {client.user}")

    # Fetch the last 20 messages on startup so the chat isn't empty
    channel = client.get_channel(CHANNEL_ID)
    if channel:
        try:
            async for msg in channel.history(limit=20, oldest_first=False):
                with store_lock:
                    message_store.appendleft(format_message(msg))
            print(f"[Bot] Loaded {len(message_store)} historical messages")
        except Exception as e:
            print(f"[Bot] Could not load history: {e}")


@client.event
async def on_message(msg: discord.Message):
    """Every new Discord message gets added to the store."""
    if msg.channel.id != CHANNEL_ID:
        return
    # Skip our own webhook messages (avoid echo loop)
    if msg.webhook_id:
        return

    with store_lock:
        message_store.append(format_message(msg))
    print(f"[Bot] New message from {msg.author}: {msg.content[:60]}")


def run_flask():
    """Run Flask in a background thread."""
    app.run(host="0.0.0.0", port=PORT, use_reloader=False)


def run_bot():
    """Run the Discord bot (blocking, runs in main thread's event loop)."""
    if not TOKEN:
        print("[Bot] WARNING: No DISCORD_TOKEN set. Bot won't connect.")
        return
    client.run(TOKEN)


if __name__ == "__main__":
    # Start Flask in a daemon thread
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()
    print(f"[Flask] Running on port {PORT}")

    # Run bot in main thread (it has its own event loop)
    run_bot()
