"""Exercise group.toml with an isolated John process and loopback upstreams."""

import json
import re
import signal
import subprocess
import sys
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

ALIAS = "codex-auto-review"
COMPLETED = b'data: {"type":"response.completed","response":{"status":"completed","output":[]}}\n\n'
calls = []


class Upstream(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        calls.append((self.path, body["model"]))
        limited = self.path == "/flash/v1/responses"
        self.send_response(429 if limited else 200)
        self.send_header("Content-Type", "text/plain" if limited else "text/event-stream")
        self.end_headers()
        self.wfile.write(b"busy" if limited else COMPLETED)


def check(address, model, expected):
    calls.clear()
    body = json.dumps({"model": model, "input": "Local routing test", "stream": True})
    headers = {"Authorization": "Bearer local", "Content-Type": "application/json"}
    client = HTTPConnection(address, timeout=5)
    try:
        client.request("POST", "/v1/responses", body, headers)
        with client.getresponse() as response:
            data = response.read()
            assert response.status == 200 and data == COMPLETED, (response.status, data)
        assert calls == expected, (calls, expected)
    finally:
        client.close()


def run(binary, home, url):
    group = Path(__file__).with_name("group.toml").read_text()
    if group.count("https://api.deepseek.com") != 1:
        raise ValueError("expected the example DeepSeek URL in group.toml")
    base = f"""
listen_addr = "127.0.0.1:0"
admin_api_key = "admin"
client_keys = [{{name="local", key="local"}}]
default_upstreams = ["chat"]
failover_cooldown_secs = 60
[upstreams.chat]
base_url = "{url}/chat"
auth_style = "none"
[upstreams.codex]
base_url = "{url}/backup"
auth_style = "none"
""" + group.replace("https://api.deepseek.com", url + "/flash")
    extra = f"""
[upstreams.pro]
base_url = "{url}/pro"
auth_style = "none"
group = "reviewers"
model_map = {{ "{ALIAS}" = "deepseek-v4-pro" }}
"""
    config = Path(home) / "config.toml"
    config.write_text(base + extra)
    env = {"CONFIG_FILE": str(config), "HOME": home}
    with subprocess.Popen(
        [binary], cwd=home, env=env, stderr=subprocess.PIPE, text=True
    ) as john:
        try:
            start = john.stderr.readline()
            match = re.search(r"listen_addr=(127\.0\.0\.1:\d+) ", start)
            assert match, start
            address = match[1]
            flash = ("/flash/v1/responses", "deepseek-flash")
            pro = ("/pro/v1/responses", "deepseek-v4-pro")
            check(address, ALIAS, [flash, pro])
            check(address, ALIAS, [pro])
            check(address, "main-model", [("/chat/v1/responses", "main-model")])
            config.write_text(base)
            john.send_signal(signal.SIGHUP)
            result = next(line for line in john.stderr if "config reload" in line)
            assert "config reloaded" in result, result
            check(address, ALIAS, [("/backup/v1/responses", ALIAS)])
        finally:
            john.terminate()
            john.wait(timeout=5)


if __name__ == "__main__":
    with TemporaryDirectory() as home, ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            run(Path(sys.argv[1]).resolve(strict=True), home, f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
    print("OK: failover, cooldown, chat routing, group reload")
