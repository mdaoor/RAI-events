"""Send events to the ingest gateway (architecture.md 7) as a CloudEvents batch over HTTP, standard library only.

Options: url (the gateway's events endpoint, for example https://rai.example.internal/v1/events), token (producer
token, sent as a bearer token), timeout seconds. This backend only publishes; consumers read the bus itself.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Iterable, Iterator, Sequence

from . import BackendError, Delivery, Health

BATCH = "application/cloudevents-batch+json"
_RETRY = {408, 425, 429, 500, 502, 503, 504}


class HttpBackend:
    name = "http"

    def __init__(self, url: str, token: str | None = None, timeout: float | str = 5.0) -> None:
        if not url.startswith(("https://", "http://")):
            raise BackendError("http backend needs an http(s) url", retryable=False)
        self.url = url
        self.token = token
        self.timeout = float(timeout)

    def _request(self, method: str, url: str, body: bytes | None = None) -> tuple[int, bytes]:
        headers = {"Content-Type": BATCH, "Accept": "application/json", "User-Agent": "rai-events"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:500].decode("utf-8", "replace")
            raise BackendError(f"gateway answered {exc.code}: {detail}", retryable=exc.code in _RETRY) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise BackendError(f"gateway unreachable: {exc}") from exc

    def publish(self, events: Sequence[dict], key: str | None = None) -> None:
        if not events:
            return
        body = json.dumps(list(events), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._request("POST", self.url, body)

    def subscribe(self, group: str, stages: Iterable[str] | None = None, *, timeout: float = 1.0,
                  max_events: int | None = None) -> Iterator[Delivery]:
        raise BackendError("the http backend only publishes; subscribe on kafka, valkey or file", retryable=False)

    def ack(self, delivery: Delivery) -> None:
        raise BackendError("the http backend only publishes", retryable=False)

    def health(self) -> Health:
        base = self.url.rsplit("/v1/", 1)[0] if "/v1/" in self.url else self.url.rstrip("/")
        try:
            status, _ = self._request("GET", base + "/healthz")
            return Health(status < 400, self.name, {"url": self.url, "status": status})
        except BackendError as exc:
            return Health(False, self.name, {"url": self.url, "error": str(exc)})

    def close(self) -> None:
        pass
