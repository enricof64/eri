#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""A hostile TCP proxy for the sync chaos suite: it sits between `eri-sync` and a test `eri-files` (both on 127.0.0.1) and,
for a share of the connections, damages the RESPONSE: drops Content-Length, re-frames the body as chunked, cuts the body in
half, answers 200 with an HTML page, closes before any header, or delays. The client speaks one request per connection.

usage: chaos-proxy.py LISTEN_PORT UPSTREAM_PORT [--seed N] [--rate 0.5] [--delay 3] [--port-file F]
Modes can be restricted with --modes a,b,c (default: all). Prints one line per damaged connection to stderr.
"""
import random
import socket
import sys
import threading
import time

MODES = ["no_length", "chunked", "truncate", "html200", "close_early", "delay", "empty200"]


def parse(argv):
    o = {"seed": 1, "rate": 0.5, "delay": 3.0, "modes": MODES, "port-file": None}
    pos = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a.startswith("--"):
            k = a[2:]
            v = argv[i + 1]
            i += 2
            o[k] = v.split(",") if k == "modes" else (float(v) if k in ("rate", "delay") else (int(v) if k == "seed" else v))
        else:
            pos.append(a)
            i += 1
    return pos, o


def pump_up(src, dst):
    try:
        while True:
            b = src.recv(65536)
            if not b:
                break
            dst.sendall(b)
    except OSError:
        pass
    try:
        dst.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def split(resp):
    head, sep, body = resp.partition(b"\r\n\r\n")
    return head, sep, body


def drop_header(head, name):
    lines = head.split(b"\r\n")
    return b"\r\n".join(l for i, l in enumerate(lines) if i == 0 or not l.lower().startswith(name.lower() + b":"))


def damage(mode, resp, rng, delay):
    head, sep, body = split(resp)
    if mode == "no_length":
        return drop_header(head, b"Content-Length") + sep + body
    if mode == "chunked":
        h = drop_header(head, b"Content-Length") + b"\r\nTransfer-Encoding: chunked"
        out = b""
        for i in range(0, len(body), 7):
            c = body[i:i + 7]
            out += b"%x\r\n" % len(c) + c + b"\r\n"
        return h + sep + out + b"0\r\n\r\n"
    if mode == "truncate":
        return head + sep + body[: len(body) // 2]
    if mode == "html200":
        page = b"<html><body>captive portal</body></html>"
        return b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: %d\r\n\r\n" % len(page) + page
    if mode == "empty200":
        return b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}"
    if mode == "close_early":
        return b""
    if mode == "delay":
        time.sleep(delay)
        return resp
    return resp


def serve(conn, upstream_port, o, rng, lock):
    try:
        up = socket.create_connection(("127.0.0.1", upstream_port))
        t = threading.Thread(target=pump_up, args=(conn, up), daemon=True)
        t.start()
        resp = b""
        while True:
            b = up.recv(65536)
            if not b:
                break
            resp += b
        with lock:
            hit = rng.random() < o["rate"]
            mode = rng.choice(o["modes"]) if hit else None
        if mode:
            print(f"chaos-proxy: {mode}", file=sys.stderr, flush=True)
            resp = damage(mode, resp, rng, o["delay"])
        conn.sendall(resp)
    except OSError:
        pass
    finally:
        try:
            conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        conn.close()


def main():
    pos, o = parse(sys.argv[1:])
    rng = random.Random(o["seed"])
    lock = threading.Lock()
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("127.0.0.1", int(pos[0])))
    s.listen(64)
    while True:
        c, _ = s.accept()
        threading.Thread(target=serve, args=(c, int(pos[1]), o, rng, lock), daemon=True).start()


main()
