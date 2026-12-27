"""Small HTTP boundary around Symphony's separate Linux search desktop."""

import base64
import json
from urllib import request

from .local_engine import validate_local_url


class RemoteSearchEnv:
    def __init__(self, url, token, timeout=300):
        self.url = validate_local_url(url).rstrip("/")
        if not token:
            raise ValueError("A nonempty search-service token is required")
        self.token, self.timeout = token, timeout
        # Desktop/model traffic must not accidentally follow an external proxy.
        self.opener = request.build_opener(request.ProxyHandler({}))

    def call(self, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = request.Request(self.url + path, data=data, headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + self.token,
        })
        with self.opener.open(req, timeout=self.timeout) as response:
            return json.load(response)

    @staticmethod
    def decode_obs(data):
        return {"screenshot": base64.b64decode(data["screenshot"], validate=True)}

    def start(self):
        self.call("/start", {})

    def reset(self, task_config):
        self.call("/reset", {"task_config": task_config})

    def _get_obs(self):
        return self.decode_obs(self.call("/observation"))

    def step(self, action, pause):
        data = self.call("/step", {"action": action, "pause": pause})
        return self.decode_obs(data["observation"]), data["reward"], data["done"], data["info"]


def create_server(env, host, port, token, proxy=""):
    """One service owns one Linux desktop; HTTPServer serializes its actions."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import hmac
    import logging

    if not token:
        raise ValueError("Search-service token must not be empty")
    state = {"started": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            logging.getLogger("symphony.search").info(fmt, *args)

        def reply(self, status, payload):
            encoded = json.dumps(payload, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def authorized(self):
            return hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token)

        @staticmethod
        def observation(obs):
            return {"screenshot": base64.b64encode(obs["screenshot"]).decode()}

        def do_GET(self):
            if not self.authorized():
                return self.reply(401, {"error": "Unauthorized"})
            try:
                if self.path == "/health":
                    return self.reply(200, {"platform": "linux", "protocol": 1})
                if self.path == "/observation" and state["started"]:
                    return self.reply(200, self.observation(env._get_obs()))
                return self.reply(404, {"error": "Unknown route or desktop not started"})
            except Exception as exc:
                self.reply(500, {"error": str(exc)})

        def do_POST(self):
            if not self.authorized():
                return self.reply(401, {"error": "Unauthorized"})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size < 0 or size > 2_000_000:
                    return self.reply(413, {"error": "Request too large"})
                data = json.loads(self.rfile.read(size) or b"{}")
                if self.path == "/start":
                    if not state["started"]:
                        env.start()
                        state["started"] = True
                elif self.path == "/reset" and state["started"]:
                    task = data["task_config"]
                    # Upstream sets proxy=True unconditionally, even without a configured proxy.
                    task["proxy"] = bool(proxy)
                    env.reset(task_config=task)
                elif self.path == "/step" and state["started"]:
                    action, pause = data["action"], float(data.get("pause", 5))
                    if not isinstance(action, str) or not 0 <= pause <= 60:
                        raise ValueError("Expected a string action and pause between 0 and 60")
                    obs, reward, done, info = env.step(action, pause)
                    return self.reply(200, dict(observation=self.observation(obs), reward=reward,
                                                done=done, info=info))
                else:
                    return self.reply(404, {"error": "Unknown route or desktop not started"})
                self.reply(200, {"ok": True})
            except Exception as exc:
                self.reply(500, {"error": str(exc)})

    return HTTPServer((host, port), Handler)


def main():
    """Run on the host in a venv containing upstream OSWorld dependencies."""
    import argparse
    from pathlib import Path
    import sys
    import types

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, help="Complete upstream OS-Symphony checkout")
    parser.add_argument("--vm-path", required=True, help="Dedicated Linux OSWorld VM image")
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--proxy", default="")
    args = parser.parse_args()
    token = Path(args.token_file).read_text().strip()
    # This dedicated process uses upstream's desktop_env namespace. Merely
    # prepending sys.path is insufficient: upstream lacks a top-level __init__.py,
    # so Arena's regular package wins when launched from the client directory.
    desktop_path = Path(args.upstream).resolve() / "desktop_env"
    if not (desktop_path / "osworld/desktop_env.py").is_file():
        parser.error(f"Missing upstream Linux environment under {desktop_path}")
    package = types.ModuleType("desktop_env")
    package.__path__ = [str(desktop_path)]
    package.__package__ = "desktop_env"
    sys.modules["desktop_env"] = package
    from desktop_env.osworld.desktop_env import DesktopEnv

    env = DesktopEnv(path_to_vm=args.vm_path, action_space="pyautogui",
                     provider_name="docker", screen_size=(1920, 1080), headless=True,
                     os_type="Ubuntu", require_a11y_tree=False,
                     enable_proxy=bool(args.proxy), proxy=args.proxy)
    server = create_server(env, args.host, args.port, token, args.proxy)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        env.close()


if __name__ == "__main__":
    main()
