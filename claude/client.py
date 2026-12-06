"""CLI: python claude/client.py delegate|result|list|health|download ..."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mcp_server import call_tool, load_env  # noqa: E402


def main():
    load_env()
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    d = sp.add_parser("delegate")
    d.add_argument("title")
    d.add_argument("objective")
    d.add_argument("--context", default="")
    d.add_argument("--criteria", default="")
    d.add_argument("--priority", default="normal")
    d.add_argument("--project", default="sandbox")
    d.add_argument("--idempotency-key")
    r = sp.add_parser("result")
    r.add_argument("task_id")
    s = sp.add_parser("status")
    s.add_argument("task_id")
    ls = sp.add_parser("list")
    ls.add_argument("--status")
    sp.add_parser("health")
    dl = sp.add_parser("download")
    dl.add_argument("task_id")
    dl.add_argument("artifact_id")
    a = ap.parse_args()
    if a.cmd == "delegate":
        args = {"title": a.title, "objective": a.objective, "context": a.context, "acceptance_criteria": a.criteria,
                "priority": a.priority, "project_id": a.project}
        if a.idempotency_key:
            args["idempotency_key"] = a.idempotency_key
        out = call_tool("delegate_to_muse", args)
    elif a.cmd == "result":
        out = call_tool("get_muse_result", {"task_id": a.task_id})
    elif a.cmd == "status":
        out = call_tool("get_muse_task_status", {"task_id": a.task_id})
    elif a.cmd == "list":
        out = call_tool("list_muse_tasks", {"status": a.status} if a.status else {})
    elif a.cmd == "download":
        out = call_tool("download_muse_artifact", {"task_id": a.task_id, "artifact_id": a.artifact_id})
    else:
        out = call_tool("bridge_health", {})
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
