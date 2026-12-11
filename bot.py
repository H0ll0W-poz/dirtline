"""DIRTLINE's Telegram webhook and game launcher."""

import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, urlopen

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
GAME_URL = "https://dirtline.onrender.com/"
PUBLIC_URL = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
WEBHOOK_PATH = "/telegram/webhook"
WEBHOOK_SECRET = hmac.new(
    TOKEN.encode(), b"dirtline-webhook-v1", hashlib.sha256
).hexdigest()
BOT_USERNAME = "dirtline_bot"
PLAY_BUTTON = {"text": "Играть", "web_app": {"url": GAME_URL}}
MAX_UPDATE_BYTES = 256 * 1024
configured = threading.Event()


def telegram(method, payload):
    request = Request(
        f"https://api.telegram.org/bot{TOKEN}/{method}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=8) as response:
        result = json.load(response)
    if not result.get("ok"):
        raise RuntimeError("Telegram rejected the request")
    return result["result"]


def configure_bot():
    if not TOKEN:
        logging.info("Waiting for TELEGRAM_BOT_TOKEN in Render")
        return
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", TOKEN) or not PUBLIC_URL.startswith("https://"):
        logging.error("Check TELEGRAM_BOT_TOKEN and RENDER_EXTERNAL_URL")
        return
    while True:
        try:
            bot = telegram("getMe", {})
            if bot["username"].lower() != BOT_USERNAME:
                logging.error("Provide the token for @Dirtline_bot")
                return
            telegram("setChatMenuButton", {
                "menu_button": {"type": "web_app", **PLAY_BUTTON},
            })
            telegram("setMyCommands", {
                "commands": [{"command": "start", "description": "Открыть игру DIRTLINE"}],
            })
            telegram("setWebhook", {
                "url": PUBLIC_URL + WEBHOOK_PATH,
                "secret_token": WEBHOOK_SECRET,
                "allowed_updates": ["message"],
            })
            configured.set()
            logging.info("Telegram menu and webhook configured")
            return
        except (OSError, ValueError, RuntimeError) as error:
            logging.warning("Telegram setup failed (%s); retrying", type(error).__name__)
            time.sleep(30)


def start_message(update):
    if not isinstance(update, dict):
        return None
    message = update.get("message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat")
    text = message.get("text")
    if not isinstance(chat, dict) or chat.get("type") != "private" or not isinstance(text, str):
        return None
    command = text.split(maxsplit=1)
    if not command or command[0].lower() not in {"/start", f"/start@{BOT_USERNAME}"}:
        return None
    if type(chat.get("id")) is not int:
        return None
    return {
        "chat_id": chat["id"],
        "text": "Добро пожаловать в DIRTLINE! Делай вилли и сальто, зарабатывай монеты и собирай мотоциклы.",
        "reply_markup": {"inline_keyboard": [[PLAY_BUTTON]]},
    }


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        if self.path in {"/", "/health"}:
            self.respond(200, {
                "status": "ok",
                "telegram": "configured" if configured.is_set() else "pending",
            })
        else:
            self.respond(404, {"status": "not found"})

    do_HEAD = do_GET

    def do_POST(self):
        if self.path != WEBHOOK_PATH:
            self.respond(404, {"status": "not found"})
            return
        received = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode()
        if not TOKEN or not hmac.compare_digest(received, WEBHOOK_SECRET.encode()):
            self.respond(403, {"status": "forbidden"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_UPDATE_BYTES:
            self.respond(400, {"status": "invalid length"})
            return
        self.connection.settimeout(8)
        try:
            update = json.loads(self.rfile.read(length))
        except (ValueError, OSError):
            self.respond(400, {"status": "invalid update"})
            return
        reply = start_message(update)
        if reply is not None:
            try:
                telegram("sendMessage", reply)
            except (OSError, ValueError, RuntimeError) as error:
                logging.warning("Telegram reply failed (%s)", type(error).__name__)
                self.respond(502, {"status": "retry"})
                return
        self.respond(200, {"ok": True})

    def log_message(self, format, *args):
        # Do not log request URLs or incoming Telegram data.
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "10000"))), Handler) as server:
        threading.Thread(target=configure_bot, daemon=True).start()
        server.serve_forever()
