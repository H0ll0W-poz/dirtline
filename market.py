"""Authenticated entry points for the transactional motorcycle market."""

import uuid

import wallet

ACTIONS = {"state", "store", "garage", "list", "cancel", "buy", "ack"}


def parse_uuid(value):
    if not isinstance(value, str):
        raise ValueError("Invalid id")
    return str(uuid.UUID(value))


def request(action, account, body):
    if action not in ACTIONS:
        raise ValueError("Invalid action")
    args = {}
    if action != "state":
        args["request_id"] = parse_uuid(body.get("requestId"))
    if action in {"list", "buy", "cancel", "ack"}:
        args["instance"] = parse_uuid(body.get("id"))
    if action in {"list", "buy"}:
        price = body.get("price")
        if type(price) is not int or not 1 <= price <= 1_000_000_000:
            raise ValueError("Invalid price")
        args["asking"] = price
    if action in {"garage", "store"}:
        subject = body.get("subject")
        if not isinstance(subject, str) or not 1 <= len(subject) <= 64:
            raise ValueError("Invalid subject")
        args["subject"] = subject
    filters = body.get("filters", {})
    if not isinstance(filters, dict):
        raise ValueError("Invalid filters")
    ids = filters.get("models", "")
    if not isinstance(ids, str) or len(ids) > 1024:
        raise ValueError("Invalid models")
    modes = {"low", "high", "date"}
    sort = filters.get("sort")
    handle = account.get("username")
    nickname = "@" + handle if isinstance(handle, str) and handle else account.get("first_name") or "Игрок"
    return wallet.db_call("dirtline_market", account["id"], action=action, nickname=nickname,
                          filters={"mine": filters.get("mine") is True, "models":ids,
                                   "sort":sort if isinstance(sort, str) and sort in modes else "date"}, **args)
