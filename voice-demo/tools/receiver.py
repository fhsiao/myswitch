#!/usr/bin/env python3
"""Receive call audio from FreeSWITCH (mod_audio_stream) and save it.

mod_audio_stream opens one WebSocket per call. It first sends a text message
(set in the dialplan as "uuid=...;from=...;to=...;rate=...") and then the
caller's audio as binary messages: 16-bit little-endian PCM, mono.

Each call becomes recordings/<time>_<caller>_<id>.wav, and calls.log gets one
START and one END line. Only the Python standard library is used (3.9 or newer).

    python3 receiver.py            # listens on 127.0.0.1:8765
"""
import argparse
import array
import base64
import datetime
import hashlib
import math
import os
import re
import socketserver
import struct
import sys
import threading
import wave

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 4 * 1024 * 1024
LOG_LOCK = threading.Lock()


def now():
    return datetime.datetime.now()


class Closed(Exception):
    """The peer closed the connection or broke the protocol."""


class Handler(socketserver.StreamRequestHandler):
    timeout = 60  # seconds without any data before the connection is dropped

    def log(self, line):
        text = "%s %s" % (now().strftime("%Y-%m-%d %H:%M:%S"), line)
        with LOG_LOCK:
            print(text, flush=True)
            with open(self.server.log_path, "a", encoding="utf-8") as f:
                f.write(text + "\n")

    # --- WebSocket ---------------------------------------------------------

    def handshake(self):
        request = self.rfile.readline(4096)
        if not request.startswith(b"GET "):
            return False
        headers = {}
        for _ in range(100):
            line = self.rfile.readline(8192)
            if line in (b"\r\n", b"\n", b""):
                break
            name, _, value = line.partition(b":")
            headers[name.strip().lower()] = value.strip()
        key = headers.get(b"sec-websocket-key")
        if not key:  # a plain HTTP request, used by demo.sh to test the path
            self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 12\r\n"
                             b"Connection: close\r\n\r\nreceiver ok\n")
            return False
        accept = base64.b64encode(hashlib.sha1(key + GUID).digest())
        self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                         b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        return True

    def read(self, n):
        data = self.rfile.read(n)
        if len(data) != n:
            raise Closed("connection dropped")
        return data

    def send(self, opcode, payload=b""):
        # control replies only, so the payload is always under 126 bytes
        self.wfile.write(bytes([0x80 | opcode, len(payload)]) + payload)

    def messages(self):
        """Yield (opcode, payload): 1 is text, 2 is binary."""
        kind, parts, size = None, [], 0
        while True:
            b0, b1 = self.read(2)
            if b0 & 0x70:
                raise Closed("unexpected extension bits")
            fin, opcode, length = b0 & 0x80, b0 & 0x0F, b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self.read(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self.read(8))[0]
            if length > MAX_MESSAGE or size + length > MAX_MESSAGE:
                raise Closed("message too large")
            mask = self.read(4) if b1 & 0x80 else None
            data = self.read(length)
            if mask and length:
                key = int.from_bytes((mask * (length // 4 + 1))[:length], "big")
                data = (int.from_bytes(data, "big") ^ key).to_bytes(length, "big")
            if opcode == 8:
                self.send(8, data[:2])
                return
            if opcode == 9:
                self.send(10, data[:125])
                continue
            if opcode == 10:
                continue
            if opcode:
                kind, parts, size = opcode, [], 0
            parts.append(data)
            size += length
            if fin:
                yield kind, b"".join(parts)
                parts, size = [], 0

    # --- one call ----------------------------------------------------------

    def handle(self):
        if not self.handshake():
            return
        info, out, path = {}, None, None
        rate, total, peak, squares = 16000, 0, 0, 0
        reason = "hangup"
        try:
            for kind, data in self.messages():
                if kind == 1:
                    text = data.decode("utf-8", "replace")
                    info.update(p.split("=", 1) for p in text.split(";") if "=" in p)
                    continue
                if out is None:
                    rate = int(info.get("rate", "16000"))
                    caller = re.sub(r"[^0-9A-Za-z+]", "", info.get("from", "")) or "unknown"
                    call = re.sub(r"[^0-9A-Za-z-]", "", info.get("uuid", "")) or "nouuid"
                    path = os.path.join(self.server.rec_dir, "%s_%s_%s.wav" % (
                        now().strftime("%Y%m%d-%H%M%S"), caller, call[:8]))
                    out = wave.open(path, "wb")
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(rate)
                    self.log("START from=%s to=%s uuid=%s rate=%d" % (
                        caller, info.get("to", "?"), call, rate))
                data = data[:len(data) & ~1]
                out.writeframes(data)
                samples = array.array("h", data)
                if sys.byteorder == "big":
                    samples.byteswap()
                if samples:
                    total += len(samples)
                    peak = max(peak, max(samples), -min(samples))
                    squares += sum(s * s for s in samples)
        except (Closed, OSError, ValueError) as e:
            reason = str(e) or type(e).__name__
        finally:
            if out is not None:
                out.close()
                rms = math.sqrt(squares / total) if total else 0
                self.log("END   from=%s uuid=%s seconds=%.1f peak=%d rms=%d reason=%s file=%s" % (
                    info.get("from", "?"), info.get("uuid", "?"), total / rate, peak, rms,
                    reason.replace(" ", "_"), os.path.relpath(path, self.server.base)))


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="Save call audio streamed by FreeSWITCH")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    server = Server((args.host, args.port), Handler)
    server.base = base
    server.rec_dir = os.path.join(base, "recordings")
    server.log_path = os.path.join(base, "calls.log")
    os.makedirs(server.rec_dir, exist_ok=True)
    print("Listening on ws://%s:%d  (Ctrl-C to stop)" % (args.host, args.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
