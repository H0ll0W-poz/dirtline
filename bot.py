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
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

import market
import race
import wallet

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
                "commands": [{"command": "start", "description": "Открыть игру DIRTLINE"},
                    {"command": "paysupport", "description": "Помощь с покупками"},
                    {"command": "terms", "description": "Условия покупки монет"},],
            })
            telegram("setWebhook", {
                "url": PUBLIC_URL + WEBHOOK_PATH,
                "secret_token": WEBHOOK_SECRET,
                "allowed_updates": ["message", "pre_checkout_query"],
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


OWNER_HANDLE = "ap3ct0bah_3a_ctaht"
start_notice_wake = threading.Event()


def register_start(message, chat_id):
    if not wallet.DB_READY:
        return
    sender = message.get("from", {})
    if sender.get("id") != chat_id or sender.get("is_bot"):
        return
    handle = sender.get("username")
    if not isinstance(handle, str) or not re.fullmatch(r"[A-Za-z0-9_]{5,32}", handle):
        handle = None
    wallet.db_call("dirtline_start_notice", chat_id, action="register",
                   handle=handle, is_owner=bool(handle and handle.lower() == OWNER_HANDLE))
    start_notice_wake.set()


def send_start_notices():
    if not wallet.DB_READY:
        return
    configured.wait()
    while True:
        start_notice_wake.wait(timeout=30)
        start_notice_wake.clear()
        try:
            for _ in range(20):
                notice = wallet.db_call("dirtline_start_notice", None, action="take")
                if not notice:
                    break
                description = f"@{notice['username']}" if notice["username"] else "Без username"
                telegram("sendMessage", {
                    "chat_id": notice["recipient"],
                    "text": f"🏁 Новый игрок в DIRTLINE\n{description}\nTelegram ID: {notice['uid']}",
                })
                wallet.db_call("dirtline_start_notice", notice["uid"], action="sent")
        except (OSError, ValueError, RuntimeError) as error:
            logging.warning("Start notice delayed (%s)", type(error).__name__)


class Handler(BaseHTTPRequestHandler):
    def api_headers(self):
        if self.headers.get("Origin") == GAME_URL.rstrip("/"):
            self.send_header("Access-Control-Allow-Origin", GAME_URL.rstrip("/"))
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Cache-Control", "no-store")

    def do_OPTIONS(self):
        self.send_response(204)
        self.api_headers()
        self.end_headers()

    def respond(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.api_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        uri = urlsplit(self.path)
        if uri.path.startswith("/adsgram/reward/"):
            secret = uri.path.removeprefix("/adsgram/reward/")
            if not wallet.ADS_READY or not hmac.compare_digest(secret.encode(), wallet.AD_SECRET.encode()):
                self.respond(403, {"status": "forbidden"})
                return
            uid = parse_qs(uri.query).get("userid", [""])[0]
            if not re.fullmatch(r"[1-9][0-9]{0,15}", uid):
                self.respond(400, {"status": "invalid account"})
                return
            try:
                wallet.db("ad_confirm", int(uid))
                self.respond(200, {"ok": True})
            except (OSError, ValueError):
                self.respond(503, {"status": "retry"})
            return
        if self.path in {"/", "/health"}:
            self.respond(200, {
                "status": "ok",
                "telegram": "configured" if configured.is_set() else "pending",
                "stars": wallet.STARS_READY,
                "ads": wallet.ADS_READY,
                "race": bool(race.NODE and wallet.DB_READY),
            })
        else:
            self.respond(404, {"status": "not found"})

    def do_HEAD(self):
        self.respond(200 if self.path in {"/", "/health"} else 404, {})

    def do_POST(self):
        if self.path.startswith("/api/wallet/"):
            self.receive_wallet_request()
            return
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
        if not isinstance(update, dict):
            self.respond(400, {"status": "invalid update"})
            return
        try:
            if not wallet.handle_update(telegram, update):
                reply = start_message(update)
                if reply is not None:
                    register_start(update["message"], reply["chat_id"])
                    telegram("sendMessage", reply)
        except (OSError, ValueError, RuntimeError) as error:
            logging.warning("Telegram update failed (%s)", type(error).__name__)
            self.respond(502, {"status": "retry"})
            return
        self.respond(200, {"ok": True})

    def receive_wallet_request(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 48000:
                raise ValueError
            self.connection.settimeout(8)
            request = json.loads(self.rfile.read(length))
            if not isinstance(request, dict):
                raise ValueError
        except (ValueError, OSError):
            self.respond(400, {"error": "Некорректный запрос."})
            return
        account = wallet.telegram_identity(request.get("initData"))
        if account is None:
            self.respond(401, {"error": "Открой игру заново из Telegram."})
            return
        uid = account["id"]
        action = self.path.removeprefix("/api/wallet/")
        try:
            if action.startswith("market/") and wallet.DB_READY:
                try:
                    result = market.request(action.removeprefix("market/"), account, request)
                except (ValueError, TypeError):
                    self.respond(400, {"error": "Некорректный запрос рынка."})
                    return
                self.respond(409 if "error" in result else 200, result)
            elif action.startswith("race/") and wallet.DB_READY:
                try:
                    result = race.request(action.removeprefix("race/"), uid, request)
                except ValueError:
                    self.respond(400, {"error": "Некорректная запись заезда."})
                    return
                self.respond(409 if "error" in result else 200, result)
            elif action == "state" and wallet.DB_READY:
                wallet.claim_grants(uid, account.get("username"))
                state = wallet.db("state", uid)
                self.respond(200, {**state, "uid": str(uid), "stars": wallet.STARS_READY,
                                   "adBlock": wallet.AD_BLOCK if wallet.ADS_READY else ""})
            elif action == "invoice" and wallet.STARS_READY:
                stars = request.get("stars")
                if type(stars) is not int or stars not in wallet.PACKAGES:
                    self.respond(400, {"error": "Неизвестный пакет."})
                    return
                wallet.db("state", uid)
                self.respond(200, {"link": wallet.invoice(telegram, uid, stars)})
            elif action in {"ad_start", "ad_cancel"} and wallet.ADS_READY:
                self.respond(200, wallet.db(action, uid))
            else:
                self.respond(503, {"error": "Этот способ пополнения пока недоступен."})
        except (OSError, ValueError, RuntimeError) as error:
            logging.warning("Wallet request failed (%s)", type(error).__name__)
            self.respond(503, {"error": "Сервис недоступен. Попробуй позже."})

    def log_message(self, format, *args):
        # Do not log request URLs or incoming Telegram data.
        pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "10000"))), Handler) as server:
        threading.Thread(target=configure_bot, daemon=True).start()
        threading.Thread(target=send_start_notices, daemon=True).start()
        server.serve_forever()
