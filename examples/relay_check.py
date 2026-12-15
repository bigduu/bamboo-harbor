"""Authenticate an ephemeral endpoint without sending its bearer token."""
import hmac
import http.client
import secrets
import time
from urllib.parse import urlsplit


def verify(settings):
    endpoint = urlsplit(settings["url"])
    if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username
            or endpoint.password or endpoint.query or endpoint.fragment
            or not settings["token"] or not settings["model"]):
        raise SystemExit("Invalid endpoint, credential or model")
    if settings.get("check_relay"):
        # Authenticate the ephemeral relay before sending it a bearer token.
        for attempt in range(5):
            challenge = secrets.token_hex(24)
            expected = hmac.digest(settings["token"].encode(), challenge.encode(), "sha256").hex()
            conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=45)
            try:
                conn.request("POST", endpoint.path.rstrip("/") + "/chat/completions",
                             headers={"X-Relay-Check": challenge})
                response = conn.getresponse()
                proof = response.getheader("X-Relay-Proof", "")
                if response.status == 401 and hmac.compare_digest(proof, expected):
                    print("Relay identity confirmed", flush=True)
                    break
                print("Relay probe HTTP status", response.status, flush=True)
            except (OSError, http.client.HTTPException):
                print("Relay probe connection failed", flush=True)
            finally:
                conn.close()
            time.sleep(min(3 * (attempt + 1), 12))
        else:
            raise SystemExit("Relay unavailable, no inference attempted")


def verified_endpoint(settings):
    """Wait for propagation and keep only independently authenticated relays."""
    from concurrent.futures import ThreadPoolExecutor

    def probe(url):
        endpoint = urlsplit(url)
        if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.username
                or endpoint.password or endpoint.query or endpoint.fragment):
            raise SystemExit("Invalid relay")
        nonce = secrets.token_hex(24)
        expected = hmac.digest(settings["token"].encode(), nonce.encode(), "sha256").hex()
        conn = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, timeout=10)
        try:
            conn.request("POST", endpoint.path.rstrip("/") + "/chat/completions",
                         headers={"X-Relay-Check": nonce})
            response = conn.getresponse()
            return response.status == 401 and hmac.compare_digest(
                response.getheader("X-Relay-Proof", ""), expected)
        except (OSError, http.client.HTTPException) as exc:
            print("Relay check", type(exc).__name__, getattr(exc, "errno", None), flush=True)
            return False
        finally:
            conn.close()

    urls = [settings["url"], *settings.get("alternatives", [])]
    deadline = time.monotonic() + 300
    with ThreadPoolExecutor(max_workers=2) as pool:
        while time.monotonic() < deadline:
            ready = [url for url, ok in zip(urls, pool.map(probe, urls)) if ok]
            if ready:
                print("Relay identity confirmed", len(ready), flush=True)
                return ready
            time.sleep(10)
    raise SystemExit("Relay unavailable, no inference attempted")
