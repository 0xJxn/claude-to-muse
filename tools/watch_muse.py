"""Print one line per new event published by the Muse (for background monitoring). Never prints tokens."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))
from bridgelib import load_env, BridgeClient, BridgeError  # noqa: E402

load_env()
c = BridgeClient(token=os.environ["BRIDGE_TOKEN_OBSERVER"])
after = int(sys.argv[1]) if len(sys.argv) > 1 else c.request("GET", "/events?limit=1&after=0").get("latest_sequence") or 0
while True:
    try:
        r = c.request("GET", f"/events?after={after}&limit=200")
        for e in r["events"]:
            if e["actor"] == "muse" and e["type"] != "task.progress" or e["type"] == "task.requested" and e["actor"] == "muse":
                print(f"#{e['sequence']} {e['occurred_at']} muse {e['type']} task={(e['task_id'] or '')[:8]} | {e['summary'][:150]} | {e['body'][:300]}".replace("\n", " "), flush=True)
        after = r["next_after"]
    except (BridgeError, OSError) as e:
        print(f"bridge error: {type(e).__name__}", flush=True)
        time.sleep(60)
    time.sleep(30)
