"""Fake Mercado Libre API. The data is MADE UP: it only serves to test the code."""
import json
import threading
import urllib.parse
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeAPI:
    def __init__(self):
        self.day = date(2027, 1, 10)
        self.blocked = set()         # path fragments that respond 403
        self.failures = {}           # fragment -> status codes returned before a normal response
        self.refresh_token = "R0"
        self.valid_tokens = set()
        self.issued = 0
        self.accept_client_credentials = True
        self.requests = []
        self.sellers = lambda product_id, day: 3
        self.price = lambda product_id, day: 100000
        self.visits = lambda day: 10
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass

            def reply(self, status, body):
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                self.reply(*fake.issue_token(dict(urllib.parse.parse_qsl(body))))

            def do_GET(self):
                url = urllib.parse.urlparse(self.path)
                fake.requests.append(url.path)
                self.reply(*fake.get(url.path, dict(urllib.parse.parse_qsl(url.query)),
                                     self.headers.get("Authorization", "")))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def issue_token(self, form):
        grant = form["grant_type"]
        if grant == "refresh_token" and form["refresh_token"] != self.refresh_token:
            return 400, {"error": "invalid_grant"}   # already used
        if grant == "client_credentials" and not self.accept_client_credentials:
            return 400, {"error": "unsupported"}
        self.issued += 1
        token = f"A{self.issued}"
        self.valid_tokens = {token}
        response = {"access_token": token, "expires_in": 10800}
        if grant != "client_credentials":
            self.refresh_token = response["refresh_token"] = f"R{self.issued}"
        return 200, response

    def get(self, path, params, auth):
        if auth.removeprefix("Bearer ") not in self.valid_tokens:
            return 401, {}
        for fragment, statuses in self.failures.items():
            if fragment in path and statuses:
                return statuses.pop(0), {}
        if any(fragment in path for fragment in self.blocked):
            return 403, {}
        parts = path.strip("/").split("/")
        offset = int(params.get("offset", 0))
        if parts[0] == "trends":
            return 200, [{"keyword": k} for k in ("audifonos", "juegos de brocas", "maletas moto")]
        if "domain_discovery" in path:
            return 200, [{"category_id": "MCO1", "category_name": "Herramientas"}]
        if path == "/products/search":
            base = "".join(c for c in params["q"] if c.isalpha())
            return 200, {"results": [{"id": f"MCO{base}{i}", "name": f"{params['q']} {i}"}
                                     for i in range(offset, min(offset + 10, 30))]}
        if parts[0] == "products":
            product_id = parts[1]
            count = self.sellers(product_id, self.day)
            if count == 0:
                return 404, {}
            offers = [{"item_id": f"{product_id}-{s}", "seller_id": s,
                       "price": self.price(product_id, self.day) + s * 1000,
                       "currency_id": "COP", "condition": "new",
                       "official_store_id": 9 if s == 0 else None,
                       "shipping": {"logistic_type": "fulfillment" if s % 2 else "xd_drop_off",
                                    "free_shipping": True}} for s in range(count)]
            offers.append({**offers[0], "item_id": f"{product_id}-used", "seller_id": 999,
                           "condition": "used", "price": 1})
            return 200, {"paging": {"total": len(offers)}, "results": offers[offset:offset + 100]}
        if parts[0] == "items":
            return 200, {"results": [{"date": f"{d}T00:00:00Z", "total": self.visits(d)}
                                     for k in range(int(params["last"]), 0, -1)
                                     if (d := self.day - timedelta(days=k))]}
        return 403, {}
