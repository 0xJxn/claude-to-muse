"""Muse outbox -> bridge. Durable, idempotent publication of results and artifacts.

Worker writes queue/outbox/<task_id>.json:
  {"status": "done"|"blocked", "result": "...", "files": ["relative/or/abs/path.md"],
   "error": {"code": "...", "message": "..."}}
This script uploads files (once; uploaded ids are persisted in the outbox file),
posts the result with the original lease, and only after ACK moves it to queue/sent.
  python3 muse/sync_results.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))
from bridgelib import load_env, BridgeError, log  # noqa: E402
from poll_remote import dirs, client, read, write_atomic, lease_path  # noqa: E402


def sync_one(c, d, tid):
    ob = os.path.join(d["outbox"], f"{tid}.json")
    entry = read(ob)
    lease = read(lease_path(d, tid))["lease_token"]
    uploaded = entry.setdefault("_uploaded", {})
    for p in entry.get("files", []):
        if p in uploaded:
            continue
        real = os.path.realpath(p)
        allowed = os.path.realpath(os.environ.get("MUSE_ARTIFACT_ROOT") or os.path.join(d["outbox"], "..", "files"))
        if not real.startswith(allowed + os.sep) or not os.path.isfile(real):
            raise ValueError(f"file outside MUSE_ARTIFACT_ROOT or missing: {p}")
        with open(real, "rb") as f:
            data = f.read()
        from urllib.parse import quote
        rec = c.request("POST", f"/task/{tid}/artifacts?name={quote(os.path.basename(real))}", raw=data,
                        headers={"X-Lease-Token": lease})
        uploaded[p] = rec["id"]
        write_atomic(ob, entry)  # persist progress so retry doesn't re-upload
    body = {"lease_token": lease, "status": entry.get("status", "done"), "result": entry.get("result"),
            "artifacts": list(uploaded.values()), "error": entry.get("error"),
            "result_files": entry.get("files", [])}
    r = c.retrying(lambda: c.request("POST", f"/task/{tid}/result", body))
    os.replace(ob, os.path.join(d["sent"], f"{tid}.json"))
    for k in ("inbox", "doing"):
        src = os.path.join(d[k], f"{tid}.json")
        if os.path.exists(src):
            os.replace(src, os.path.join(d[entry.get("status", "done")], f"{tid}.json"))
    os.remove(lease_path(d, tid))
    return {"task_id": tid, "status": r["task"]["status"], "duplicate": r.get("duplicate", False)}


def sync_all(c=None, d=None):
    c, d = c or client(), d or dirs()
    out = []
    for f in sorted(os.listdir(d["outbox"])):
        if not f.endswith(".json"):
            continue
        tid = f[:-5]
        try:
            out.append(sync_one(c, d, tid))
        except BridgeError as e:
            log("sync failed", tid, e.status, e.code)
            out.append({"task_id": tid, "error": f"{e.status} {e.code}"})
        except (OSError, ValueError) as e:
            log("sync deferred", tid, type(e).__name__, e)
            out.append({"task_id": tid, "error": str(e)})
    return out


if __name__ == "__main__":
    load_env()
    print(json.dumps(sync_all()))
