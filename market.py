"""Authenticated entry points for the transactional motorcycle market."""

import uuid

import wallet

ACTIONS = {"state", "store", "garage", "list", "cancel", "buy", "ack", "map", "import_legacy"}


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
    if action in {"garage", "store", "map"}:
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
    legacy = {}
    if action == "import_legacy":
        coins, models = body.get("coins"), body.get("models")
        if (type(coins) is not int or not 0 <= coins <= 9007199254740991
                or not isinstance(models,list) or len(models)>32
                or any(not isinstance(model,str) or len(model)>64 for model in models)):
            raise ValueError("Invalid legacy save")
        legacy = {"legacy_coins":coins,"legacy_models":models}
    modes = {"low", "high", "date"}
    sort = filters.get("sort")
    handle = account.get("username")
    nickname = "@" + handle if isinstance(handle, str) and handle else account.get("first_name") or "Игрок"
    return wallet.db_call("dirtline_market", account["id"], action=action, nickname=nickname,
                          filters={"mine": filters.get("mine") is True, "models":ids,
                                   "sort":sort if isinstance(sort, str) and sort in modes else "date", **legacy}, **args)
