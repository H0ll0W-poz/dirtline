"""Authenticated Telegram invoices and rewarded-ad callbacks."""

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from urllib.parse import parse_qsl
from urllib.request import Request, urlopen

PACKAGES = {25: 100_000, 50: 220_000, 100: 480_000, 200: 1_300_000}
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
DB_URL = os.getenv("DIRTLINE_DB_URL", "").rstrip("/")
DB_KEY = os.getenv("DIRTLINE_DB_KEY", "")
DB_SECRET = os.getenv("DIRTLINE_DB_SECRET", "")
AD_BLOCK = os.getenv("ADSGRAM_BLOCK_ID", "").strip()
AD_SECRET = os.getenv("ADSGRAM_CALLBACK_KEY", "")
SUPPORT = os.getenv("PAYMENT_SUPPORT_USERNAME", "").strip().lstrip("@")
DB_READY = bool(DB_URL and DB_KEY and DB_SECRET)
STARS_READY = bool(DB_READY and re.fullmatch(r"[A-Za-z0-9_]{5,32}", SUPPORT))
ADS_READY = bool(DB_READY and AD_BLOCK.isascii() and AD_BLOCK.isdigit() and AD_SECRET)


def telegram_identity(init_data):
    if not BOT_TOKEN or not isinstance(init_data, str) or len(init_data) > 16000:
        return None
    try:
        pairs = parse_qsl(init_data, strict_parsing=True)
        data = dict(pairs)
        if len(pairs) != len(data):
            return None
        received = data.pop("hash")
        check = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(received.encode(), expected.encode()):
            return None
        if not -60 <= time.time() - int(data["auth_date"]) <= 86400:
            return None
        user = json.loads(data["user"])
        uid = user["id"]
        return user if type(uid) is int and uid > 0 else None
    except (ValueError, KeyError, TypeError):
        return None


def telegram_account(init_data):
    identity = telegram_identity(init_data)
    return identity["id"] if identity else None


def db(action, uid, **details):
    return db_call("dirtline_wallet", uid, action=action, **details)


def claim_grants(uid, handle):
    if isinstance(handle, str) and re.fullmatch(r"[A-Za-z0-9_]{5,32}", handle):
        db_call("dirtline_claim_grants", uid, handle=handle)


def db_call(function, uid, **details):
    request = Request(
        DB_URL + "/rest/v1/rpc/" + function,
        data=json.dumps(dict(api_secret=DB_SECRET, account=uid, **details)).encode(),
        headers={"apikey": DB_KEY, "Content-Type": "application/json"},
    )
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def invoice_signature(label):
    return hmac.new(BOT_TOKEN.encode(), ("dirtline-stars:" + label).encode(), hashlib.sha256).hexdigest()[:32]


def invoice(telegram, uid, stars):
    label = f"{uid}:{stars}:{secrets.token_hex(12)}"
    title = f"{PACKAGES[stars]:,} монет DIRTLINE".replace(",", " ")
    return telegram("createInvoiceLink", {
        "title": title, "description": "Игровые монеты для покупок в DIRTLINE.",
        "payload": f"{label}:{invoice_signature(label)}", "currency": "XTR",
        "prices": [{"label": title, "amount": stars}],
    })


def payment_details(data, uid):
    try:
        payload = data["invoice_payload"]
        label, signature = payload.rsplit(":", 1)
        owner, stars, nonce = label.split(":")
        stars = int(stars)
        if (int(owner) != uid or stars not in PACKAGES or not re.fullmatch(r"[a-f0-9]{24}", nonce)
                or data["currency"] != "XTR" or data["total_amount"] != stars
                or not hmac.compare_digest(signature.encode(), invoice_signature(label).encode())):
            return None
        return label, stars
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def handle_update(telegram, update):
    check = update.get("pre_checkout_query")
    if check:
        uid = check["from"]["id"]
        details = payment_details(check, uid)
        approved = False
        if details and STARS_READY:
            try:
                db("state", uid)
                approved = True
            except (OSError, ValueError):
                pass
        reply = {"pre_checkout_query_id": check["id"], "ok": approved}
        if not approved:
            reply["error_message"] = "Оплата пока недоступна. Закрой счёт и попробуй позже."
        telegram("answerPreCheckoutQuery", reply)
        return True
    message = update.get("message", {})
    payment = message.get("successful_payment")
    if payment:
        uid = message["from"]["id"]
        details = payment_details(payment, uid)
        if details:
            label, stars = details
            db("payment", uid, invoice_id=label, charge_id=payment["telegram_payment_charge_id"],
               star_amount=stars, coin_amount=PACKAGES[stars])
        return True
    command = message.get("text", "").split()
    if command and command[0].lower().split("@", 1)[0] in {"/paysupport", "/terms"}:
        text = ("Монеты DIRTLINE используются внутри игры. Обратный обмен на деньги или Stars недоступен. "
                "За помощью с покупкой, начислением или возвратом напиши ")
        text += f"@{SUPPORT}." if STARS_READY else "в поддержку после запуска покупок."
        telegram("sendMessage", {"chat_id": message["chat"]["id"], "text": text})
        return True
    return False
