"""Mercado Libre API client: tokens, retries and the resources we use."""
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config

log = logging.getLogger("meli_radar")


class APIError(Exception):
    """Failed response. status=0 means there was no connection."""

    def __init__(self, status: int, resource: str):
        super().__init__(f"HTTP {status} on {resource}")
        self.status = status


class CredentialsError(Exception):
    pass


def _http(url: str, form: dict | None = None, token: str | None = None):
    body = urllib.parse.urlencode(form).encode() if form else None
    request = urllib.request.Request(url, data=body, headers={"Accept": "application/json"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


class Client:
    """Two ways to authenticate:

    1. data/tokens.json ("authorize" command): uses the refresh token, which works
       only once, so the new one is saved BEFORE doing anything else.
    2. If that file does not exist: application credentials, with no user.
    """

    def __init__(self):
        self.client_id = os.environ.get("MELI_CLIENT_ID", "")
        self.client_secret = os.environ.get("MELI_CLIENT_SECRET", "")
        if not self.client_id or not self.client_secret:
            raise CredentialsError("MELI_CLIENT_ID or MELI_CLIENT_SECRET is missing in .env")
        self.token_file = config.DATA_DIR / "tokens.json"
        self.token = None
        self.expires_at = 0.0
        if self.token_file.exists():
            saved = json.loads(self.token_file.read_text())
            self.token, self.expires_at = saved["access_token"], saved["expires_at"]

    # --- authentication ---
    def _request_token(self, **form) -> dict:
        form |= {"client_id": self.client_id, "client_secret": self.client_secret}
        try:
            response = _http(f"{config.API_URL}/oauth/token", form)
        except urllib.error.HTTPError as e:
            e.close()
            # The response body is not logged: it could echo credentials.
            raise CredentialsError(
                f"Mercado Libre rejected the authentication (HTTP {e.code}, {form['grant_type']})"
            ) from None
        except (urllib.error.URLError, OSError):
            raise APIError(0, "/oauth/token") from None
        self.token = response["access_token"]
        self.expires_at = time.time() + response.get("expires_in", 10800) - 300
        return response

    def _save_tokens(self, response: dict) -> None:
        if not response.get("refresh_token"):
            raise CredentialsError("No refresh token received: enable offline_access in the application")
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        temp_file = self.token_file.with_suffix(".tmp")
        fd = os.open(temp_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"access_token": self.token, "expires_at": self.expires_at,
                       "refresh_token": response["refresh_token"]}, f)
        os.replace(temp_file, self.token_file)  # atomic: the file is never half written

    def authorize(self, code: str) -> None:
        self._save_tokens(self._request_token(
            grant_type="authorization_code", code=code,
            redirect_uri=os.environ.get("MELI_REDIRECT_URI", "")))

    def refresh(self) -> None:
        if self.token_file.exists():
            previous = json.loads(self.token_file.read_text())["refresh_token"]
            self._save_tokens(self._request_token(grant_type="refresh_token", refresh_token=previous))
        else:
            self._request_token(grant_type="client_credentials")

    # --- requests ---
    def get(self, resource: str, **params):
        if not self.token or time.time() >= self.expires_at:
            self.refresh()
        url = f"{config.API_URL}{resource}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        refreshed = False
        attempt = 0
        while True:
            time.sleep(config.REQUEST_PAUSE)
            wait = 2 ** (attempt + 1)
            try:
                return _http(url, token=self.token)
            except urllib.error.HTTPError as e:
                e.close()
                if e.code == 401 and not refreshed:
                    refreshed = True
                    self.refresh()
                    continue
                if e.code != 429 and e.code < 500:
                    raise APIError(e.code, resource) from None
                status = e.code
                retry_after = e.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    wait = min(int(retry_after), 60)
            except (urllib.error.URLError, OSError, ValueError):
                status = 0
            attempt += 1
            if attempt >= 4:
                raise APIError(status, resource)
            log.warning("Retry %s of %s (status %s)", attempt, resource, status)
            time.sleep(wait * config.REQUEST_PAUSE * 5)  # 2, 4 and 8 s with the default pause

    def trends(self, category_id: str | None = None) -> list[str]:
        path = f"/trends/{config.SITE}" + (f"/{category_id}" if category_id else "")
        return [t["keyword"] for t in self.get(path)]

    def find_category(self, query: str) -> tuple[str, str] | None:
        found = self.get(f"/sites/{config.SITE}/domain_discovery/search", q=query, limit=1)
        return (found[0]["category_id"], found[0]["category_name"]) if found else None

    def search_products(self, query: str, limit: int) -> list[dict]:
        products, seen = [], set()
        while len(products) < limit:
            page = self.get("/products/search", site_id=config.SITE, status="active",
                            q=query, limit=10, offset=len(products))
            new = [p for p in page.get("results", []) if p["id"] not in seen]
            if not new:
                break
            seen |= {p["id"] for p in new}
            products += new
        return products[:limit]

    def offers(self, product_id: str) -> list[dict]:
        """Listings competing on a product. An empty list means nobody sells it today."""
        offers: dict[str, dict] = {}
        while True:
            params = {"offset": len(offers)} if offers else {}
            try:
                page = self.get(f"/products/{product_id}/items", **params)
            except APIError as e:
                if e.status == 404:
                    break
                raise
            new = {o["item_id"]: o for o in page.get("results", []) if o["item_id"] not in offers}
            offers |= new
            if not new or len(offers) >= page.get("paging", {}).get("total", 0):
                break
        return list(offers.values())

    def visits(self, item_id: str, days: int) -> dict[str, int]:
        response = self.get(f"/items/{item_id}/visits/time_window", last=days, unit="day")
        return {v["date"][:10]: v["total"] for v in response.get("results", [])}
