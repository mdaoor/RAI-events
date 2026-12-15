import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from rai_events.backends import BackendError
from rai_events.backends.http import BATCH, HttpBackend
from rai_events.envelope import make_event


class Gateway:
    def __init__(self):
        self.received = []
        self.status = 202
        self.headers = []
        gw = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                gw.headers.append(dict(self.headers))
                if gw.status < 300:
                    gw.received.extend(json.loads(body))
                self.send_response(gw.status)
                self.end_headers()
                self.wfile.write(b"{}")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/events"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def gateway():
    g = Gateway()
    yield g
    g.close()


def test_posts_a_cloudevents_batch_with_token(gateway):
    b = HttpBackend(gateway.url, token="tok-1")
    e = make_event("rai.experiment.started", {"experiment_id": "e1"}, source="/t", env="dev")
    b.publish([e, e])
    assert [x["id"] for x in gateway.received] == [e["id"], e["id"]]
    assert gateway.headers[0]["Content-Type"] == BATCH
    assert gateway.headers[0]["Authorization"] == "Bearer tok-1"
    assert b.health().ok


def test_errors_say_whether_to_retry(gateway):
    b = HttpBackend(gateway.url)
    e = make_event("rai.experiment.started", {"experiment_id": "e1"}, source="/t", env="dev")
    gateway.status = 503
    with pytest.raises(BackendError) as exc:
        b.publish([e])
    assert exc.value.retryable
    gateway.status = 403
    with pytest.raises(BackendError) as exc:
        b.publish([e])
    assert not exc.value.retryable


def test_unreachable_gateway_is_retryable():
    b = HttpBackend("http://127.0.0.1:9/v1/events", timeout=0.5)
    with pytest.raises(BackendError) as exc:
        b.publish([{"id": "x"}])
    assert exc.value.retryable
    assert not b.health().ok
