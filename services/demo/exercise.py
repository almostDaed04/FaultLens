"""Run checkout over loopback HTTP. One disposable deployment per invocation."""

import http.client
import json
import secrets
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import order
import payment
import user


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


ROUTES = {"order": "/checkout", "user": "/lookup", "payment": "/charge"}


class Server(ThreadingHTTPServer):
    daemon_threads = False


@contextmanager
def deployment():
    ports, logs, spans, ledger = {}, [], [], {}
    start = time.perf_counter()
    trace = secrets.token_hex(16)

    def post(service, data, parent="0000000000000001", timeout=2):
        connection = http.client.HTTPConnection("127.0.0.1", ports[service], timeout=timeout)
        try:
            connection.request("POST", ROUTES[service], json.dumps(data), {
                "Content-Type": "application/json",
                "traceparent": f"00-{trace}-{parent}-01",
            })
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            service = self.server.service
            _, trace_id, parent, _ = self.headers["traceparent"].split("-")
            span_id = secrets.token_hex(8)
            began = time.perf_counter()
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))

            def log(event, **fields):
                logs.append(dict(at=now(), service=service, trace_id=trace_id,
                                 span_id=span_id, event=event, **fields))

            def child(target, payload, timeout=1.0):
                return post(target, payload, parent=span_id, timeout=timeout)

            if service == "order":
                status, result = order.checkout(data, child, log)
            elif service == "user":
                status, result = user.lookup(data, log)
            else:
                status, result = payment.charge(data, ledger, log)
            span = dict(id=span_id, trace_id=trace_id, parent_id=parent, service=service,
                        name=f"POST {self.path}", depth=int(service != "order"),
                        offset_ms=round((began - start) * 1000, 2),
                        duration_ms=round((time.perf_counter() - began) * 1000, 2),
                        status="error" if status >= 400 else "ok", http_status=status)
            spans.append(span)
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())
            except (BrokenPipeError, ConnectionResetError):
                log("client_disconnected")
                span["status"] = "error"

    with ExitStack() as stack:
        for service in ("payment", "user", "order"):
            server = stack.enter_context(Server(("127.0.0.1", 0), Handler))
            server.service = service
            ports[service] = server.server_port
            threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
            stack.callback(server.shutdown)
        yield post, logs, spans, trace


def exercise(case):
    data = dict(user="unknown" if case == "denied" else "demo-user",
                key="checkout-42", attempts=2 if case == "retry" else 1,
                delayed=case == "timeout")
    with deployment() as (post, logs, spans, trace):
        status, result = post("order", data)
    created = sum(row["event"] == "payment_created" for row in logs)
    if case == "denied":
        passed = status == 403 and created == 0
    else:
        passed = (status == 200 and created == 1
                  and result.get("charges") == ["ch_1"] * data["attempts"])
    return dict(case=case, passed=passed, http_status=status, response=result,
                trace_id=trace, logs=logs, spans=sorted(spans, key=lambda s: s["offset_ms"]),
                charges_created=created)


if __name__ == "__main__":
    case = sys.argv[1]
    cases = ["normal", "retry", "timeout", "schema", "denied"] if case == "suite" else [case]
    results = [exercise(name) for name in cases]
    print(json.dumps(results))
    sys.exit(0 if all(row["passed"] for row in results) else 1)
