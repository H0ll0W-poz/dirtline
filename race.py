"""Authenticated fixed-step replay and database settlement."""

import json
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path

import wallet

BIKES = {
    "kayo-tt125", "kayo-k1", "progasi-super-max-300-pro", "yamaha-yz85", "yamaha-yz125",
    "yamaha-yz450f", "kawasaki-kx85", "kawasaki-kx112", "kawasaki-kx250f", "yamaha-yz250f",
    "kawasaki-kx450f", "honda-cr85r", "honda-crf250r", "honda-crf450r",
    "yamaha-yz450f-monster-energy-edition", "fantic-xxf-450",
}
ROOT = Path(__file__).resolve().parent
NODE = shutil.which("node")
REPLAY_SLOTS = threading.BoundedSemaphore(2)


def request(action, uid, body):
    if action == "stats":
        return wallet.db_call("dirtline_race", uid, action="stats")
    if action == "start":
        bike = body.get("bike")
        if not isinstance(bike, str) or bike not in BIKES:
            raise ValueError("Invalid bike")
        raw_instance = body.get("instance")
        instance = str(uuid.UUID(raw_instance)) if isinstance(raw_instance,str) else None
        return wallet.db_call("dirtline_market",uid,action="ride",request_id=str(uuid.uuid4()),
                              subject=bike,instance=instance)
    if action != "submit":
        raise ValueError("Invalid action")
    session = body.get("session")
    sequence = body.get("sequence")
    data = body.get("inputs")
    close = body.get("close", False)
    if (not isinstance(session, str) or not re.fullmatch(r"[a-f0-9-]{36}", session)
            or type(sequence) is not int or sequence < 0 or not isinstance(data, list)
            or len(data)>2500 or type(close) is not bool):
        raise ValueError("Invalid replay")
    if any(not isinstance(item, list) or len(item)!=2 or type(item[0]) is not int
           or type(item[1]) is not int or not 0<=item[0]<=7 or not 1<=item[1]<=255 for item in data):
        raise ValueError("Invalid controls")
    frames = sum(item[1] for item in data)
    if frames>7200 or (frames==0 and not close):
        raise ValueError("Invalid duration")
    last = wallet.db_call("dirtline_race", uid, action="load", session=session)
    if "error" in last:
        return last
    if sequence < last["ticks"] or not last["open"]:
        return wallet.db_call("dirtline_race", uid, action="stats") | {
            "ticks":last["ticks"],"earned":(last["state"] or {}).get("earned",0)}
    if sequence != last["ticks"] or sequence+frames > last["wall"]*60+12:
        return {"error":"timing"}
    if not NODE or not REPLAY_SLOTS.acquire(timeout=0.25):
        raise RuntimeError("Replay worker busy")
    try:
        result = subprocess.run(
            [NODE, str(ROOT / "replay.cjs")],
            input=json.dumps({"bike":last["bike"],"state":last["state"],"inputs":data,"close":close}),
            text=True,capture_output=True,check=True,timeout=5,
        )
    except subprocess.SubprocessError as error:
        raise RuntimeError("Replay unavailable") from error
    finally:
        REPLAY_SLOTS.release()
    snapshot = json.loads(result.stdout)
    return wallet.db_call("dirtline_race",uid,action="commit",session=session,previous=sequence,
                          frames=frames,snapshot=snapshot,finished=close)
