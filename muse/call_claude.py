"""Optional API mode: Muse asks the Anthropic Messages API (no access to the PC workspace).

Key comes only from ANTHROPIC_API_KEY (provisioned from the VM vault `custom.anthropic`).
  python3 muse/call_claude.py "pergunta"     # exit 2 if key missing (BLOCKED, not failure)
"""
import json
import os
import sys
import urllib.request
import urllib.error

MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")


def ask(prompt, max_tokens=1024, timeout=60):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise PermissionError("ANTHROPIC_API_KEY ausente (credencial não provisionada)")
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", method="POST",
                                 data=json.dumps({"model": MODEL, "max_tokens": max_tokens,
                                                  "messages": [{"role": "user", "content": prompt}]}).encode(),
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            j = json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PermissionError(f"API recusou credencial ({e.code})") from None
        if e.code == 429:
            raise RuntimeError("rate limited (429); tente mais tarde") from None
        raise
    return "".join(b.get("text", "") for b in j.get("content", []))


if __name__ == "__main__":
    try:
        print(ask(" ".join(sys.argv[1:]) or "ping"))
    except PermissionError as e:
        print(f"BLOCKED: {e}", file=sys.stderr)
        sys.exit(2)
