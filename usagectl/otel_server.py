"""The `usagectl otel serve` receiver: OTLP/HTTP on the loopback interface.

The only module that touches the network stack, and only to listen: it
binds 127.0.0.1 by default, never opens an outgoing connection, and is
imported by `usagectl otel serve` alone (every report runs with networking
modules blocked; tests/test_cli.py checks both). Decoding and storage are in
otel.py.

A web page the user visits can also reach 127.0.0.1, so the receiver takes
only what an OTLP exporter sends: a POST whose Host is this machine (no DNS
rebinding), with Content-Type application/json or application/x-protobuf
(which a page cannot send without a CORS preflight, and no preflight is
answered), at most otel.MAX_BODY bytes as sent and otel.MAX_DECODED once
gunzipped.
"""
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .otel import MAX_BODY, MEDIA_TYPES, BodyTooLarge, append, decode_body, media_type, store_dir

LOOPBACK = ("127.0.0.1", "localhost", "::1")
WILDCARD = ("", "0.0.0.0", "::")


def host_name(header):
    """The host part of a Host header ("[::1]:4318" -> "::1"), lowercased."""
    h = (header or "").strip().lower()
    if h.startswith("["):
        return h[1:].split("]", 1)[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def allowed_hosts(host):
    """Host header values the receiver answers: this machine's loopback names,
    plus the address it was told to listen on when that is a specific one."""
    extra = host_name(host)
    return set(LOOPBACK) | ({extra} if extra not in WILDCARD else set())


def serve(home, host="127.0.0.1", port=4318, env=None, out=None, ready=None):
    """Run the OTLP/HTTP receiver until interrupted."""
    out = out or sys.stderr
    lock = threading.Lock()
    hosts = allowed_hosts(host)

    class Handler(BaseHTTPRequestHandler):
        timeout = 30     # seconds a client may stall mid-request

        def refuse(self, code, message):
            self.close_connection = True
            body = message.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if host_name(self.headers.get("Host")) not in hosts:
                self.refuse(403, "Host must be this machine")
                return
            path = self.path.split("?", 1)[0]
            if not path.rstrip("/").endswith(("/v1/logs", "/v1/traces", "/v1/metrics")):
                self.refuse(404, "not found")
                return
            ctype = media_type(self.headers.get("Content-Type"))
            if ctype not in MEDIA_TYPES:
                self.refuse(415, "Content-Type must be %s" % " or ".join(MEDIA_TYPES))
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self.refuse(400, "bad Content-Length")
                return
            if n > MAX_BODY:
                self.refuse(413, "body over %d bytes" % MAX_BODY)
                return
            try:
                body = self.rfile.read(n) if n > 0 else b""
                recs = decode_body(path, body, ctype, self.headers.get("Content-Encoding"))
            except BodyTooLarge as e:
                self.refuse(413, "body too large: %s" % e)
                return
            except (ValueError, OSError, EOFError) as e:
                self.refuse(400, "bad OTLP request: %s" % e)
                return
            with lock:
                kept = append(home, recs, env)
            if kept:
                out.write("usagectl otel: %d model call%s stored\n" % (kept, "" if kept == 1 else "s"))
                out.flush()
            payload = b"{}" if ctype == "application/json" else b""
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer((host, port), Handler)
    out.write("usagectl otel: receiving OTLP/HTTP on http://%s:%d (logs, traces); storing usage in %s\n"
              % (host, httpd.server_address[1], store_dir(home, env)))
    out.flush()
    if ready is not None:
        ready(httpd)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0
