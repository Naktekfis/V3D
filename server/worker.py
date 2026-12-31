"""Pull jobs from the pinned HTTPS queue and run the reconstruction pipeline."""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

from server import PERMANENT, PUMP, STAGES


def elapsed():
    # Python 3.6 on the Jetson lacks the CLOCK_BOOTTIME name; 7 is its Linux value.
    return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", 7))


class PinError(Exception):
    pass


class LeaseLost(Exception):
    pass


class LeaseYield(Exception):
    pass


class APIError(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


class Client:
    def __init__(self, url, token, fingerprint, timeout):
        address = urlsplit(url)
        if (address.scheme != "https" or not address.hostname or address.username
                or address.password or address.path not in ("", "/")
                or address.query or address.fragment):
            raise ValueError("Expected an HTTPS origin")
        self.host = address.hostname
        self.port = address.port or 443
        self.token = token
        self.pin = fingerprint.lower().replace(":", "")
        if not re.fullmatch(r"[a-f0-9]{64}", self.pin):
            raise ValueError("Expected a SHA-256 certificate fingerprint")
        self.timeout = timeout
        # Each connection checks the exact certificate before sending any HTTP bytes.
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.check_hostname = False
        self.context.verify_mode = ssl.CERT_NONE
        if hasattr(ssl, "TLSVersion"):
            self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        else:  # Python 3.6 on the Jetson.
            self.context.options |= ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1

    @contextmanager
    def request(self, method, path, body=None, headers=None, lease=None):
        conn = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout,
                                           context=self.context)
        try:
            conn.connect()
            der = conn.sock.getpeercert(binary_form=True)
            if not hmac.compare_digest(hashlib.sha256(der).hexdigest(), self.pin):
                raise PinError()
            request_headers = {"Authorization": "Bearer " + self.token}
            request_headers.update(headers or {})
            if lease:
                request_headers["X-Lease"] = lease
            if isinstance(body, dict):
                request_headers["Content-Type"] = "application/json"
                body = json.dumps(body).encode()
            conn.request(method, "/v1" + path, body=body, headers=request_headers)
            with conn.getresponse() as response:
                if response.status not in (200, 204):
                    try:
                        code = json.loads(response.read(PUMP)).get("error")
                    except (ValueError, AttributeError):
                        code = None
                    if (response.status == 409 and code == "stale_lease"
                            or response.status == 404 and lease and path.startswith("/jobs/")):
                        raise LeaseLost()
                    raise APIError(response.status, code)
                yield response
        finally:
            conn.close()

    def call(self, method, path, body=None, lease=None):
        with self.request(method, path, body=body, lease=lease) as response:
            if response.status == 200:
                try:
                    return json.loads(response.read(PUMP))
                except ValueError:
                    raise http.client.HTTPException("Truncated reply") from None
        return None


NETWORK_ERRORS = (OSError, http.client.HTTPException)


class JobLease:
    def __init__(self, client, job, args, stopping, starting):
        self.client = client
        self.job = job
        self.path = "/jobs/" + job["id"]
        self.token = job["lease"]
        self.args = args
        self.stopping = stopping
        self.done = threading.Event()
        self.lost = threading.Event()
        self.yielded = threading.Event()
        self.stage = None
        self.changed = threading.Event()
        self.deadline = starting + args.lease_seconds
        self.thread = threading.Thread(target=self.keep_alive, daemon=True)

    def check(self, yielding=False):
        if self.stopping.is_set() or self.lost.is_set() or elapsed() >= self.deadline:
            raise LeaseLost()
        if not yielding and self.yielded.is_set():
            raise LeaseYield()

    def keep_alive(self):
        due = 0
        while not (self.done.is_set() or self.stopping.is_set()):
            try:
                self.check()
                started = elapsed()
                if started >= due or self.changed.is_set():
                    self.changed.clear()
                    reply = self.client.call("POST", self.path + "/heartbeat", {"stage": self.stage},
                                             self.token)
                    self.deadline = started + self.args.lease_seconds
                    if reply and reply.get("yield") is True:
                        self.yielded.set()
                        return
                    due = started + self.args.heartbeat_seconds
            except NETWORK_ERRORS + (APIError,):
                due = elapsed() + min(2, self.args.heartbeat_seconds)
            except (LeaseLost, PinError):
                self.lost.set()
                return
            self.changed.wait(min(0.25, self.args.heartbeat_seconds))

    def terminal(self, action, body=None):
        self.check(yielding=action == "yield")
        for attempt in range(2):
            try:
                self.client.call("POST", self.path + "/" + action, body, self.token)
                return
            except NETWORK_ERRORS:
                if attempt:
                    raise


def download(lease, workspace):
    job = lease.job
    total = sum(job["sizes"])
    checksum = hashlib.sha256()
    photos = job["type"] == "photos"
    source = workspace / ("photos" if photos else "video.mp4")
    if photos:
        source.mkdir()
    with lease.client.request("GET", lease.path + "/source", lease=lease.token) as response:
        expected = response.getheader("X-Content-SHA256", "")
        if response.getheader("Content-Length") != str(total):
            raise ValueError("Source length does not match")
        for index, size in enumerate(job["sizes"]):
            # Extensions are absent from the contract. Photo formats are sniffed below.
            target = source / f"{index:03d}" if photos else source
            with target.open("wb") as file:
                while size:
                    lease.check()
                    part = response.read(min(size, PUMP))
                    if not part:
                        raise ValueError("Truncated source")
                    checksum.update(part)
                    file.write(part)
                    size -= len(part)
            if photos:
                with target.open("rb") as file:
                    prefix = file.read(12)
                suffix = (".png" if prefix.startswith(b"\x89PNG\r\n\x1a\n")
                          else ".webp" if prefix[:4] == b"RIFF" and prefix[8:] == b"WEBP"
                          else ".jpg")
                target.rename(target.with_suffix(suffix))
        if not hmac.compare_digest(checksum.hexdigest(), expected):
            raise ValueError("Source hash does not match")
    return source


def kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def supervise(command):
    # EOF also arrives when the worker is killed without running its cleanup.
    if select.select([sys.stdin], [], [], 0)[0]:
        return 1
    process = subprocess.Popen(command, start_new_session=True)
    try:
        while process.poll() is None:
            if select.select([sys.stdin], [], [], 0.1)[0]:
                return 1
        return process.returncode
    finally:
        kill_group(process)


def pipeline(lease, source, output):
    output.mkdir()
    job = lease.job
    command = [str(lease.args.pipeline), "--type", job["type"], "--input", str(source),
               "--out", str(output), "--preset", job["preset"]]
    lease.check()
    deadline = elapsed() + lease.args.pipeline_seconds
    process = subprocess.Popen(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--supervise", *command],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    # Pipeline diagnostics can contain paths. Only forward recognized stage names.
    scan = threading.Thread(target=read_stages, args=(process.stdout, lease), daemon=True)
    scan.start()
    try:
        while process.poll() is None:
            lease.check()
            if elapsed() >= deadline:
                raise TimeoutError("Pipeline ran too long")
            lease.stopping.wait(0.1)
        lease.check()
        return process.returncode
    finally:
        process.stdin.close()
        process.wait()
        scan.join(timeout=2)


def read_stages(pipe, lease):
    with pipe:
        for line in iter(lambda: pipe.readline(1024), b""):
            if line.startswith(b"STAGE "):
                stage = line[6:].strip().decode("ascii", errors="ignore")
                if stage in STAGES:
                    lease.stage = stage
                    lease.changed.set()


def open_output(path):
    """Open a file the pipeline wrote. It may be hostile, so a link must not lead to our own files."""
    file = os.fdopen(os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")
    info = os.fstat(file.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        file.close()
        raise ValueError("Pipeline output is not a plain file")
    return file


def send_result(lease, file_path):
    lease.check()
    with open_output(file_path) as file:
        checksum = hashlib.sha256()
        for part in iter(lambda: file.read(PUMP), b""):
            lease.check()
            checksum.update(part)
        length = file.tell()
        file.seek(0)

        def parts():
            for part in iter(lambda: file.read(PUMP), b""):
                lease.check()
                yield part

        headers = {"X-Content-SHA256": checksum.hexdigest(), "Content-Length": str(length)}
        with lease.client.request("PUT", lease.path + "/results/" + file_path.name,
                                  body=parts(), headers=headers, lease=lease.token):
            pass


def failure(output, permanent):
    if permanent:
        default = ("bad_input", "Rekam ulang objek dengan pencahayaan yang merata.")
    else:
        default = ("pipeline_error", "Pembuatan model gagal.")
    try:
        with open_output(output / "error.json") as file:
            body = json.loads(file.read(PUMP))
        code, message = body["code"], body["message"]
        if (not isinstance(code, str) or not code or not isinstance(message, str)
                or not message or len(message) > 1024 or (permanent and code not in PERMANENT)):
            code, message = default
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        code, message = default
    return dict(permanent=permanent, code=code, message=message)


def run_job(lease, workspace):
    lease.thread.start()
    output = workspace / "output"
    try:
        try:
            source = download(lease, workspace)
            result = pipeline(lease, source, output)
            if result == 0:
                for name in ("model.glb", "metrics.json"):
                    send_result(lease, output / name)
        except NETWORK_ERRORS + (APIError, ValueError):
            result = 1
        if result == 0:
            lease.terminal("finish")
        else:
            lease.terminal("fail", failure(output, result == 2))
    except LeaseYield:
        lease.terminal("yield")
    finally:
        lease.done.set()
        lease.changed.set()
        lease.thread.join(timeout=lease.args.timeout + 1)


def give_back(client, held):
    """Return the job of a worker that stopped midway, so it runs again before later ones."""
    try:
        job = json.loads(held.read_text())
        path = "/jobs/" + job["id"]
        reply = client.call("POST", path + "/heartbeat", {}, job["lease"])
        if reply and reply.get("yield") is True:
            client.call("POST", path + "/yield", None, job["lease"])
        else:
            client.call("POST", path + "/fail", dict(
                permanent=False, code="worker_restarted",
                message="Pekerja terputus saat membuat model."), job["lease"])
    except (LeaseLost, ValueError):
        pass
    except APIError as error:
        if error.status != 404:
            raise
    held.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.getenv("V3D_URL"))
    parser.add_argument("--fingerprint", default=os.getenv("V3D_FINGERPRINT"))
    parser.add_argument("--token-file", type=Path, default=os.getenv("V3D_TOKEN_FILE"))
    parser.add_argument("--presets", nargs="+", choices=["fast", "preview", "detail"], required=True)
    parser.add_argument("--pipeline", type=Path,
                        default=Path(__file__).resolve().parents[1] / "pipeline" / "run.sh")
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--heartbeat-seconds", type=float, default=30)
    parser.add_argument("--lease-seconds", type=float, default=300)
    parser.add_argument("--poll-seconds", type=float, default=5)
    parser.add_argument("--pipeline-seconds", type=float, default=6 * 3600)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if not (args.url and args.fingerprint and args.token_file):
        parser.error("Server URL, certificate fingerprint and worker token file are required")
    if (min(args.heartbeat_seconds, args.poll_seconds, args.timeout, args.pipeline_seconds) <= 0
            or args.lease_seconds <= args.heartbeat_seconds):
        parser.error("Invalid worker timeouts")
    os.umask(0o077)
    client = Client(args.url, args.token_file.read_text().strip(), args.fingerprint, args.timeout)
    args.pipeline = args.pipeline.resolve()
    args.work_dir = args.work_dir.resolve()
    args.work_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stopping = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stopping.set())
    with (args.work_dir / ".worker.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for folder in args.work_dir.glob("job-*"):
            if folder.is_dir():
                shutil.rmtree(folder)
        held = args.work_dir / "lease.json"
        while not stopping.is_set():
            try:
                if held.exists():
                    give_back(client, held)
                starting = elapsed()
                job = client.call("POST", "/claim", dict(presets=args.presets))
                if job:
                    held.write_text(json.dumps(dict(id=job["id"], lease=job["lease"])))
                    with tempfile.TemporaryDirectory(prefix="job-", dir=args.work_dir) as folder:
                        run_job(JobLease(client, job, args, stopping, starting), Path(folder))
                    held.unlink()
            except PinError:
                print("Server certificate fingerprint does not match", flush=True)
                return 1
            except LeaseLost:
                pass
            except NETWORK_ERRORS + (APIError, ValueError):
                print("Worker request failed", flush=True)
                if args.once:
                    return 1
            if args.once:
                return 0
            stopping.wait(args.poll_seconds)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--supervise"]:
        raise SystemExit(supervise(sys.argv[2:]))
    raise SystemExit(main())
