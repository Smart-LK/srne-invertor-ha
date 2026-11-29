"""Local HA Supervisor Ingress panel. No host port, serial or broker credentials."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from panel import BY_COMMAND, LIMIT_BY_COMMAND

INGRESS_PEER = "172.30.32.2"  # Supervisor; never trust a forwarded IP header
ASSETS = Path(__file__).with_name("web")
ROUTES = {"/": ("index.html", "text/html"), "/panel.js": ("panel.js", "text/javascript"),
          "/panel.css": ("panel.css", "text/css")}
PANEL_COMMANDS = set(BY_COMMAND) | set(LIMIT_BY_COMMAND) | {"clear_faults", "sync_clock"}


class PanelHandler(BaseHTTPRequestHandler):
    timeout = 5

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # navigating away while a status poll is in flight is normal

    def respond(self, status, data, mime="application/json"):
        if mime == "application/json":
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def from_supervisor(self):
        if self.client_address[0] != INGRESS_PEER:
            self.respond(403, {"message": "Deschide panoul prin Home Assistant."})
            return False
        return True

    def do_GET(self):
        if not self.from_supervisor():
            return
        route = urlsplit(self.path).path
        if route == "/api/panel":
            self.respond(200, self.server.bridge.snapshot())
        elif route in ROUTES:
            file, mime = ROUTES[route]
            self.respond(200, (ASSETS / file).read_bytes(), mime)
        else:
            self.respond(404, {"message": "Pagină inexistentă."})

    def do_POST(self):
        if not self.from_supervisor():
            return
        if self.path != "/api/command":
            return self.respond(404, {"message": "Adresă inexistentă."})
        # Only same-origin JS (no CORS), not a form POST or a link/button GET.
        if self.headers.get("X-SRNE-Panel") != "1" or self.headers.get_content_type() != "application/json":
            return self.respond(403, {"message": "Cerere nepermisă."})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 512:
                raise ValueError("Dimensiune mesaj nepermisă.")
            obj = json.loads(self.rfile.read(size))
            if not isinstance(obj, dict) or obj.get("command") not in PANEL_COMMANDS or not isinstance(obj.get("value"), str):
                raise ValueError("Comandă de panou nepermisă.")
            self.server.bridge.submit(obj["command"], obj["value"])
        except (TypeError, ValueError):
            return self.respond(400, {"message": "Opțiune sau valoare nepermisă pentru acest meniu."})
        except RuntimeError as exc:
            return self.respond(409, {"message": str(exc)})
        self.respond(202, {"message": "Comandă în așteptare; urmărește rezultatul recitirii."})

    def log_message(self, *_):
        pass  # avoid logging polling, ingress URLs or user headers


def start_ingress(bridge):
    server = ThreadingHTTPServer(("0.0.0.0", 8099), PanelHandler)
    server.bridge = bridge
    Thread(target=server.serve_forever, name="HA ingress", daemon=True).start()
    return server
