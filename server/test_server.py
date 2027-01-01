"""Run with python3 server/test_server.py [--large]. Requires loopback TCP."""

import base64
import concurrent.futures
from contextlib import contextmanager
import errno
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

from server import CHUNK, DAY, GUEST_DAILY, INVITE_SECONDS, MIB, PUMP
from server import REDEEM_BURST, REDEEM_INTERVAL, SPARE_CLIENTS, Handler, Server, Store
from server import ROOM_SECONDS, SHARE_CLIENTS, SHARE_TIMEOUT, ShareHandler, SharePage, ShareServer
from setup import provision
from worker import Client, JobLease, LeaseLost, PinError, elapsed, failure, give_back, open_output, pipeline, run_job

HERE = Path(__file__).resolve().parent
PYTHON = sys.executable
LARGE = "--large" in sys.argv
LOCAL = "--local" in sys.argv
for option in ("--large", "--local"):
    if option in sys.argv:
        sys.argv.remove(option)

GLB = struct.pack("<4sII", b"glTF", 2, 20) + b"testdata"
FAKE_PIPELINE = """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys
import time

args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
source = Path(args["--input"])
out = Path(args["--out"])
if source.is_dir():
    data = [file.read_bytes() for file in sorted(source.iterdir())]
    assert data == [b"one", b"second"], data
else:
    data = source.read_bytes()
print("STAGE frames", flush=True)
if data == b"hold" and not Path(os.environ["TEST_MARKER"]).exists():
    Path(os.environ["TEST_MARKER"]).write_text(str(os.getpid()))
    time.sleep(30)
if data == b"invalid":
    (out / "error.json").write_text(json.dumps(dict(
        code="too_blurry", message="Rekam ulang dengan gerakan lebih pelan.")))
    sys.exit(2)
print("STAGE export", flush=True)
(out / "model.glb").write_bytes(bytes.fromhex("GLB_HEX"))
(out / "metrics.json").write_text(json.dumps(dict(scale="unknown", compromises=[])))
""".replace("GLB_HEX", GLB.hex())

CRASH_SERVER = """
import os
import signal
import sys
import server

real_fsync = os.fsync
marker = sys.argv.pop(1)

def stop_before_commit(fd):
    real_fsync(fd)
    if (os.readlink(f"/proc/self/fd/{fd}").endswith("/source")
            and os.fstat(fd).st_size == 2 * server.CHUNK):
        with open(marker, "w"):
            pass
        os.kill(os.getpid(), signal.SIGSTOP)

os.fsync = stop_before_commit
server.main()
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wait_for(check, seconds=12):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.04)
    raise AssertionError("Condition timed out")


class MemoryConnection:
    def __init__(self, request):
        self.input = io.BytesIO(request)
        self.output = bytearray()

    def makefile(self, *_):
        return self.input

    def sendall(self, data):
        self.output.extend(data)


def handler_request(server, method, path, token, body=None, headers=None):
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    body = body or b""
    fields = {"Content-Length": str(len(body))}
    if token is not None:
        fields["Authorization"] = "Bearer " + token
    fields.update(headers or {})
    return memory_request(Handler, server, method, "/v1" + path, body, fields)


def memory_request(handler, server, method, path, body=b"", fields=None):
    head = f"{method} {path} HTTP/1.1\r\n"
    head += "".join(f"{key}: {value}\r\n" for key, value in (fields or {}).items())
    conn = MemoryConnection(head.encode() + b"\r\n" + body)
    handler(conn, ("proxy", 0), server)
    head, payload = conn.output.split(b"\r\n\r\n", 1)
    if b"application/json" in head:
        payload = json.loads(payload)
    return int(head.split()[1]), payload, head


class TestServer(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / "data"
        self.cert = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.cert.check_hostname = False
        self.cert.verify_mode = ssl.CERT_NONE
        self.pipeline = self.root / "fake"
        self.pipeline.write_text(FAKE_PIPELINE)
        self.pipeline.chmod(0o700)
        self.marker = self.root / "pipeline-pid"
        self.setup_command = [
            PYTHON, str(HERE / "setup.py"), "--directory", str(self.root),
            "--url", "https://localhost:8443",
        ]
        output = subprocess.check_output(self.setup_command, text=True)
        props = dict(line.split("=", 1) for line in output.splitlines())
        self.phone = props["server.token"]
        self.pin = props["server.fingerprint"]
        self.token_path = self.root / "private" / "worker.token"
        self.worker = self.token_path.read_text().strip()
        self.proc = None
        self.addCleanup(self.stop)

    def stop(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=10)
            self.proc.stdout.close()
            self.proc = None

    def start(self, *options, crash=False):
        try:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
        except PermissionError as error:
            if error.errno in (errno.EACCES, errno.EPERM):
                self.skipTest("loopback TCP is forbidden by the environment")
            raise
        command = ([PYTHON, "-c", CRASH_SERVER, str(self.root / "fsynced")]
                   if crash else [PYTHON, str(HERE / "server.py")])
        self.proc = subprocess.Popen(command + [
            "--data", str(self.data), "--bind", "127.0.0.1", "--port", "0",
            "--lease-seconds", "1.5", "--retention-seconds", "0.6",
            "--idle-seconds", "1", "--request-seconds", "30", *options,
        ], cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        line = self.proc.stdout.readline()
        if not line.startswith("HTTPS listening on port "):
            self.fail("Test subprocess failed to start: " + line + self.proc.stdout.read())
        self.port = int(line.split()[-1])

    def req(self, method, path, body=None, *, token=None, headers=None):
        conn = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=5,
                                           context=self.cert)
        request_headers = ({} if token == "" else
                           {"Authorization": "Bearer " + (self.phone if token is None else token)})
        request_headers.update(headers or {})
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            request_headers["Content-Type"] = "application/json"
        try:
            conn.request(method, "/v1" + path, body, request_headers)
            with conn.getresponse() as response:
                data = response.read()
                if response.getheader("Content-Type") == "application/json":
                    data = json.loads(data)
                return response.status, data, response.headers
        finally:
            conn.close()

    def create(self, key, sizes, preset="preview", kind="video"):
        return self.req("POST", "/jobs", dict(key=key, name=key, type=kind,
                                             sizes=sizes, preset=preset))

    def state(self, job):
        return self.req("GET", f"/jobs/{job}")[1]

    def chunk(self, job, start, payload, total, hash_value=None):
        return self.req("PUT", f"/jobs/{job}/source", payload, headers={
            "Content-Range": f"bytes {start}-{start + len(payload) - 1}/{total}",
            "X-Chunk-SHA256": hash_value or sha(payload),
        })

    def job(self, key, data, preset="preview", sizes=None):
        status, job, _ = self.create(key, sizes or [len(data)], preset,
                                     "photos" if sizes else "video")
        self.assertEqual(status, 201)
        job_id = job["id"]
        self.assertEqual(self.chunk(job_id, 0, data, len(data))[0], 200)
        return job_id

    def claim(self, *presets):
        return self.req("POST", "/claim", {"presets": list(presets)}, token=self.worker)

    def call(self, job, method, action, body=None):
        headers = {"X-Lease": job["lease"]}
        if isinstance(body, bytes):
            headers["X-Content-SHA256"] = sha(body)
        return self.req(method, f'/jobs/{job["id"]}/{action}', body,
                        token=self.worker, headers=headers)

    def launch_worker(self, preset="preview", *options, **env):
        proc = subprocess.Popen([
            PYTHON, str(HERE / "worker.py"), "--once", "--presets", preset,
            "--url", f"https://127.0.0.1:{self.port}", "--fingerprint", self.pin,
            "--token-file", str(self.token_path), "--pipeline", str(self.pipeline),
            "--work-dir", str(self.root / f"work-{preset}"),
            "--lease-seconds", "1.5", "--heartbeat-seconds", "0.15", "--timeout", "1", *options,
        ], env={**os.environ, "TEST_MARKER": str(self.marker), **env})
        self.addCleanup(self.stop_worker, proc)
        return proc

    @staticmethod
    def stop_worker(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)

    def test_setup_roles_pin_and_handshake(self):
        self.start()
        output = subprocess.check_output(self.setup_command, text=True)
        self.assertIn("server.token=" + self.phone, output)
        self.assertIn("server.fingerprint=" + self.pin, output)
        for token in (self.token_path, self.root / "private" / "phone.token",
                      self.data / "tls" / "tls.priv"):
            self.assertEqual(token.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.req("GET", "/health", token="wrong")[0], 401)
        self.assertEqual(self.req("GET", "/health", token=self.worker)[0], 200)
        self.assertEqual(self.req("GET", "/jobs", token=self.worker)[0], 403)
        self.assertEqual(self.req("POST", "/claim", {"presets": ["preview"]})[0], 403)
        wrong = Client(f"https://127.0.0.1:{self.port}", self.worker, "0" * 64, 1)
        with self.assertRaises(PinError):
            wrong.call("GET", "/health")
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as slow:
            self.assertEqual(self.req("GET", "/health")[0], 200)
            self.assertEqual(slow.recv(1), b"")
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as raw:
            with self.cert.wrap_socket(raw, server_hostname="localhost") as slow:
                for part in (b"GET ", b"/v1/", b"health"):
                    slow.sendall(part)
                    time.sleep(0.25)
                self.assertEqual(slow.recv(1), b"")

    def test_upload_resume_killed_connection_concurrent_put_and_quota(self):
        self.start("--store-bytes", str(CHUNK + 8))
        total = CHUNK + 8
        status, reply, _ = self.create("resume", [total])
        self.assertEqual(status, 201)
        job = reply["id"]
        self.assertEqual(self.create("resume", [total])[0], 200)
        self.assertEqual(self.create("resume", [total + 1])[0], 409)
        self.assertEqual(self.create("quota", [1])[0], 507)
        data = b"x" * CHUNK
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as raw:
            with self.cert.wrap_socket(raw, server_hostname="localhost") as conn:
                message = (f"PUT /v1/jobs/{job}/source HTTP/1.1\r\n"
                           f"Authorization: Bearer {self.phone}\r\n"
                           f"Content-Length: {CHUNK}\r\n"
                           f"Content-Range: bytes 0-{CHUNK - 1}/{total}\r\n"
                           f"X-Chunk-SHA256: {sha(data)}\r\n\r\n")
                conn.sendall(message.encode() + data[:4096])
        self.assertEqual(self.state(job)["offset"], 0)
        self.assertEqual(self.chunk(job, 0, data, total, "0" * 64)[0], 400)
        self.assertEqual(self.state(job)["offset"], 0)
        self.assertEqual(self.chunk(job, CHUNK, b"12345678", total)[1]["offset"], 0)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.chunk(job, 0, data, total), range(2)))
        self.assertEqual(sorted(result[0] for result in results), [200, 409])
        self.assertEqual(self.chunk(job, CHUNK, b"12345678", total)[1]["offset"], total)
        self.assertEqual(self.state(job)["state"], "queued")
        self.assertEqual(self.req("DELETE", f"/jobs/{job}")[0], 204)
        self.assertEqual(self.create("available", [1])[0], 201)

    def test_early_reply_survives_body_in_flight(self):
        self.start("--store-bytes", str(MIB))
        job = self.job("running", b"x")
        lease = self.claim("preview")[1]
        uploading = self.create("uploading", [8])[1]["id"]
        body = b"x" * CHUNK
        ranged = {"Content-Range": f"bytes 0-{CHUNK - 1}/{CHUNK}", "X-Chunk-SHA256": sha(body)}
        result = {"X-Lease": lease["lease"], "X-Content-SHA256": sha(body)}
        source, model = f"/jobs/{uploading}/source", f"/jobs/{job}/results/model.glb"
        cases = [
            (401, "unauthorized", source, "wrong", ranged, body),
            (403, "forbidden", source, self.worker, ranged, body),
            (404, "not_found", f'/jobs/{"0" * 32}/source', self.phone, ranged, body),
            (404, "not_found", "/nowhere", self.phone, ranged, body),
            (416, "invalid_range", source, self.phone, {}, body),
            (416, "invalid_range", source, self.phone, ranged, body),
            (400, "bad_request", source, self.phone, {**ranged, "X-Chunk-SHA256": "no"}, body),
            (413, "body_too_large", source, self.phone, ranged, body + b"x"),
            (413, "body_too_large", model, self.worker, result, body + b"x"),
            (409, "stale_lease", model, self.worker, {**result, "X-Lease": "old"}, body),
            # Past the 1 MiB upload quota: only the content is refused.
            (400, "bad_request", model, self.worker, result, body),
        ]
        for status, error, path, token, headers, payload in cases:
            with self.subTest(status=status, path=path):
                reply = self.req("PUT", path, payload, token=token, headers=headers)
                self.assertEqual((reply[0], reply[1]["error"]), (status, error))
        for _ in range(10):
            reply = self.chunk(uploading, 4, body[:4], 8)
            self.assertEqual((reply[0], reply[1]["offset"]), (409, 0))

    def test_unauthenticated_drain_is_cut_off(self):
        self.start()
        with socket.create_connection(("127.0.0.1", self.port), timeout=2) as raw:
            with self.cert.wrap_socket(raw, server_hostname="localhost") as conn:
                conn.sendall(b"PUT /v1/jobs HTTP/1.1\r\nContent-Length: 999999\r\n\r\n")
                self.assertIn(b"401", conn.recv(PUMP))
                started = time.monotonic()
                with self.assertRaises(OSError):
                    while time.monotonic() - started < 8:
                        conn.sendall(b"x")
                        time.sleep(0.2)

    def test_slow_redeem_keeps_unauthenticated_deadline(self):
        self.start()
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as raw:
            with self.cert.wrap_socket(raw, server_hostname="localhost") as conn:
                conn.sendall(b"POST /v1/redeem HTTP/1.1\r\nContent-Length: 64\r\n\r\n{")
                for _ in range(3):
                    time.sleep(0.23)
                    conn.sendall(b" ")
                started = time.monotonic()
                self.assertEqual(conn.recv(1), b"")
                self.assertLess(time.monotonic() - started, 2)

    def test_disk_floor(self):
        self.start("--free-bytes", str(1 << 59))
        self.assertEqual(self.create("disk-floor", [1])[0], 507)

    def test_sigkill_after_fsync_recovers_committed_prefix(self):
        self.start(crash=True)
        total = 2 * CHUNK
        job = self.create("crash", [total])[1]["id"]
        self.assertEqual(self.chunk(job, 0, b"a" * CHUNK, total)[0], 200)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            put = pool.submit(self.chunk, job, CHUNK, b"b" * CHUNK, total)
            wait_for((self.root / "fsynced").exists)
            self.stop()
            with self.assertRaises((OSError, http.client.HTTPException)):
                put.result()
        self.assertEqual((self.data / "jobs" / job / "source").stat().st_size, total)
        self.start()
        self.assertEqual((self.data / "jobs" / job / "source").stat().st_size, CHUNK)
        self.assertEqual(self.create("crash", [total])[1]["offset"], CHUNK)
        self.assertEqual(self.chunk(job, CHUNK, b"z" * CHUNK, total)[1]["offset"], total)
        claim = self.claim("preview")[1]
        status, source, headers = self.call(claim, "GET", "source")
        self.assertEqual(status, 200)
        self.assertEqual(source, b"a" * CHUNK + b"z" * CHUNK)
        self.assertEqual(headers["X-Content-SHA256"], sha(source))

    def test_parallel_preset_claims_and_stale_lease(self):
        self.start()
        detail = self.job("detail", b"d", "detail")
        preview = self.job("preview", b"p")
        fast = self.job("fast", b"f", "fast")
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            claims = list(pool.map(lambda p: self.claim(p), ["preview", "detail", "preview", "fast"]))
        self.assertEqual(sorted(row[0] for row in claims), [200, 200, 200, 204])
        self.assertEqual({row[1]["id"] for row in claims if row[0] == 200}, {detail, preview, fast})
        first = next(row[1] for row in claims if row[0] == 200 and row[1]["id"] == preview)
        self.assertEqual(self.req("DELETE", f"/jobs/{preview}")[0], 409)
        self.assertEqual(self.call(first, "PUT", "results/model.glb", GLB)[0], 200)
        wait_for(lambda: self.state(preview)["state"] == "queued")
        self.assertEqual(self.call(first, "POST", "finish")[0], 409)
        second = self.claim("preview")[1]
        self.assertEqual(second["attempt"], 2)
        self.assertEqual(self.call(first, "POST", "finish")[0], 409)
        fail = dict(permanent=False, code="temporary", message="Coba lagi.")
        self.assertEqual(self.call(second, "POST", "fail", fail)[0], 200)
        self.assertEqual(self.call(second, "POST", "fail", fail)[0], 200)
        third = self.claim("preview")[1]
        self.assertEqual(third["attempt"], 3)
        self.assertEqual(self.call(third, "POST", "fail", fail)[0], 200)
        self.assertEqual(self.state(preview)["state"], "failed")
        self.assertEqual(self.claim("preview")[0], 204)

    def test_abandoned_upload_expires(self):
        self.start("--upload-seconds", "0.6", "--store-bytes", "8")
        job = self.create("abandoned", [8])[1]["id"]
        self.assertEqual(self.create("next", [8])[0], 507)
        wait_for(lambda: self.req("GET", f"/jobs/{job}")[0] == 404)
        self.assertEqual(self.create("next", [8])[0], 201)

    def test_slow_source_download_outlives_request_deadline(self):
        self.start("--request-seconds", "1", "--lease-seconds", "30")
        data = bytes(4 * CHUNK)
        job = self.create("slow", [len(data)])[1]["id"]
        for start in range(0, len(data), CHUNK):
            self.chunk(job, start, data[start:start + CHUNK], len(data))
        lease = self.claim("preview")[1]
        client = Client(f"https://127.0.0.1:{self.port}", self.worker, self.pin, 5)
        received = 0
        with client.request("GET", f"/jobs/{job}/source", lease=lease["lease"]) as response:
            for part in iter(lambda: response.read(MIB), b""):
                received += len(part)
                time.sleep(0.2)
        self.assertEqual(received, len(data))

    def test_maintenance_failure_keeps_serving(self):
        def broken():
            raise sqlite3.OperationalError("database or disk is full")
        server = SimpleNamespace(
            active={}, active_lock=threading.Lock(), next_maintenance=0,
            store=SimpleNamespace(lock=threading.RLock(), maintain=broken,
                                  args=SimpleNamespace(lease_seconds=300)))
        Server.service_actions(server)
        self.assertGreater(server.next_maintenance, 0)

    def test_one_address_cannot_take_every_connection(self):
        self.start("--clients", str(SPARE_CLIENTS + 2))
        idle = [socket.create_connection(("127.0.0.1", self.port)) for _ in range(2)]
        for connection in idle:
            self.addCleanup(connection.close)
        time.sleep(0.3)
        with self.assertRaises(OSError):
            self.req("GET", "/health")
        other = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=5, context=self.cert,
                                            source_address=("127.0.0.2", 0))
        self.addCleanup(other.close)
        other.request("GET", "/v1/health", headers={"Authorization": "Bearer " + self.worker})
        self.assertEqual(other.getresponse().status, 200)

    def test_pipeline_output_must_be_a_plain_file(self):
        secret = self.root / "secret"
        secret.write_text('{"code":"bad_input","message":"secret"}')
        (self.root / "error.json").symlink_to(secret)
        self.assertNotIn("secret", failure(self.root, True)["message"])
        os.link(str(secret), str(self.root / "model.glb"))
        with self.assertRaises(ValueError):
            open_output(self.root / "model.glb")

    def test_truncated_reply_is_a_network_error(self):
        @contextmanager
        def cut(*_, **__):
            yield SimpleNamespace(status=200, read=lambda _: b'{"ok"')
        client = Client("https://localhost", "token", "0" * 64, 1)
        client.request = cut
        with self.assertRaises(http.client.HTTPException):
            client.call("POST", "/claim")

    def test_stuck_pipeline_is_stopped(self):
        self.start()
        job = self.job("stuck", b"hold")
        self.assertEqual(
            self.launch_worker("preview", "--pipeline-seconds", "0.8").wait(timeout=8), 0)
        self.assertFalse(Path(f"/proc/{self.marker.read_text()}").exists())
        state = self.state(job)
        self.assertEqual((state["state"], state["error"]), ("queued", "pipeline_error"))

    def test_worker_killed_and_retried(self):
        self.start()
        job = self.job("held", b"hold")
        proc = self.launch_worker()
        wait_for(self.marker.exists)
        wait_for(lambda: self.state(job)["stage"] == "frames")
        old_pipeline = int(self.marker.read_text())
        proc.kill()
        proc.wait(timeout=5)
        wait_for(lambda: not Path(f"/proc/{old_pipeline}").exists())
        wait_for(lambda: self.state(job)["state"] == "queued")
        self.assertEqual(self.launch_worker().wait(timeout=8), 0)
        self.assertEqual(self.state(job)["attempts"], 2)
        self.assertEqual(self.state(job)["state"], "ready")
        self.assertFalse(list((self.root / "work-preview").glob("job-*")))

    def test_restarted_worker_finishes_its_job_before_later_ones(self):
        self.start("--lease-seconds", "60")
        first = self.job("first", b"hold")
        proc = self.launch_worker()
        wait_for(self.marker.exists)
        later = self.job("later", b"ok")
        proc.kill()
        proc.wait(timeout=5)
        self.assertEqual(self.launch_worker().wait(timeout=8), 0)
        self.assertEqual((self.state(first)["state"], self.state(first)["attempts"]), ("ready", 2))
        self.assertEqual(self.state(later)["state"], "queued")
        self.assertEqual(self.launch_worker().wait(timeout=8), 0)
        self.assertEqual(self.state(later)["state"], "ready")
        self.assertFalse((self.root / "work-preview" / "lease.json").exists())

    def test_worker_resume_after_lease_lost(self):
        self.start()
        job = self.job("paused", b"hold")
        proc = self.launch_worker()
        wait_for(self.marker.exists)
        old_pipeline = int(self.marker.read_text())
        proc.send_signal(signal.SIGSTOP)
        wait_for(lambda: self.state(job)["state"] == "queued")
        next_lease = self.claim("preview")[1]
        proc.send_signal(signal.SIGCONT)
        self.assertEqual(proc.wait(timeout=8), 0)
        wait_for(lambda: not Path(f"/proc/{old_pipeline}").exists())
        self.assertEqual(self.state(job)["state"], "running")
        self.assertEqual(self.state(job)["attempts"], 2)
        fail = dict(permanent=True, code="bad_input", message="Rekam ulang.")
        self.assertEqual(self.call(next_lease, "POST", "fail", fail)[0], 200)

    def test_worker_permanent_photos_results_retention_delete(self):
        self.start()
        failed = self.job("invalid", b"invalid")
        self.assertEqual(self.launch_worker().wait(timeout=8), 0)
        failed_job = self.state(failed)
        self.assertEqual((failed_job["state"], failed_job["error"], failed_job["attempts"]),
                         ("failed", "too_blurry", 1))
        photos = self.job("photos", b"onesecond", "detail", [3, 6])
        self.assertEqual(self.launch_worker("detail").wait(timeout=8), 0)
        self.assertEqual(self.state(photos)["metrics"]["scale"], "unknown")
        folder = self.data / "jobs" / photos
        wait_for(lambda: not (folder / "source").exists())
        code, data, headers = self.req("GET", f"/jobs/{photos}/model.glb")
        self.assertEqual((code, data), (200, GLB))
        self.assertEqual(headers["Content-Length"], str(len(data)))
        self.assertEqual(headers["ETag"], '"' + sha(data) + '"')
        self.assertEqual(self.req("DELETE", f"/jobs/{photos}")[0], 204)
        self.assertEqual(self.req("GET", f"/jobs/{photos}")[0], 404)
        self.assertFalse(folder.exists())

    def test_finish_idempotent(self):
        self.start()
        job = self.job("finish", b"finish")
        lease = self.claim("preview")[1]
        self.assertEqual(self.call(lease, "PUT", "results/model.glb", b"model")[0], 400)
        self.assertEqual(self.call(lease, "PUT", "results/model.glb", GLB)[0], 200)
        self.assertEqual(self.call(lease, "POST", "finish")[1]["error"], "missing_results")
        self.assertEqual(self.call(lease, "PUT", "results/metrics.json", b"{}")[0], 200)
        self.assertEqual(self.call(lease, "POST", "finish")[0], 200)
        self.assertEqual(self.call(lease, "POST", "finish")[0], 200)
        self.assertEqual(self.state(job)["state"], "ready")

    def test_share_listener_routes_and_connection_limits(self):
        self.start("--share-port", "0")
        line = self.proc.stdout.readline()
        self.assertTrue(line.startswith("Share HTTP listening on port "))
        share_port = int(line.split()[-1])
        main = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=2, context=self.cert)
        try:
            main.request("GET", "/s/" + "a" * 43)
            self.assertEqual(main.getresponse().status, 404)
        finally:
            main.close()

        # Trickle incomplete requests to occupy the public slots until their deadline.
        with socket.create_connection(("127.0.0.1", share_port), timeout=2) as first:
            first.sendall(b"GET ")
            idle = [socket.create_connection(("127.0.0.1", share_port), timeout=2)
                    for _ in range(SHARE_CLIENTS - 1)]
            try:
                self.assertEqual(self.req("GET", "/health")[0], 200)
                with socket.create_connection(("127.0.0.1", share_port), timeout=2) as extra:
                    self.assertEqual(extra.recv(1), b"")
            finally:
                for sock in idle:
                    sock.close()

        def public_status():
            conn = http.client.HTTPConnection("127.0.0.1", share_port, timeout=2)
            try:
                conn.request("GET", "/v1/health")
                with conn.getresponse() as reply:
                    reply.read()
                    return reply.status
            except (OSError, http.client.RemoteDisconnected):
                return None
            finally:
                conn.close()

        self.assertEqual(wait_for(public_status), 404)

    def test_slow_phone_receives_a_whole_shared_model(self):
        self.start("--share-port", "0")
        share_port = int(self.proc.stdout.readline().split()[-1])
        job = self.job("shared", b"x", preset="fast")
        claim = self.claim("fast")[1]
        for name, payload in (("model.glb", GLB), ("metrics.json", b"{}")):
            self.assertEqual(self.call(claim, "PUT", "results/" + name, payload)[0], 200)
        self.assertEqual(self.call(claim, "POST", "finish")[0], 200)
        size = 10 * MIB
        model = struct.pack("<4sII", b"glTF", 2, size) + bytes(size - 12)
        status, reply, _ = self.req("PUT", f"/jobs/{job}/share", model,
                                    headers={"X-Content-SHA256": sha(model)})
        self.assertEqual(status, 200)
        with socket.socket() as phone:
            # A small window keeps the kernel from hiding a slow phone from the server.
            phone.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 64 * 1024)
            phone.settimeout(3)
            phone.connect(("127.0.0.1", share_port))
            phone.sendall(f"GET {reply['path']}/model.glb HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            started, received = time.monotonic(), 0
            while data := phone.recv(64 * 1024):
                received += len(data)
                # Stay slower than the whole transfer may take under one fixed deadline.
                time.sleep(max(0, received / size * (SHARE_TIMEOUT + 2) - (time.monotonic() - started)))
        self.assertGreater(received, size)

    def test_worker_stops_and_yields_refinement(self):
        self.start()
        status, value, _ = self.req("POST", "/jobs", dict(
            key="progressive", name="Object", type="video", preset="preview", sizes=[4], progressive=True))
        self.assertEqual(status, 201)
        job_id = value["id"]
        self.assertEqual(self.chunk(job_id, 0, b"hold", 4)[0], 200)
        first = self.claim("fast")[1]
        for name, payload in (("model.glb", GLB), ("metrics.json", b"{}")):
            self.assertEqual(self.call(first, "PUT", "results/" + name, payload)[0], 200)
        self.assertEqual(self.call(first, "POST", "finish")[0], 200)

        worker = self.launch_worker()
        wait_for(self.marker.exists)
        new_job = self.job("new", b"x")
        self.assertEqual(worker.wait(timeout=8), 0)
        self.assertEqual(self.state(job_id)["revision"], 1)
        self.assertTrue(self.state(job_id)["refining"])
        self.assertFalse(Path(f"/proc/{self.marker.read_text()}").exists())
        new = self.claim("preview")[1]
        self.assertEqual(new["id"], new_job)
        second = self.claim("preview")[1]
        self.assertEqual((second["id"], second["attempt"]), (job_id, 1))

    def test_eight_guest_uploads(self):
        self.start("--open-registration", "--lease-seconds", "30")
        clients = []
        total = 2 * CHUNK + 1
        for i in range(8):
            status, guest, _ = self.req("POST", "/register", token="")
            self.assertEqual(status, 201)
            token = guest["token"]
            status, job, _ = self.req("POST", "/jobs", dict(
                key=str(i), name=str(i), type="video", sizes=[total], preset="preview"), token=token)
            self.assertEqual(status, 201)
            clients.append((job["id"], token, bytes([i])))

        start_chunk = threading.Barrier(len(clients), timeout=10)

        def upload(job, token, offset, payload):
            reply = self.req("PUT", f"/jobs/{job}/source", payload, token=token, headers={
                "Content-Range": f"bytes {offset}-{offset + len(payload) - 1}/{total}",
                "X-Chunk-SHA256": sha(payload),
            })
            self.assertEqual(reply[:2], (200, {"offset": offset + len(payload)}))

        def upload_prefix(client):
            job, token, value = client
            for offset in (0, CHUNK):
                start_chunk.wait()
                upload(job, token, offset, value * CHUNK)

        with concurrent.futures.ThreadPoolExecutor(len(clients)) as pool:
            list(pool.map(upload_prefix, clients))
        for job, token, value in reversed(clients):
            upload(job, token, 2 * CHUNK, value)
        lines = Path(f"/proc/{self.proc.pid}/status").read_text().splitlines()
        peak = int(next(line.split()[1] for line in lines if line.startswith("VmHWM:")))
        print(f"Eight TLS uploads: server peak RSS {peak} kB", flush=True)
        self.assertLess(peak, 150 * 1024)
        for job, _, value in reversed(clients):
            status, claim, _ = self.claim("preview")
            self.assertEqual((status, claim["id"]), (200, job))
            status, source, headers = self.call(claim, "GET", "source")
            self.assertEqual(status, 200)
            self.assertEqual(sha(source), sha(value * total))
            self.assertEqual(headers["X-Content-SHA256"], sha(source))
        self.assertEqual(self.claim("preview")[0], 204)

    @unittest.skipUnless(LARGE, "run with --large for the 1 GiB benchmark")
    def test_upload_1_gib(self):
        self.start()
        total = 1024 * MIB
        job = self.create("large", [total])[1]["id"]
        data = b"x" * CHUNK
        checksum = sha(data)
        started = time.monotonic()
        for offset in range(0, total, CHUNK):
            self.assertEqual(self.chunk(job, offset, data, total, checksum)[1]["offset"],
                             offset + CHUNK)
        self.assertEqual(self.state(job)["state"], "queued")
        lines = Path(f"/proc/{self.proc.pid}/status").read_text().splitlines()
        peak = next(line.split(":", 1)[1].strip() for line in lines
                    if line.startswith("VmHWM:"))
        print(f"1 GiB TLS upload: {time.monotonic() - started:.2f} s, server peak RSS {peak}",
              flush=True)
        self.assertEqual(self.req("DELETE", f"/jobs/{job}")[0], 204)


class TestAccess(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.phone = "owner"
        self.worker = "worker"
        self.args = SimpleNamespace(open_registration=False, data=self.data, lease_seconds=300, retention_seconds=3600,
                                    upload_seconds=3600, store_bytes=1 << 30, free_bytes=0,
                                    request_seconds=30)

    def start(self):
        self.store = Store(self.args)
        self.addCleanup(self.store.instance.close)
        self.addCleanup(self.store.db.close)
        self.server = SimpleNamespace(store=self.store, active_lock=threading.Lock(), active={},
                                      tokens={role: sha(token.encode()) for role, token in
                                              (("phone", self.phone), ("worker", self.worker))})

    def req(self, method, path, body=None, *, token=None, headers=None):
        return handler_request(self.server, method, path, token, body, headers)

    def admin(self, *args):
        return subprocess.check_output([PYTHON, str(HERE / "invite.py"), "--data",
                                        str(self.data), *args], text=True).strip()

    def phones(self):
        return [json.loads(line) for line in self.admin("list").splitlines()]

    def redeem(self, code, headers=None):
        return self.req("POST", "/redeem", {"code": code}, headers=headers)

    def guest(self, name="Guest"):
        status, reply, _ = self.redeem(self.admin("create", name))
        self.assertEqual(status, 201)
        return reply["token"]

    def create(self, key, token, size=1):
        return self.req("POST", "/jobs",
                        dict(key=key, name=key, type="video", preset="preview", sizes=[size]),
                        token=token)

    def upload(self, path, token):
        return self.req("PUT", path + "/source", b"x", token=token, headers={
            "Content-Range": "bytes 0-0/1", "X-Chunk-SHA256": sha(b"x"),
        })

    def finish(self, job, lease):
        for name, data in (("model.glb", GLB), ("metrics.json", b"{}")):
            reply = self.req("PUT", f"{job}/results/{name}", data, token=self.worker,
                             headers={"X-Lease": lease, "X-Content-SHA256": sha(data)})
            self.assertEqual(reply[0], 200)
        self.assertEqual(self.req("POST", job + "/finish", token=self.worker,
                                  headers={"X-Lease": lease})[0], 200)

    def queued(self, key, *, progressive=True, preset="detail", token=None, name=None):
        token = token or self.phone
        body = dict(key=key, name=name or key, type="video", preset=preset, sizes=[1])
        if progressive:
            body["progressive"] = True
        status, result, _ = self.req("POST", "/jobs", body, token=token)
        self.assertEqual(status, 201)
        self.assertEqual(self.req("POST", "/jobs", body, token=token)[:2], (200, result))
        path = "/jobs/" + result["id"]
        self.assertEqual(self.upload(path, token)[0], 200)
        return path

    def claim_pass(self, *presets):
        status, result, _ = self.req("POST", "/claim", dict(presets=list(presets)), token=self.worker)
        self.assertIn(status, (200, 204))
        return result or None

    def work(self, claim, method, action, body=None, headers=None):
        fields = {"X-Lease": claim["lease"], **(headers or {})}
        if isinstance(body, bytes):
            fields.setdefault("X-Content-SHA256", sha(body))
        return self.req(method, f'/jobs/{claim["id"]}/{action}', body, token=self.worker, headers=fields)

    def outputs(self, claim, model=GLB, metrics=b"{}"):
        self.assertEqual(self.work(claim, "PUT", "results/model.glb", model)[0], 200)
        self.assertEqual(self.work(claim, "PUT", "results/metrics.json", metrics)[0], 200)

    def check_revision(self, path, revision, refining, model=GLB, metrics=None):
        status, job, _ = self.req("GET", path, token=self.phone)
        self.assertEqual(status, 200)
        self.assertEqual((job["state"], job["revision"], job["refining"], job["metrics"]),
                         ("ready", revision, refining, {} if metrics is None else metrics))
        code, payload, headers = self.req("GET", path + "/model.glb", token=self.phone)
        self.assertEqual((code, payload), (200, model))
        self.assertIn(f"X-Model-Revision: {revision}".encode(), headers)

    def test_legacy_request_and_progressive_fast_each_publish_once(self):
        self.start()
        for progressive, preset in ((False, "detail"), (True, "fast")):
            path = self.queued(preset, progressive=progressive, preset=preset)
            self.assertEqual(self.req("GET", path, token=self.phone)[1]["revision"], 0)
            first = self.claim_pass("fast", "detail")
            self.assertEqual(first["preset"], preset)
            self.outputs(first)
            self.assertEqual(self.work(first, "POST", "finish")[0], 200)
            self.check_revision(path, 1, False)
            self.assertIsNone(self.claim_pass("fast", "detail"))

    def test_progressive_revisions_switch_model_and_metrics_together(self):
        self.start()
        path = self.queued("progressive")
        self.assertIsNone(self.claim_pass("detail"))
        first = self.claim_pass("fast", "detail")
        self.assertEqual((first["preset"], first["attempt"]), ("fast", 1))
        oversized = {"Content-Length": str(4 * MIB + 1), "X-Content-SHA256": sha(b"")}
        self.assertEqual(self.work(first, "PUT", "results/model.glb", headers=oversized)[0], 413)
        self.outputs(first, GLB, b'{"pass":1}')
        self.assertEqual(self.work(first, "POST", "finish")[0], 200)
        self.check_revision(path, 1, True, metrics={"pass": 1})
        second = self.claim_pass("fast", "detail")
        self.assertEqual((second["id"], second["preset"], second["attempt"]), (first["id"], "detail", 1))
        self.queued("waiting")
        self.assertTrue(self.work(second, "POST", "heartbeat", {})[1]["yield"])
        begin = struct.pack("<4sII", b"glTF", 2, 4 * MIB + 1)
        model = begin + bytes(4 * MIB + 1 - len(begin))
        self.assertEqual(self.work(second, "PUT", "results/model.glb", model)[0], 200)
        self.assertEqual(self.work(second, "POST", "finish")[1]["error"], "missing_results")
        self.check_revision(path, 1, True, metrics={"pass": 1})
        with self.store.published(self.store.job(first["id"]), "model.glb").open("rb") as download:
            self.assertEqual(self.work(second, "PUT", "results/metrics.json", b'{"pass":2}')[0], 200)
            self.check_revision(path, 1, True, metrics={"pass": 1})
            self.assertEqual(self.work(second, "POST", "finish")[0], 200)
            self.assertEqual(self.work(second, "POST", "finish")[0], 200)
            self.assertEqual(download.read(), GLB)
        self.check_revision(path, 2, False, model=model, metrics={"pass": 2})
        jobs = self.req("GET", "/jobs", token=self.phone)[1]
        self.assertEqual(next(job["revision"] for job in jobs if job["id"] == first["id"]), 2)

    def test_refinement_yields_without_attempt_and_first_passes_overtake(self):
        self.start()
        path = self.queued("progressive")
        first = self.claim_pass("fast", "detail")
        self.outputs(first)
        self.assertEqual(self.work(first, "POST", "finish")[0], 200)
        older = self.queued("older", progressive=False, preset="preview")
        self.assertIsNone(self.claim_pass("detail"))
        ordinary = self.claim_pass("preview", "detail")
        self.assertEqual("/jobs/" + ordinary["id"], older)
        second = self.claim_pass("fast", "detail")
        self.assertEqual(second["id"], first["id"])
        self.outputs(second, metrics=b'{"discarded":true}')
        later = self.queued("later", progressive=False)
        self.assertEqual(self.req("GET", later, token=self.phone)[1]["ahead"], 1)
        self.assertTrue(self.work(second, "POST", "heartbeat", {"stage": "mesh"})[1]["yield"])
        self.check_revision(path, 1, True)
        self.assertEqual(self.work(second, "POST", "yield")[0], 200)
        self.assertEqual(self.work(second, "POST", "yield")[0], 200)
        self.assertEqual(self.work(second, "POST", "finish")[1]["error"], "stale_lease")
        self.assertEqual("/jobs/" + self.claim_pass("fast", "detail")["id"], later)
        retry = self.claim_pass("fast", "detail")
        self.assertEqual((retry["id"], retry["attempt"]), (second["id"], 1))
        self.assertEqual(self.work(retry, "POST", "finish")[1]["error"], "missing_results")
        self.check_revision(path, 1, True)

    def test_refinement_failure_restart_lease_expiry_and_source_retention(self):
        self.args.retention_seconds = 5
        with patch("server.now", return_value=100) as clock:
            self.start()
            path = self.queued("progressive")
            first = self.claim_pass("fast")
            self.outputs(first)
            self.assertEqual(self.work(first, "POST", "finish")[0], 200)
            clock.return_value = 110
            second = self.claim_pass("detail")
            self.outputs(second, metrics=b'{"discarded":true}')
            self.store.db.close()
            self.store.instance.close()
            self.start()
            self.check_revision(path, 1, True)
            self.assertEqual(self.work(second, "GET", "source")[:2], (200, b"x"))
            failure = dict(permanent=False, code="worker_restarted", message="Terputus.")
            self.assertEqual(self.work(second, "POST", "fail", failure)[0], 200)
            self.check_revision(path, 1, True)
            second = self.claim_pass("detail")
            self.assertEqual(second["attempt"], 2)
            clock.return_value += self.args.lease_seconds + 1
            self.store.maintain()
            self.assertEqual(self.work(second, "POST", "fail", failure)[1]["error"], "stale_lease")
            self.check_revision(path, 1, True)
            second = self.claim_pass("detail")
            self.assertEqual(second["attempt"], 3)
            self.assertEqual(self.work(second, "POST", "fail", failure)[0], 200)
            self.check_revision(path, 1, False)
            self.assertIsNone(self.claim_pass("detail"))
            source = self.store.source(self.store.job(first["id"]))
            self.assertTrue(source.exists())
            clock.return_value += 6
            self.store.maintain()
            self.assertFalse(source.exists())
            self.check_revision(path, 1, False)

    def test_job_deletion_revokes_refinement_lease_and_both_links(self):
        self.start()
        path = self.queued("progressive")
        first = self.claim_pass("fast")
        self.outputs(first)
        self.assertEqual(self.work(first, "POST", "finish")[0], 200)
        links = [self.req("PUT", path + "/" + kind, GLB, token=self.phone,
                          headers={"X-Content-SHA256": sha(GLB)})[1]["path"]
                 for kind in ("share", "room")]
        second = self.claim_pass("detail")
        self.outputs(second, metrics=b'{"discarded":true}')
        with self.store.published(self.store.job(first["id"]), "model.glb").open("rb") as download:
            self.assertEqual(self.req("DELETE", path, token=self.phone)[0], 204)
            self.assertEqual(download.read(), GLB)
        self.assertEqual(self.req("GET", path, token=self.phone)[0], 404)
        self.assertEqual(self.work(second, "POST", "heartbeat", {})[0], 404)
        self.assertEqual(self.work(second, "GET", "source")[0], 404)
        self.assertEqual(self.work(second, "POST", "finish")[0], 404)
        share = SimpleNamespace(store=self.store, page=SharePage(), extend=lambda _: None)
        for link in links:
            self.assertEqual(memory_request(ShareHandler, share, "GET", link)[0], 404)
        self.assertEqual(self.store.link_versions, {})

    def ready(self, key, token=None, name=None):
        path = self.queued(key, progressive=False, token=token, name=name)
        claim = self.claim_pass("detail")
        self.outputs(claim)
        self.assertEqual(self.work(claim, "POST", "finish")[0], 200)
        return path

    def put_link(self, path, kind="share", data=GLB, token=None):
        return self.req("PUT", path + "/" + kind, data, token=token or self.phone,
                        headers={"X-Content-SHA256": sha(data)})

    def view_link(self, path):
        share = SimpleNamespace(store=self.store, page=SharePage(), extend=lambda _: None)
        return memory_request(ShareHandler, share, "GET", path)

    def test_revoked_phone_links_end_without_removing_job(self):
        self.start()
        guest = self.guest()
        path = self.ready("guest", guest)
        owner_path = self.ready("owner")
        owner_share = self.put_link(owner_path)[1]["path"]
        links = [self.put_link(path, kind, token=guest)[1]["path"] for kind in ("share", "room")]
        job = self.store.job(path.split("/")[-1])
        with self.store.public_link(links[0].split("/")[-1], True) as opened:
            self.admin("revoke", job["phone"])
            for link in links:
                self.assertEqual(self.view_link(link)[0], 404)
                self.assertEqual(self.view_link(link + "/model.glb")[0], 404)
            self.store.maintain()
            self.assertEqual(opened.read(), GLB)
        self.assertEqual(self.view_link(owner_share)[0], 200)
        self.assertEqual(list(self.store.folder(job).glob("link-*.glb")), [])
        self.assertEqual(self.store.db.execute(
            "SELECT kind FROM links WHERE job_id=?", (job["id"],)).fetchall(), [])
        self.assertEqual(self.store.source(job).read_bytes(), b"x")
        self.check_revision(path, 1, False)

    def test_revoke_before_publish_transaction_rejects_put(self):
        self.start()
        guest = self.guest()
        path = self.ready("guest", guest)
        job = self.store.job(path.split("/")[-1])
        publish = self.store.publish_link
        folder = self.store.folder(job)
        before = sorted(folder.iterdir())

        def revoke_then_publish(*args):
            self.admin("revoke", job["phone"])
            return publish(*args)

        with patch.object(self.store, "publish_link", revoke_then_publish):
            reply = self.put_link(path, token=guest)
        self.assertEqual(reply[:2], self.put_link(path, token=guest)[:2])
        self.assertEqual(reply[0], 401)
        self.assertEqual(reply[1]["error"], "unauthorized")
        self.assertEqual(sorted(folder.iterdir()), before)
        self.assertEqual(self.store.reserved, 0)

    def test_overlapping_share_changes_reject_stale_uploads(self):
        self.start()
        read = Handler.read
        new_model = GLB[:-1] + b"2"
        for initial, delete, replace in ((False, True, False), (True, True, True), (True, False, True)):
            with self.subTest(initial=initial, delete=delete, replace=replace):
                path = self.ready(str((initial, delete, replace)))
                prior = self.put_link(path)[1]["path"] if initial else None
                latest = []

                def during_upload(handler, length):
                    with patch.object(Handler, "read", read):
                        if delete:
                            self.assertEqual(self.req("DELETE", path + "/share", token=self.phone)[0], 204)
                        if replace:
                            latest.append(self.put_link(path, data=new_model)[1]["path"])
                    return read(handler, length)

                with patch.object(Handler, "read", during_upload):
                    reply = self.put_link(path)
                self.assertEqual(reply[0], 409)
                self.assertEqual(reply[1]["error"], "link_changed")
                job = self.store.job(path.split("/")[-1])
                self.assertEqual(list(self.store.folder(job).glob(".result-*")), [])
                if latest:
                    self.assertEqual(self.view_link(latest[0] + "/model.glb")[:2], (200, new_model))
                else:
                    self.assertIsNone(self.store.link(job["id"], "share"))
                if delete and prior:
                    self.assertEqual(self.view_link(prior)[0], 404)
                self.assertEqual(self.store.reserved, 0)

    def test_guest_links_leave_room_for_owner(self):
        self.start()
        guest = self.guest()
        path = self.ready("guest", guest)
        owner_path = self.ready("owner")
        self.args.store_bytes = 80
        for kind in ("room", "share"):
            self.assertEqual(self.put_link(path, kind, token=guest)[0], 507)
        self.assertEqual(self.put_link(owner_path)[0], 200)

    def test_delete_replies_outside_store_lock(self):
        self.start()
        path = self.ready("object")
        self.assertEqual(self.put_link(path)[0], 200)
        sendall = MemoryConnection.sendall

        def check_lock(connection, data):
            self.assertFalse(self.store.lock._is_owned())
            sendall(connection, data)

        with patch.object(MemoryConnection, "sendall", check_lock):
            for url in (path + "/share", path):
                self.assertEqual(self.req("DELETE", url, token=self.phone)[0], 204)

    def test_failed_publication_removes_uncommitted_file(self):
        self.start()
        path = self.ready("object")
        shared = self.put_link(path)[1]["path"]
        job = self.store.job(path.split("/")[-1])
        folder = self.store.folder(job)
        before = sorted(folder.iterdir())
        updated = GLB[:-1] + b"2"
        with patch("server.sync_dir", side_effect=OSError(errno.ENOSPC, "no space")):
            self.assertEqual(self.put_link(path, data=updated)[0], 507)
        self.assertEqual(sorted(folder.iterdir()), before)
        with self.store.db:
            self.store.db.execute("""
                CREATE TRIGGER reject_link BEFORE UPDATE ON links
                BEGIN SELECT RAISE(ABORT, 'test failure'); END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.put_link(path, data=updated)
        self.assertEqual(sorted(folder.iterdir()), before)
        self.assertEqual(self.view_link(shared + "/model.glb")[:2], (200, GLB))
        self.assertEqual(self.store.reserved, 0)

    def test_public_stream_extends_idle_deadline_up_to_ten_minutes(self):
        streams = ShareServer.__new__(ShareServer)
        streams.active = {}
        streams.active_lock = threading.Lock()
        idle, streaming = MagicMock(), MagicMock()
        with patch("server.time.monotonic", return_value=0) as clock, patch("server.ThreadingMixIn.process_request"):
            for request in (idle, streaming):
                streams.process_request(request, ("proxy", 0))
            clock.return_value = 4
            streams.extend(streaming)
            clock.return_value = 5
            streams.service_actions()
            idle.shutdown.assert_called_once_with(socket.SHUT_RDWR)
            streaming.shutdown.assert_not_called()
            for tick in range(8, 600, 4):
                clock.return_value = tick
                streams.service_actions()
                streams.extend(streaming)
            clock.return_value = 599
            streams.service_actions()
            streaming.shutdown.assert_not_called()
            clock.return_value = 600
            streams.service_actions()
            streaming.shutdown.assert_called_once_with(socket.SHUT_RDWR)

    def test_viewer_csp_matches_rendered_page(self):
        self.start()
        path = self.ready("object", name="<script>alert(1)</script>")
        status, page, headers = self.view_link(self.put_link(path)[1]["path"])
        self.assertEqual(status, 200)
        for tag in (b"script", b"style"):
            block = page.split(b"<" + tag + b">", 1)[1].split(b"</" + tag + b">", 1)[0]
            digest = base64.b64encode(hashlib.sha256(block).digest())
            self.assertIn(tag + b"-src 'sha256-" + digest + b"'", headers)

    @unittest.skipUnless(shutil.which("node"), "Node.js required for viewer JavaScript")
    def test_viewer_bounds_jpeg_and_stops_spinning_but_accepts_touch(self):
        template = SharePage().template.decode()
        script = template.split("<script>", 1)[1].split("load().catch(unavailable);", 1)[0]
        mocks = """
const assert = require("node:assert/strict");
const events = {};
const surface = {
  addEventListener: (name, callback) => { events[name] = callback; },
  setPointerCapture: () => {}
};
global.document = {querySelector: () => surface};
global.matchMedia = () => ({matches: false, addEventListener: () => {}});
global.addEventListener = () => {};
global.performance = {now: () => 0};
let queued;
global.requestAnimationFrame = callback => { queued = callback; return 1; };
"""
        checks = """
function jpeg(width, height) {
  return Uint8Array.of(255, 216, 255, 192, 0, 8, 8, height >> 8, height & 255,
    width >> 8, width & 255, 0, 255, 218, 0, 2, 255, 217);
}
assert.deepEqual(jpegSize(jpeg(4096, 4096)), [4096, 4096]);
assert.throws(() => jpegSize(jpeg(4097, 20)));
assert.throws(() => jpegSize(jpeg(20, 4097)));
const yaws = [];
interact(yaw => yaws.push(yaw));
function render(time) {
  const callback = queued;
  queued = undefined;
  callback(time);
}
render(1);
render(51);
assert.notEqual(yaws[0], yaws[1]);
render(60001);
assert.equal(queued, undefined);
events.pointerdown({pointerId: 1, clientX: 0, clientY: 0});
events.pointermove({pointerId: 1, clientX: 10, clientY: 0});
render(60050);
assert.notEqual(yaws[2], yaws[3]);
assert.equal(queued, undefined);
"""
        subprocess.run(["node"], input=(mocks + script + checks).encode(), check=True)

    def test_worker_restart_resends_requested_yield(self):
        self.start()
        path = self.queued("progressive")
        first = self.claim_pass("fast")
        self.outputs(first)
        self.assertEqual(self.work(first, "POST", "finish")[0], 200)
        refine = self.claim_pass("detail")
        waiting = self.queued("later")
        self.assertTrue(self.work(refine, "POST", "heartbeat", {})[1]["yield"])
        held = self.data / "lease.json"
        held.write_text(json.dumps(dict(id=refine["id"], lease=refine["lease"])))
        self.assertEqual(self.req("DELETE", waiting, token=self.phone)[0], 204)
        self.store.db.close()
        self.store.instance.close()
        self.start()
        actions = []

        def call(method, url, body, token):
            self.assertTrue(url.startswith(path + "/"))
            self.assertEqual(token, refine["lease"])
            action = url.rsplit("/", 1)[-1]
            actions.append(action)
            status, result, _ = self.work(refine, method, action, body)
            self.assertEqual(status, 200)
            return result

        give_back(SimpleNamespace(call=call), held)
        self.assertEqual(actions[-1], "yield")
        self.assertFalse(held.exists())
        self.check_revision(path, 1, True)
        self.assertEqual(self.store.job(refine["id"])["refine_attempts"], 0)

    def test_expired_requested_yield_preserves_attempt(self):
        self.start()
        path = self.queued("progressive")
        first = self.claim_pass("fast")
        self.outputs(first)
        self.assertEqual(self.work(first, "POST", "finish")[0], 200)
        refine = self.claim_pass("detail")
        self.queued("later")
        self.assertTrue(self.work(refine, "POST", "heartbeat", {})[1]["yield"])
        expires = self.store.job(refine["id"])["expires"]
        with patch("server.now", return_value=expires):
            self.store.maintain()
        self.check_revision(path, 1, True)
        self.assertEqual(self.store.job(refine["id"])["refine_attempts"], 0)

    def test_links_replace_end_expire_escape_and_count_for_quota(self):
        with patch("server.now", return_value=100) as clock:
            self.start()
            guest = self.guest("Owner of object")
            foreign = self.guest("Different phone")
            name = '<img src=x onerror="alert(1)"> & kopi'
            path = self.queued("object", progressive=False, token=guest, name=name)

            def put(kind, data=GLB, token=guest, **headers):
                fields = {"X-Content-SHA256": sha(data), **headers}
                return self.req("PUT", f"{path}/{kind}", data, token=token, headers=fields)

            self.assertEqual(put("share")[0], 404)
            lease = self.claim_pass("detail")
            self.outputs(lease)
            self.assertEqual(self.work(lease, "POST", "finish")[0], 200)
            self.assertEqual(put("share", token=foreign)[0], 404)
            self.assertEqual(self.req("DELETE", path + "/share", token=foreign)[0], 404)
            self.assertEqual(put("room", token=self.phone)[0], 404)
            self.assertEqual(self.req("DELETE", path + "/share", token=self.phone)[0], 404)
            self.assertEqual(put("share", b"not a GLB")[0], 400)
            self.assertEqual(put("share", **{"X-Content-SHA256": sha(b"wrong")})[1]["error"], "bad_hash")
            self.assertEqual(put("share", **{"Content-Length": str(10 * MIB + 1)})[0], 413)

            share_server = SimpleNamespace(store=self.store, page=SharePage(), extend=lambda _: None)

            def view(url):
                return memory_request(ShareHandler, share_server, "GET", url)

            status, value, _ = put("share")
            self.assertEqual(status, 200)
            share = value["path"]
            self.assertRegex(share, r"^/s/[a-zA-Z0-9_-]{43}$")
            status, page, headers = view(share)
            self.assertEqual(status, 200)
            self.assertIn(b'<title>&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; kopi</title>', page)
            self.assertIn(b"<bdi>&lt;img", page)
            self.assertNotIn(name.encode(), page)
            self.assertIn(b"frame-ancestors 'none'", headers)
            self.assertIn(b"script-src 'sha256-", headers)
            model_url = share + "/model.glb"
            for response in (view(share), view(model_url), view("/v1/jobs")):
                for field in (b"Cache-Control: no-store", b"X-Content-Type-Options: nosniff",
                              b"Referrer-Policy: no-referrer", b"X-Robots-Tag: noindex"):
                    self.assertIn(field, response[2])
            self.assertEqual(view(model_url)[:2], (200, GLB))
            for url, size in (model_url, len(GLB)), (share, len(page)):
                status, body, headers = memory_request(ShareHandler, share_server, "HEAD", url)
                self.assertEqual((status, body), (200, b""))
                self.assertIn(b"Content-Length: %d\r\n" % size, headers + b"\r\n")
            self.assertEqual(view("/" + share)[0], 404)
            self.assertEqual(view(share + "?name=object")[0], 404)
            updated = GLB[:-1] + b"b"
            with self.store.public_link(share.split("/")[-1], True) as opened:
                self.assertEqual(put("share", updated)[:2], (200, {"path": share}))
                self.assertEqual(view(model_url)[:2], (200, updated))
                self.assertEqual(opened.read(), GLB)
            self.assertEqual(self.req("GET", path + "/model.glb", token=guest)[1], GLB)

            # One source byte, two job results, and one shared GLB already occupy the budget.
            self.args.store_bytes = 1 + len(GLB) + len(b"{}") + len(updated) + len(GLB) - 1
            self.assertEqual(put("room")[0], 507)
            self.args.store_bytes = 1 << 30
            room = put("room")[1]["path"]
            self.assertNotEqual(room, share)
            clock.return_value += ROOM_SECONDS - 1
            self.assertEqual(put("room", updated)[1]["path"], room)
            clock.return_value += ROOM_SECONDS - 1
            self.assertEqual(view(room + "/model.glb")[:2], (200, updated))
            clock.return_value += 1
            unknown = view("/s/" + "z" * 43)[:2]
            self.assertEqual(view(room)[:2], unknown)
            self.assertEqual(view(room + "/model.glb")[:2], unknown)
            self.store.maintain()
            self.assertNotEqual(put("room")[1]["path"], room)
            self.assertEqual(view(share)[0], 200)
            for _ in range(2):
                self.assertEqual(self.req("DELETE", path + "/share", token=guest)[0], 204)
            self.assertEqual(view(share)[:2], unknown)
            self.assertEqual(view(model_url)[:2], unknown)
            self.assertEqual(view("/v1/jobs")[:2], unknown)
            self.assertEqual(memory_request(Handler, self.server, "GET", share)[0], 404)

    def test_worker_stops_pipeline_without_failing_a_yielded_lease(self):
        marker = self.data / "pipeline-pid"
        program = self.data / "fake"
        program.write_text(FAKE_PIPELINE)
        program.chmod(0o700)
        source = self.data / "video.mp4"
        source.write_bytes(b"hold")
        terminal = []

        def call(method, path, body, token):
            if path.endswith("/heartbeat"):
                return {"yield": marker.exists()}
            terminal.append((method, path, body, token))
            return {"ok": True}

        args = SimpleNamespace(pipeline=program, lease_seconds=3, heartbeat_seconds=.05,
                               timeout=.5, pipeline_seconds=6)
        job = dict(id="job", lease="lease", type="video", preset="detail")
        lease = JobLease(SimpleNamespace(call=call), job, args, threading.Event(), elapsed())
        with patch("worker.download", return_value=source), patch.dict(os.environ, TEST_MARKER=str(marker)):
            run_job(lease, self.data)
        self.assertEqual(terminal, [("POST", "/jobs/job/yield", None, "lease")])
        self.assertFalse(Path(f"/proc/{marker.read_text()}").exists())

    def test_worker_treats_deleted_job_as_lost_lease(self):
        cert = b"fake certificate"
        client = Client("https://localhost", "worker", sha(cert), 1)
        with patch("worker.http.client.HTTPSConnection") as factory:
            connection = factory.return_value
            connection.sock.getpeercert.return_value = cert
            response = MagicMock(status=404)
            response.read.return_value = b'{"error":"not_found"}'
            connection.getresponse.return_value.__enter__.return_value = response
            with self.assertRaises(LeaseLost):
                client.call("POST", "/jobs/deleted/heartbeat", {}, "lease")

    def test_slow_guest_uploads_do_not_hold_up_the_owner(self):
        self.start()
        self.store.chunk_slots = None  # Using it would fail.
        job = "/jobs/" + self.create("mine", self.phone)[1]["id"]
        self.assertEqual(self.upload(job, self.phone)[0], 200)

    def test_guests_leave_room_for_the_owner(self):
        self.start()
        self.args.store_bytes = 100 * MIB
        guest = self.guest()
        self.assertEqual(self.create("one", guest, 60 * MIB)[0], 201)
        self.assertEqual(self.create("two", guest, 20 * MIB)[0], 507)
        self.assertEqual(self.create("mine", self.phone, 40 * MIB)[0], 201)

    def test_legacy_database_migration(self):
        job = "1" * 32
        request = json.dumps(dict(key="old", name="old", type="video",
                                  preset="preview", sizes=[1]), sort_keys=True)
        folder = self.data / "jobs" / job
        folder.mkdir(parents=True)
        (folder / "source").write_bytes(b"x")
        db = sqlite3.connect(self.data / "jobs.sqlite")
        with db:
            db.execute("""
                CREATE TABLE jobs (
                    id TEXT PRIMARY KEY, key TEXT UNIQUE NOT NULL,
                    request TEXT NOT NULL, state TEXT NOT NULL,
                    bytes INTEGER NOT NULL, offset INTEGER NOT NULL DEFAULT 0, sha256 TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    lease TEXT, expires REAL, stage TEXT, outcome TEXT,
                    error TEXT, message TEXT, created REAL NOT NULL, updated REAL NOT NULL
                )
            """)
            db.execute("""
                INSERT INTO jobs (id,key,request,state,bytes,offset,sha256,created,updated)
                VALUES(?,'old',?,'queued',1,1,?,1,2)
            """, (job, request, sha(b"x")))
        db.close()

        self.start()
        reply = self.create("old", self.phone)
        self.assertEqual((reply[0], reply[1]["id"], reply[1]["offset"]), (200, job, 1))
        guest = self.guest()
        self.assertEqual(self.req("GET", "/jobs/" + job, token=guest)[0], 404)
        self.assertEqual(self.create("old", guest)[0], 201)
        self.store.db.close()
        self.store.instance.close()
        self.start()
        lease = self.req("POST", "/claim", {"presets": ["preview"]}, token=self.worker)[1]
        self.assertEqual(lease["id"], job)
        self.assertEqual(self.req("GET", f"/jobs/{job}/source", token=self.worker,
                                  headers={"X-Lease": lease["lease"]})[:2], (200, b"x"))

    def test_arrival_database_migration(self):
        db = sqlite3.connect(self.data / "jobs.sqlite")
        with db:
            db.executescript("""
                CREATE TABLE jobs (
                    id TEXT PRIMARY KEY, key TEXT NOT NULL,
                    request TEXT NOT NULL, state TEXT NOT NULL,
                    bytes INTEGER NOT NULL, offset INTEGER NOT NULL DEFAULT 0, sha256 TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    lease TEXT, expires REAL, stage TEXT, outcome TEXT,
                    error TEXT, message TEXT, created REAL NOT NULL, updated REAL NOT NULL,
                    phone TEXT NOT NULL, UNIQUE(phone,key)
                );
                CREATE INDEX jobs_queue ON jobs(state, created, id);
            """)
            for i, state in enumerate(("uploading", "queued", "running", "ready"), 1):
                folder = self.data / "jobs" / state
                folder.mkdir(parents=True)
                (folder / "source").write_bytes(b"x")
                db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    state, state, "{}", state, 2 if i == 1 else 1, 1, sha(b"x"), i,
                    "lease", 100, "frames", None, None, None, i, i + 10, "phone",
                ))
        old = db.execute("SELECT * FROM jobs ORDER BY created").fetchall()
        db.close()

        for _ in range(2):
            self.start()
            db = self.store.db
            rows = db.execute("SELECT * FROM jobs ORDER BY created").fetchall()
            self.assertEqual([tuple(row)[:len(old[0])] for row in rows], old)
            self.assertTrue(all(row["refine_state"] is None and row["refine_attempts"] == 0
                                for row in rows))
            self.assertEqual([row["arrived"] for row in rows], [None, 2, 3, 4])
            for row in rows:
                self.assertEqual(self.store.source(row).read_bytes(), b"x")
            index = db.execute("PRAGMA index_info(jobs_queue)")
            self.assertEqual([row["name"] for row in index], ["state", "arrived", "id"])
            plan, = db.execute("""
                EXPLAIN QUERY PLAN SELECT * FROM jobs WHERE state='queued' ORDER BY arrived, id
            """)
            self.assertIn("USING INDEX jobs_queue", plan["detail"])
            # An older server finished this upload: it leaves no arrival time, only its last update.
            with db:
                db.execute("UPDATE jobs SET arrived=NULL, attempts=0 WHERE state='queued'")
            db.close()
            self.store.instance.close()
            self.start()
            db = self.store.db
            arrived = db.execute("SELECT arrived FROM jobs WHERE state='queued'").fetchone()[0]
            self.assertEqual(arrived, 12)
            with db:
                db.execute("UPDATE jobs SET arrived=2, attempts=2 WHERE state='queued'")
            db.close()
            self.store.instance.close()

    def test_invitation_lifecycle_and_hashes(self):
        self.start()
        before = time.time()
        code = self.admin("create", "A Guest")
        self.assertRegex(code, r"^[0-9A-Z]{4}(?:-[0-9A-Z]{4}){2}$")
        pending, = self.phones()
        self.assertEqual((pending["name"], pending["status"]), ("A Guest", "pending"))
        self.assertGreaterEqual(pending["expires"], before + INVITE_SECONDS)
        self.assertLessEqual(pending["expires"], time.time() + INVITE_SECONDS)
        stored = self.store.db.execute("SELECT invite_hash FROM phones").fetchone()[0]
        self.assertEqual(stored, sha(code.replace("-", "").encode()))
        status, reply, headers = self.redeem(code.lower().replace("-", " "))
        self.assertEqual(status, 201)
        self.assertIn(b"Cache-Control: no-store", headers)
        token = reply["token"]
        self.assertRegex(token, r"^[a-zA-Z0-9_-]{43}$")
        row = self.store.db.execute("SELECT invite_hash, token_hash FROM phones").fetchone()
        self.assertEqual(tuple(row), (None, sha(token.encode())))
        self.assertEqual(self.phones(), [
            dict(id=pending["id"], name="A Guest", status="active"),
        ])
        expired = self.admin("create", "Expired")
        with self.store.db:
            self.store.db.execute("UPDATE phones SET expires=? WHERE name='Expired'", (before,))
        canceled = self.admin("create", "Canceled")
        canceled_id = next(row["id"] for row in self.phones() if row["name"] == "Canceled")
        self.admin("revoke", canceled_id)
        invalid = self.redeem("1111-1111-1111")[:2]
        self.assertEqual((invalid[0], invalid[1]["error"]), (400, "invalid_code"))
        for rejected in (code, expired, canceled):
            self.assertEqual(self.redeem(rejected)[:2], invalid)
        self.assertEqual(self.req("POST", "/redeem", b"x" * 257)[1]["error"], "body_too_large")
        self.assertEqual(self.req("POST", "/redeem", b"{")[1]["error"], "bad_request")
        self.assertEqual(self.redeem(code, {"Transfer-Encoding": "chunked"})[0], 400)

    def test_self_registration_and_shared_daily_limit(self):
        self.start()
        self.assertEqual(self.req("POST", "/register")[0], 401)
        self.args.open_registration = True
        tokens = []
        for _ in range(3):
            status, reply, headers = self.req("POST", "/register")
            self.assertEqual(status, 201)
            self.assertIn(b"Cache-Control: no-store", headers)
            tokens.append(reply["token"])
        self.assertEqual(len(set(tokens)), 3)
        job = self.create("mine", tokens[0])[1]["id"]
        self.assertEqual(self.req("GET", "/jobs/" + job, token=tokens[1])[0], 404)
        with patch("server.ALL_GUESTS_DAILY", 2):
            self.assertEqual(self.create("second", tokens[1])[0], 201)
            self.assertEqual(self.create("third", tokens[2])[1]["error"], "daily_limit")
            self.assertEqual(self.create("owner", self.phone)[0], 201)
            with self.store.db:
                self.store.db.execute("UPDATE guest_creations SET created=created-?", (DAY,))
            self.assertEqual(self.create("third", tokens[2])[0], 201)
        with patch("server.REGISTRATIONS_DAILY", 3):
            self.assertEqual(self.req("POST", "/register")[0], 429)
        self.admin("revoke", self.phones()[0]["id"])
        self.assertEqual(sorted(self.req("GET", "/jobs", token=token)[0] for token in tokens),
                         [200, 200, 401])

    def test_concurrent_redeems(self):
        self.start()
        code = self.admin("create", "One phone")
        barrier = threading.Barrier(2)

        def redeem(_):
            barrier.wait(timeout=5)
            return self.redeem(code)

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            replies = sorted(pool.map(redeem, range(2)), key=lambda reply: reply[0])
        self.assertEqual([reply[0] for reply in replies], [201, 400])
        self.assertEqual(replies[1][1]["error"], "invalid_code")
        self.assertEqual(self.req("GET", "/health", token=replies[0][1]["token"])[0], 200)

    def test_global_redeem_rate_limit_and_refill(self):
        self.start()
        code = self.admin("create", "After the rate limit")
        started = self.store.redeem_updated
        with patch("server.time.monotonic", return_value=started) as monotonic:
            for attempt in range(REDEEM_BURST):
                self.assertEqual(self.redeem("1111-1111-1111", {
                    "X-Forwarded-For": f"192.0.2.{attempt + 1}",
                })[0], 400)
            status, reply, headers = self.redeem(code)
            self.assertEqual((status, reply["error"]), (429, "rate_limited"))
            self.assertIn(f"Retry-After: {REDEEM_INTERVAL}".encode(), headers)
            self.assertEqual(self.req("GET", "/health", token=self.phone)[0], 200)
            monotonic.return_value += REDEEM_INTERVAL
            self.assertEqual(self.redeem(code)[0], 201)

    def test_phone_job_routes_and_keys(self):
        self.start()
        alice, bob = self.guest("Alice"), self.guest("Bob")
        first = self.create("shared-key", alice)[1]["id"]
        second = self.create("shared-key", bob)[1]["id"]
        self.assertNotEqual(first, second)
        self.assertEqual(self.create("shared-key", alice)[:2],
                         (200, dict(id=first, offset=0, chunk_bytes=CHUNK)))
        self.assertEqual(self.create("shared-key", alice, size=2)[1]["error"], "key_conflict")
        path = "/jobs/" + first
        missing = "/jobs/" + "0" * 32
        self.assertEqual(self.upload(path, bob)[:2], self.upload(missing, bob)[:2])
        self.assertEqual(self.upload(path, alice)[0], 200)
        lease = self.req("POST", "/claim", {"presets": ["preview"]}, token=self.worker)[1]
        self.assertEqual(lease["id"], first)
        self.finish(path, lease["lease"])
        for method, suffix in (("GET", ""), ("GET", "/model.glb"), ("DELETE", "")):
            absent = self.req(method, missing + suffix, token=bob)[:2]
            self.assertEqual(absent[0], 404)
            self.assertEqual(self.req(method, path + suffix, token=bob)[:2], absent)
        for method, suffix in (("GET", "/source"), ("POST", "/heartbeat"), ("POST", "/finish"),
                               ("POST", "/fail"), ("PUT", "/results/model.glb"),
                               ("PUT", "/results/metrics.json")):
            self.assertEqual(self.req(method, path + suffix, token=alice)[0], 403)
        self.assertEqual(self.req("POST", "/claim", token=alice)[0], 403)
        self.assertEqual(self.req("GET", path + "/model.glb", token=alice)[:2], (200, GLB))
        self.assertEqual(self.req("GET", path + "/model.glb", token=self.phone)[:2], (200, GLB))
        for token, expected in ((alice, {first}), (bob, {second}), (self.phone, {first, second})):
            jobs = self.req("GET", "/jobs", token=token)[1]
            self.assertEqual({job["id"] for job in jobs}, expected)
        self.assertEqual(self.req("DELETE", path, token=alice)[0], 204)
        self.assertEqual(self.req("GET", path, token=self.phone)[0], 404)

    def test_revocation_while_phone_is_using_server(self):
        self.start()
        token = self.guest()
        job = "/jobs/" + self.create("keep", token)[1]["id"]
        self.assertEqual(self.req("GET", job, token=token)[0], 200)
        phone_id = self.phones()[0]["id"]
        revoke = self.admin

        class RevokingInput(io.BytesIO):
            def readinto(self, chunk):
                revoke("revoke", phone_id)
                return super().readinto(chunk)

        def makefile(connection, *_):
            return RevokingInput(connection.input.getvalue())

        with patch.object(MemoryConnection, "makefile", makefile):
            self.assertEqual(self.upload(job, token)[0], 401)
        self.assertEqual(self.req("GET", "/health", token=token)[0], 401)
        self.assertEqual(self.req("GET", job, token=token)[0], 401)
        self.assertEqual(self.create("denied", token)[0], 401)
        self.assertEqual(self.phones()[0]["status"], "revoked")
        with self.store.db:
            self.store.db.execute("UPDATE jobs SET updated=0")
        self.store.maintain()
        owned = self.req("GET", job, token=self.phone)[1]
        self.assertEqual((owned["state"], owned["offset"]), ("uploading", 0))
        self.assertEqual(self.req("DELETE", job, token=self.phone)[0], 204)

    def test_guest_limits_survive_deletion_and_owner_is_exempt(self):
        self.start()
        guest = self.guest()
        first = self.create("first", guest)[1]["id"]
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            attempts = list(pool.map(lambda key: self.create(key, guest), ("second", "third")))
        self.assertEqual([reply[0] for reply in attempts], [201, 201])
        self.assertEqual(self.create("first", guest)[0], 200)
        for job in (first, *(reply[1]["id"] for reply in attempts)):
            self.assertEqual(self.req("DELETE", "/jobs/" + job, token=guest)[0], 204)
        for n in range(GUEST_DAILY - 3):
            status, job, _ = self.create(str(n), guest)
            self.assertEqual(status, 201)
            self.assertEqual(self.req("DELETE", "/jobs/" + job["id"], token=guest)[0], 204)
        reply = self.create("next", guest)
        self.assertEqual((reply[0], reply[1]["error"]), (429, "daily_limit"))
        for n in range(GUEST_DAILY + 1):
            self.assertEqual(self.create(str(n), self.phone)[0], 201)
        with self.store.db:
            self.store.db.execute("UPDATE guest_creations SET created=created-?", (DAY,))
        self.assertEqual(self.create("next", guest)[0], 201)

    def test_ahead_includes_running_and_earlier_queued_jobs(self):
        self.start()
        guest = self.guest()
        running = self.create("running", self.phone)[1]["id"]
        self.assertEqual(self.upload("/jobs/" + running, self.phone)[0], 200)
        claim = self.req("POST", "/claim", {"presets": ["preview"]}, token=self.worker)[1]
        self.assertEqual(claim["id"], running)
        earlier = "/jobs/" + self.create("earlier", self.phone)[1]["id"]
        later = "/jobs/" + self.create("later", guest)[1]["id"]
        self.assertNotIn("ahead", self.req("GET", later, token=guest)[1])
        self.assertEqual(self.upload(earlier, self.phone)[0], 200)
        self.assertEqual(self.upload(later, guest)[0], 200)
        self.assertEqual(self.req("GET", earlier, token=self.phone)[1]["ahead"], 1)
        self.assertEqual(self.req("GET", later, token=guest)[1]["ahead"], 2)
        listed, = self.req("GET", "/jobs", token=guest)[1]
        self.assertEqual((listed["id"], listed["ahead"]), (later.split("/")[-1], 2))
        self.finish("/jobs/" + running, claim["lease"])
        self.assertEqual(self.req("DELETE", earlier, token=self.phone)[0], 204)
        self.assertEqual(self.req("GET", later, token=guest)[1]["ahead"], 0)

    def test_fifo_starts_when_upload_completes(self):
        self.start()
        a, b = self.guest("A"), self.guest("B")
        abandoned = "/jobs/" + self.create("abandoned", a)[1]["id"]
        slow = "/jobs/" + self.create("slow", a)[1]["id"]
        fast = "/jobs/" + self.create("fast", b)[1]["id"]
        self.assertEqual(self.upload(fast, b)[0], 200)
        self.assertEqual(self.req("GET", fast, token=b)[1]["ahead"], 0)
        self.assertEqual(self.upload(slow, a)[0], 200)
        self.assertEqual(self.req("GET", fast, token=b)[1]["ahead"], 0)
        self.assertEqual(self.req("GET", slow, token=a)[1]["ahead"], 1)
        self.assertEqual(self.store.claim({"presets": ["preview"]})["id"], fast.split("/")[-1])
        self.assertEqual(self.store.claim({"presets": ["preview"]})["id"], slow.split("/")[-1])
        self.assertIsNone(self.store.claim({"presets": ["preview"]}))
        self.assertEqual(self.req("GET", abandoned, token=a)[1]["state"], "uploading")

    def test_retry_and_expired_lease_keep_upload_order(self):
        self.start()
        phone = self.guest()
        late = self.create("registered-first", phone)[1]["id"]
        early = self.create("registered-last", phone)[1]["id"]
        path = "/jobs/" + early
        self.assertEqual(self.upload(path, phone)[0], 200)
        claim = self.store.claim({"presets": ["preview"]})
        self.assertEqual(claim["id"], early)
        self.assertEqual(self.upload("/jobs/" + late, phone)[0], 200)
        self.assertEqual(self.req("POST", path + "/fail", dict(
            permanent=False, code="temporary", message="Retry"), token=self.worker,
            headers={"X-Lease": claim["lease"]})[0], 200)
        claim = self.store.claim({"presets": ["preview"]})
        self.assertEqual((claim["id"], claim["attempt"]), (early, 2))
        with self.store.db:
            self.store.db.execute("UPDATE jobs SET expires=0 WHERE id=?", (early,))
        claim = self.store.claim({"presets": ["preview"]})
        self.assertEqual((claim["id"], claim["attempt"]), (early, 3))
        self.assertEqual(self.store.claim({"presets": ["preview"]})["id"], late)

    def test_arrival_order_survives_clock_rollback(self):
        self.start()
        first = self.create("first", self.phone)[1]["id"]
        second = self.create("second", self.phone)[1]["id"]
        with patch("server.now", return_value=100):
            self.assertEqual(self.upload("/jobs/" + first, self.phone)[0], 200)
        with patch("server.now", return_value=90):
            self.assertEqual(self.upload("/jobs/" + second, self.phone)[0], 200)
        self.assertEqual(self.store.job(first)["arrived"], 100)
        self.assertGreater(self.store.job(second)["arrived"], 100)
        self.assertEqual(self.store.claim({"presets": ["preview"]})["id"], first)

    def test_busy_upload_retries_without_advancing_offset(self):
        self.start()
        guest = self.guest()
        job = "/jobs/" + self.create("busy", guest)[1]["id"]
        self.store.chunk_slots = threading.BoundedSemaphore(1)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            with self.store.chunk_slots, patch("server.CHUNK_WAIT", 0.1):
                retry = pool.submit(self.upload, job, guest)
                self.assertEqual(retry.result(timeout=5)[0], 503)
            with self.store.chunk_slots:
                waiting = pool.submit(self.upload, job, guest)
                time.sleep(0.2)
                self.assertFalse(waiting.done())
            self.assertEqual(waiting.result(timeout=5)[0], 200)
        self.assertEqual(self.req("GET", job, token=guest)[1]["offset"], 1)


def local_smoke():
    """Run a storage, handler and pipeline smoke without a listening socket."""
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        phone, pin = provision(root)
        assert provision(root) == (phone, pin)
        worker = (root / "private" / "worker.token").read_text().strip()
        args = SimpleNamespace(data=root / "data", lease_seconds=300, retention_seconds=172800,
                               upload_seconds=604800,
                               store_bytes=12 << 30, free_bytes=10 << 30, request_seconds=900)
        store = Store(args)
        hashes = {role: sha(token.encode()) for role, token in
                  (("phone", phone), ("worker", worker))}
        server = SimpleNamespace(store=store, tokens=hashes, active_lock=threading.Lock(), active={})

        def request(method, path, token=phone, body=None, **headers):
            return handler_request(server, method, path, token, body, headers)

        assert request("GET", "/health")[0] == 200
        assert request("GET", "/health", token="wrong")[0] == 401
        assert request("GET", "/jobs", token=worker)[0] == 403
        code, job, _ = request("POST", "/jobs", body=dict(
            key="test", name="test", type="video", preset="preview", sizes=[4]))
        assert code == 201
        path = "/jobs/" + job["id"]
        source_sha = sha(b"test")
        assert request("PUT", path + "/source", body=b"test",
                       **{"Content-Range": "bytes 0-3/4", "X-Chunk-SHA256": source_sha})[:2] == (
                           200, {"offset": 4})
        assert request("GET", "/jobs")[1][0]["state"] == "queued"
        assert request("POST", "/claim", worker, {"presets": ["detail"]})[0] == 204
        code, claim, _ = request("POST", "/claim", worker, {"presets": ["preview"]})
        assert code == 200
        lease = {"X-Lease": claim["lease"]}
        code, data, headers = request("GET", path + "/source", worker, **lease)
        assert code == 200 and data == b"test" and source_sha.encode() in headers
        for name, data in (("model.glb", GLB), ("metrics.json", b"{}")):
            assert request("PUT", path + "/results/" + name, worker, data,
                           **lease, **{"X-Content-SHA256": sha(data)})[0] == 200
        for _ in range(2):
            assert request("POST", path + "/finish", worker, **lease)[0] == 200
        assert request("GET", path + "/model.glb")[1] == GLB
        assert request("DELETE", path)[0] == 204
        print("Local HTTP handler smoke OK")
        fake = root / "pipeline"
        fake.write_text("#!/bin/sh\nprintf '%s\\n' 'STAGE frames'\nexit 2\n")
        fake.chmod(0o700)
        worker_lease = SimpleNamespace(job=dict(type="video", preset="preview"),
                                       args=SimpleNamespace(pipeline=fake, pipeline_seconds=60), check=lambda: None,
                                       stopping=threading.Event(), changed=threading.Event())
        assert pipeline(worker_lease, root / "video.mp4", root / "output") == 2
        assert worker_lease.stage == "frames"
        print("Local pipeline supervisor smoke OK")
        if LARGE:
            total = 1024 * MIB
            _, job = store.create(dict(key="rss", name="benchmark", type="video",
                                       sizes=[total], preset="preview"))
            chunk = bytearray(CHUNK)
            expected = hashlib.sha256()
            started = time.monotonic()
            for offset in range(0, total, CHUNK):
                assert store.append(store.job(job["id"]), chunk) == offset + CHUNK
                expected.update(chunk)
            row = store.job(job["id"])
            assert row["state"] == "queued" and row["sha256"] == expected.hexdigest()
            lines = Path("/proc/self/status").read_text().splitlines()
            peak = next(line.partition(":")[2].strip() for line in lines
                        if line.startswith("VmHWM:"))
            print(f"1 GiB file-store write: {time.monotonic() - started:.2f} s, peak RSS {peak}")
        store.db.close()
        store.instance.close()


if __name__ == "__main__":
    if LOCAL:
        local_smoke()
    else:
        unittest.main(verbosity=2)
