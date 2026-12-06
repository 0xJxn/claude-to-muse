"""One-command setup for claude-to-muse.

  python setup.py pc       # on the PC that runs Claude Code: tokens, .env, .mcp.json, Muse package
  python setup.py check    # verify bridge reachability with the current .env

Stdlib only. Never prints token values.
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "lib"))
ROLES = ("claude", "muse", "runner", "operator", "observer")
MUSE_FILES = ["lib/bridgelib.py", "muse/poll_remote.py", "muse/sync_results.py", "muse/call_claude.py",
              "muse/muse_worker.md", "muse/MUSE_SETUP.md", "muse/install.sh", "systemd/muse-poller.service",
              "systemd/muse-poller-system.service", "config/env.example", "docs/API.md",
              "tests/helpers.py", "tests/test_sync.py", "tests/test_proxy.py"]


def tailscale_ip():
    exe = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
    try:
        out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=10).stdout.strip()
        return out if re.fullmatch(r"100\.\d+\.\d+\.\d+", out) else None
    except OSError:
        return None


def write_private(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if os.name == "nt":
        subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", f"{os.environ.get('USERNAME')}:F"], capture_output=True)
    else:
        os.chmod(path, 0o600)


def read_env(path):
    env = {}
    if os.path.isfile(path):
        for line in open(path, encoding="utf-8-sig"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                env[k] = v
    return env


def pc():
    env_path = os.path.join(ROOT, ".env")
    env = read_env(env_path)
    for r in ROLES:  # keep existing tokens (re-running setup must not break the Muse)
        if not env.get(f"BRIDGE_TOKEN_{r.upper()}"):
            env[f"BRIDGE_TOKEN_{r.upper()}"] = secrets.token_urlsafe(32)
    ip = tailscale_ip()
    hosts = "127.0.0.1" + (f",{ip}" if ip else "")
    env.update({"MUSE_BRIDGE_URL": "http://127.0.0.1:8765", "BRIDGE_BIND_HOST": hosts, "BRIDGE_PORT": "8765",
                "CLAUDE_RUNNER_ENABLED": env.get("CLAUDE_RUNNER_ENABLED", "false"), "DASHBOARD_PORT": "8766"})
    write_private(env_path, "".join(f"{k}={v}\n" for k, v in env.items()))
    mcp_path = os.path.join(ROOT, ".mcp.json")
    mcp = json.load(open(mcp_path)) if os.path.isfile(mcp_path) else {"mcpServers": {}}
    mcp["mcpServers"]["claude-muse"] = {"type": "stdio", "command": sys.executable.replace("\\", "/"),
                                        "args": [os.path.join(ROOT, "claude", "mcp_server.py").replace("\\", "/")]}
    json.dump(mcp, open(mcp_path, "w"), indent=2)
    out = os.path.join(ROOT, "dist")
    os.makedirs(os.path.join(out, "secret"), exist_ok=True)
    with zipfile.ZipFile(os.path.join(out, "muse-package.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for f in MUSE_FILES:
            z.writestr(f, open(os.path.join(ROOT, f), "rb").read().replace(b"\r\n", b"\n"))
    url = f"http://{ip}:8765" if ip else "http://<PC_TAILSCALE_IP>:8765"
    write_private(os.path.join(out, "secret", "muse.env"),
                  f"MUSE_BRIDGE_URL={url}\nBRIDGE_TOKEN_MUSE={env['BRIDGE_TOKEN_MUSE']}\nBRIDGE_HTTP_TIMEOUT=30\n"
                  "BRIDGE_POLL_SECONDS=30\nBRIDGE_HEARTBEAT_SECONDS=30\n")
    print("OK: .env, .mcp.json, dist/muse-package.zip, dist/secret/muse.env (contains the Muse token: send privately)")
    print(f"Bridge bind: {hosts}" + ("" if ip else "  (Tailscale not found: local-only until you install/login and re-run)"))
    if ip and os.name == "nt":
        print("Firewall (admin PowerShell), replace <MUSE_IP> with the VM tailnet IP:")
        print(f'  New-NetFirewallRule -DisplayName "claude-to-muse 8765" -Direction Inbound -Protocol TCP -LocalPort 8765 '
              f'-LocalAddress {ip} -RemoteAddress <MUSE_IP> -InterfaceAlias Tailscale -Action Allow')
    print("Next: start.ps1 (Windows) or ./start.sh, then restart Claude Code in this folder to load the MCP server.")


def check():
    from bridgelib import load_env, BridgeClient, BridgeError
    load_env()
    c = BridgeClient(token=os.environ.get("BRIDGE_TOKEN_OBSERVER", ""))
    try:
        print("health:", BridgeClient(c.url, "").request("GET", "/health"))
        print("auth:", "ok" if c.request("GET", "/tasks?limit=1") is not None else "?")
        print("agents:", [(a["component"], a["last_seen"]) for a in c.request("GET", "/agents/status")["agents"]])
    except (BridgeError, OSError) as e:
        print("FAIL:", type(e).__name__, e)
        sys.exit(1)


if __name__ == "__main__":
    {"pc": pc, "check": check}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()
