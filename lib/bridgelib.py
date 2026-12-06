"""Shared helpers: safe .env loader, HTTP client, redaction. Stdlib only."""
import json
import os
import re
import sys
import time
import random
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_env(path=None):
    """Parse KEY=VALUE lines. Never executes content. Existing env vars win."""
    path = path or os.environ.get("BRIDGE_ENV_FILE") or os.path.join(ROOT, ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            if re.fullmatch(r"[A-Z_][A-Z0-9_]*", k):
                os.environ.setdefault(k, v)


_SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-~+/=]{8,}"),
    re.compile(r"(?i)(token|password|secret|api[_-]?key)\s*[=:]\s*\S{6,}"),
    re.compile(r"\b(ghp|gho|github_pat|xox[abp])_[A-Za-z0-9_]{10,}"),
]


def redact(text):
    if not isinstance(text, str):
        return text
    for p in _SECRET_PATTERNS:
        text = p.sub("[REDACTED]", text)
    return text


def log(*parts):
    """Logs always to stderr (stdout is reserved for MCP protocol)."""
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), *[redact(str(p)) for p in parts], file=sys.stderr, flush=True)


class BridgeError(Exception):
    def __init__(self, status, code, message, body=None):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body


def tailnet_proxy(url):
    """Muse VM: tailnet (100.64.0.0/10) is reachable only via the runtime proxy on port 3130
    (same host/credentials as HTTPS_PROXY). Derived at runtime, never written to disk.
    Returns None for non-tailnet hosts or when no runtime proxy exists (direct connection)."""
    import ipaddress
    from urllib.parse import urlsplit, urlunsplit
    try:
        if ipaddress.ip_address(urlsplit(url).hostname or "") not in ipaddress.ip_network("100.64.0.0/10"):
            return None
    except ValueError:
        return None
    base = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    if not base:
        return None
    p = urlsplit(base)
    netloc = p.netloc.rsplit(":", 1)[0] if p.port else p.netloc
    return urlunsplit((p.scheme, f"{netloc}:{os.environ.get('BRIDGE_TAILNET_PROXY_PORT', '3130')}", "", "", ""))


class BridgeClient:
    def __init__(self, url=None, token=None, timeout=None, component=None):
        self.url = (url or os.environ.get("MUSE_BRIDGE_URL", "http://127.0.0.1:8765")).rstrip("/")
        self.token = token if token is not None else os.environ.get("BRIDGE_TOKEN", "")
        self.timeout = float(timeout or os.environ.get("BRIDGE_HTTP_TIMEOUT", "10"))
        self.component = component
        proxy = os.environ.get("BRIDGE_HTTP_PROXY") or tailnet_proxy(self.url)
        handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})]
        self.opener = urllib.request.build_opener(*handlers)

    def request(self, method, path, body=None, raw=None, headers=None):
        h = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if self.component:
            h["X-Component"] = self.component
        data = None
        if raw is not None:
            data = raw
            h["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                payload = r.read()
                ctype = r.headers.get("Content-Type", "")
                if ctype.startswith("application/json"):
                    return json.loads(payload or b"null")
                return payload
        except urllib.error.HTTPError as e:
            raw_body = e.read()
            e.close()
            try:
                j = json.loads(raw_body)
                err = j.get("error", {})
                raise BridgeError(e.code, err.get("code", "http_error"), err.get("message", ""), j) from None
            except (ValueError, AttributeError):
                raise BridgeError(e.code, "http_error", raw_body[:200].decode("utf-8", "replace")) from None

    def retrying(self, fn, attempts=5, cap=120):
        """Retry only on transport errors / 429 / 503. Caller must ensure the op is idempotent."""
        delay = 1.0
        for i in range(attempts):
            try:
                return fn()
            except BridgeError as e:
                if e.status not in (429, 503) or i == attempts - 1:
                    raise
            except (urllib.error.URLError, OSError, TimeoutError):
                if i == attempts - 1:
                    raise
            time.sleep(min(cap, delay) * (0.5 + random.random()))
            delay *= 2
