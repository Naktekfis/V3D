"""HTTPS job queue with SQLite metadata and a disk-backed file store."""

import argparse
import base64
import fcntl
import hashlib
import hmac
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
from socketserver import ThreadingMixIn
import sqlite3
import ssl
import struct
import threading
import time

MIB = 1 << 20
CHUNK = 4 * MIB
STAGES = {"frames", "poses", "masks", "mesh", "texture", "export"}
PERMANENT = {"bad_input", "too_blurry", "too_few_views", "no_poses", "no_object"}
RESULTS = {"model.glb", "metrics.json"}
MODEL_LIMIT = {"fast": 4 * MIB, "preview": 4 * MIB, "detail": 10 * MIB}
SHARE_LIMIT = 10 * MIB
ROOM_SECONDS = 3600
SHARE_CLIENTS = 12
SHARE_TIMEOUT = 5  # Seconds for a request, then for every part of the model the phone accepts.
SHARE_TOTAL_SECONDS = 10 * 60
PUMP = 64 * 1024
CHUNK_WAIT = 15  # Seconds for a free chunk slot; the phone gives up on a reply after 30.
DRAIN = 16 * MIB
OWNER = "owner"
DAY = 24 * 3600
GUEST_DAILY = 10
# A phone can register again, so these two bound what strangers can use up in a day.
ALL_GUESTS_DAILY = 40
REGISTRATIONS_DAILY = 50
# Everyone on the internet arrives from the address of the tunnel, so no single address may take
# the last connections: those stay free for the worker.
SPARE_CLIENTS = 4
INVITE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
INVITE_LENGTH = 12
INVITE_SECONDS = 7 * DAY
REDEEM_BURST = 20
REDEEM_INTERVAL = 3


def digest(value):
    return hashlib.sha256(value).hexdigest()


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def now():
    return time.time()


def revision(job):
    return 2 if job["refine_state"] == "finished" else int(job["state"] == "ready")


class Error(Exception):
    def __init__(self, status, code, message, **fields):
        self.status = status
        self.body = dict(error=code, message=message, **fields)


def bad(message):
    return Error(400, "bad_request", message)


def stale():
    return Error(409, "stale_lease", "Lease is no longer active")


def no_space():
    return Error(507, "storage_full", "Storage quota or free-space limit reached")


def unauthorized():
    return Error(401, "unauthorized", "Valid bearer token required")


class Store:
    def __init__(self, args):
        self.args = args
        self.instance = (args.data / ".server.lock").open("ab")
        fcntl.flock(self.instance, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.root = args.data / "jobs"
        self.root.mkdir(mode=0o700, exist_ok=True)
        sync_dir(args.data)
        self.lock = threading.RLock()
        self.chunk_slots = threading.BoundedSemaphore(8)  # Bounds chunk memory.
        self.owner_chunks = threading.BoundedSemaphore(1)  # Slow guests cannot hold this one.
        self.reserved = 0
        self.source_hashes = {}
        self.link_versions = {}
        self.redeem_lock = threading.Lock()
        self.redeem_budget = REDEEM_BURST
        self.redeem_updated = time.monotonic()
        self.db = sqlite3.connect(args.data / "jobs.sqlite", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.executescript("""
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=FULL;
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS phones (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, invite_hash TEXT UNIQUE,
                    expires REAL NOT NULL, token_hash TEXT UNIQUE, revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS guest_creations (
                    phone TEXT NOT NULL, created REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS guest_creations_phone ON guest_creations(phone, created);
            """)
            columns = {row["name"] for row in self.db.execute("PRAGMA table_info(jobs)")}
            legacy = columns and "phone" not in columns
            if legacy:
                self.db.execute("ALTER TABLE jobs RENAME TO legacy_jobs")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, key TEXT NOT NULL,
                    request TEXT NOT NULL, state TEXT NOT NULL,
                    bytes INTEGER NOT NULL, offset INTEGER NOT NULL DEFAULT 0, sha256 TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    lease TEXT, expires REAL, stage TEXT, outcome TEXT,
                    error TEXT, message TEXT, created REAL NOT NULL, updated REAL NOT NULL,
                    phone TEXT NOT NULL, UNIQUE(phone, key)
                )
            """)
            if legacy:
                self.db.execute("INSERT INTO jobs SELECT *, ? FROM legacy_jobs", (OWNER,))
                self.db.execute("DROP TABLE legacy_jobs")
            if "arrived" not in columns:
                self.db.execute("ALTER TABLE jobs ADD COLUMN arrived REAL")
                self.db.execute("DROP INDEX IF EXISTS jobs_queue")
            # Also covers uploads finished while an older server was running.
            self.db.execute("""
                UPDATE jobs SET arrived=CASE WHEN state='queued' AND attempts=0 THEN updated ELSE created END
                WHERE arrived IS NULL AND state!='uploading'
            """)
            self.db.execute("CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(state, arrived, id)")
            if "refine_state" not in columns:
                self.db.execute("ALTER TABLE jobs ADD COLUMN refine_state TEXT")
            if "refine_attempts" not in columns:
                self.db.execute("ALTER TABLE jobs ADD COLUMN refine_attempts INTEGER NOT NULL DEFAULT 0")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS links (
                    job_id TEXT NOT NULL, kind TEXT NOT NULL, token TEXT NOT NULL,
                    token_hash TEXT NOT NULL UNIQUE, filename TEXT NOT NULL, expires REAL,
                    PRIMARY KEY(job_id, kind)
                )
            """)
        sync_dir(args.data)
        self.recover()

    def take_redeem_slot(self):
        with self.redeem_lock:
            timestamp = time.monotonic()
            self.redeem_budget = min(REDEEM_BURST, self.redeem_budget
                                     + (timestamp - self.redeem_updated) / REDEEM_INTERVAL)
            self.redeem_updated = timestamp
            if self.redeem_budget < 1:
                raise Error(429, "rate_limited", "Too many redemption attempts")
            self.redeem_budget -= 1

    def redeem(self, code):
        invalid = Error(400, "invalid_code", "Invalid invitation code")
        if not isinstance(code, str) or not code.isascii():
            raise invalid
        code = code.strip().upper().replace("-", "").replace(" ", "")
        if len(code) != INVITE_LENGTH or any(c not in INVITE_ALPHABET for c in code):
            raise invalid
        token = secrets.token_urlsafe(32)
        with self.lock, self.db:
            changed = self.db.execute("""
                UPDATE phones SET invite_hash=NULL, token_hash=?
                WHERE invite_hash=? AND expires>? AND revoked=0
            """, (digest(token.encode()), digest(code.encode()), now())).rowcount
            if not changed:
                raise invalid
        return token

    def register(self):
        """Access for a phone that opens the app for the first time, without an invitation."""
        token, timestamp = secrets.token_urlsafe(32), now()
        with self.lock, self.db:
            recent = self.db.execute("SELECT COUNT(*) FROM phones WHERE name='auto' AND expires>?",
                                     (timestamp - DAY,)).fetchone()[0]
            if recent >= REGISTRATIONS_DAILY:
                raise Error(429, "rate_limited", "Daily registration limit reached")
            # For these phones, expires holds the time of registration.
            self.db.execute("INSERT INTO phones(id,name,expires,token_hash) VALUES(?,'auto',?,?)",
                            (secrets.token_hex(16), timestamp, digest(token.encode())))
        return token

    def guest(self, token_hash):
        with self.lock:
            row = self.db.execute("SELECT id FROM phones WHERE token_hash=?",
                                  (token_hash,)).fetchone()
        if row is None:
            raise unauthorized()
        return row["id"]

    def check_phone(self, phone):
        if phone != OWNER and not self.db.execute(
                "SELECT 1 FROM phones WHERE id=? AND revoked=0 AND token_hash IS NOT NULL",
                (phone,)).fetchone():
            raise unauthorized()

    def folder(self, job):
        return self.root / job["id"]

    def source(self, job):
        return self.folder(job) / "source"

    def result(self, job, name, refine=False):
        if refine:
            return self.folder(job) / f'refine-{job["lease"]}-{name}'
        return self.folder(job) / f'{job["attempts"]}-{name}'

    def published(self, job, name):
        return self.result(job, name, job["refine_state"] == "finished")

    def pass_preset(self, job):
        request = json.loads(job["request"])
        if job["state"] != "ready" and request.get("progressive"):
            return "fast"
        return request["preset"]

    def recover(self):
        jobs = {job["id"]: job for job in self.db.execute("SELECT * FROM jobs")}
        links = {}
        for link in self.db.execute("SELECT job_id, filename FROM links"):
            links.setdefault(link["job_id"], set()).add(link["filename"])
        for folder in self.root.iterdir():
            job = jobs.get(folder.name)
            if not job:
                shutil.rmtree(folder)
                continue
            keep = {"source"}
            if job["state"] == "ready":
                keep.update(self.published(job, name).name for name in RESULTS)
            if job["state"] == "running":
                keep.update(self.result(job, name).name for name in RESULTS)
            if job["refine_state"] == "running":
                keep.update(self.result(job, name, refine=True).name for name in RESULTS)
            keep.update(links.get(job["id"], ()))
            for path in folder.iterdir():
                if path.name not in keep:
                    path.unlink()
            source = self.source(job)
            if job["state"] == "uploading" and source.exists():
                with source.open("r+b") as file:
                    length = os.fstat(file.fileno()).st_size
                    if length < job["offset"]:
                        raise RuntimeError("Source shorter than its committed offset")
                    if length > job["offset"]:
                        file.truncate(job["offset"])
                        os.fsync(file.fileno())
                    checksum = hashlib.sha256()
                    for part in iter(lambda: file.read(PUMP), b""):
                        checksum.update(part)
                    self.source_hashes[job["id"]] = checksum
            elif job["state"] == "uploading" and job["offset"]:
                raise RuntimeError("Committed source is missing")
        if any(not self.folder(job).is_dir() for job in jobs.values()):
            raise RuntimeError("Committed job directory is missing")

    def requeue(self, job, timestamp, code, message, outcome=None, permanent=False):
        if job["refine_state"] == "running":
            yielded = outcome == "yield"
            pending = yielded or (not permanent and job["refine_attempts"] < 3)
            with self.db:
                self.db.execute("""
                    UPDATE jobs SET refine_state=?, refine_attempts=refine_attempts-?,
                        expires=NULL, stage=NULL, outcome=?, updated=? WHERE id=?
                """, ("queued" if pending else None, int(yielded), outcome, timestamp, job["id"]))
            for name in RESULTS:
                self.result(job, name, refine=True).unlink(missing_ok=True)
            return
        state = "failed" if permanent or job["attempts"] >= 3 else "queued"
        with self.db:
            self.db.execute("""
                UPDATE jobs SET state=?, expires=NULL, stage=NULL, outcome=?,
                    error=?, message=?, updated=? WHERE id=?
            """, (state, outcome, code, message, timestamp, job["id"]))
        for name in RESULTS:
            self.result(job, name).unlink(missing_ok=True)

    def maintain(self):
        with self.lock:
            timestamp = now()
            expired = self.db.execute(
                """SELECT * FROM jobs
                   WHERE (state='running' OR refine_state='running') AND expires<=?""", (timestamp,)
            ).fetchall()
            for job in expired:
                if job["outcome"] == "yield_requested":
                    self.requeue(job, timestamp, None, None, "yield")
                else:
                    self.requeue(job, timestamp, "lease_expired",
                                 "Pekerja terputus saat membuat model.")
            terminal = self.db.execute("""
                SELECT * FROM jobs WHERE state IN ('ready','failed') AND updated<=?
                    AND (refine_state IS NULL OR refine_state='finished')
            """, (timestamp - self.args.retention_seconds,)).fetchall()
            for job in terminal:
                self.source(job).unlink(missing_ok=True)
            abandoned = self.db.execute(
                """SELECT * FROM jobs WHERE state='uploading' AND updated<=?
                    AND NOT EXISTS (SELECT 1 FROM phones WHERE id=jobs.phone AND revoked=1)""",
                (timestamp - self.args.upload_seconds,)).fetchall()
            for job in abandoned:
                self.remove(job)
            expired_links = self.db.execute("""
                SELECT links.* FROM links JOIN jobs ON jobs.id=links.job_id
                LEFT JOIN phones ON phones.id=jobs.phone
                WHERE links.expires<=? OR phones.revoked=1
            """, (timestamp,)).fetchall()
            for link in expired_links:
                self.end_link(link["job_id"], link["kind"])

    def remove(self, job):
        with self.db:
            self.db.execute("DELETE FROM links WHERE job_id=?", (job["id"],))
            self.db.execute("DELETE FROM jobs WHERE id=?", (job["id"],))
        self.source_hashes.pop(job["id"], None)
        for kind in ("share", "room"):
            self.link_versions.pop((job["id"], kind), None)
        shutil.rmtree(self.folder(job))

    def link(self, job_id, kind):
        return self.db.execute("SELECT * FROM links WHERE job_id=? AND kind=?",
                               (job_id, kind)).fetchone()

    def end_link(self, job_id, kind):
        link = self.link(job_id, kind)
        if link is not None:
            with self.db:
                self.db.execute("DELETE FROM links WHERE job_id=? AND kind=?", (job_id, kind))
            (self.root / job_id / link["filename"]).unlink(missing_ok=True)

    def publish_link(self, job, kind, temp):
        timestamp = now()
        prior = self.link(job["id"], kind)
        token = (prior["token"] if prior and (prior["expires"] is None or prior["expires"] > timestamp)
                 else secrets.token_urlsafe(32))
        expires = timestamp + ROOM_SECONDS if kind == "room" else None
        target = self.folder(job) / ("link-" + secrets.token_hex(16) + ".glb")
        moved = False
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.check_phone(job["phone"])
                temp.replace(target)
                moved = True
                sync_dir(target.parent)
                self.db.execute("""
                    INSERT INTO links(job_id, kind, token, token_hash, filename, expires)
                    VALUES(?,?,?,?,?,?)
                    ON CONFLICT(job_id,kind) DO UPDATE SET token=excluded.token, token_hash=excluded.token_hash,
                        filename=excluded.filename, expires=excluded.expires
                """, (job["id"], kind, token, digest(token.encode()), target.name, expires))
        except Exception:
            if moved:
                target.unlink(missing_ok=True)
            raise
        key = (job["id"], kind)
        self.link_versions[key] = self.link_versions.get(key, 0) + 1
        if prior:
            (target.parent / prior["filename"]).unlink(missing_ok=True)
        return "/s/" + token

    def public_link(self, token, model):
        with self.lock:
            link = self.db.execute("""
                SELECT links.*, jobs.request FROM links JOIN jobs ON jobs.id=links.job_id
                LEFT JOIN phones ON phones.id=jobs.phone
                WHERE links.token_hash=? AND (links.expires IS NULL OR links.expires>?)
                    AND (jobs.phone=? OR (phones.revoked=0 AND phones.token_hash IS NOT NULL))
            """, (digest(token.encode()), now(), OWNER)).fetchone()
            if link is None or not hmac.compare_digest(link["token"], token):
                return None
            if model:
                return (self.root / link["job_id"] / link["filename"]).open("rb")
            return json.loads(link["request"])["name"]

    def job(self, job_id, phone=OWNER, *, own=False):
        job = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if job is None or ((own or phone != OWNER) and job["phone"] != phone):
            raise Error(404, "not_found", "Job not found")
        return job

    def active(self, job, lease, outcome=None):
        if not job["lease"] or not hmac.compare_digest(job["lease"].encode(), lease.encode()):
            raise stale()
        if outcome is not None and job["outcome"] == outcome:
            return False
        if (job["state"] != "running" and job["refine_state"] != "running"
                or job["expires"] <= now()):
            raise stale()
        return True

    def first_pass_waits(self):
        return self.db.execute("SELECT 1 FROM jobs WHERE state='queued' LIMIT 1").fetchone() is not None

    def object(self, job):
        fields = ("id", "state", "stage", "bytes", "offset", "attempts",
                  "error", "message", "created", "updated")
        request = json.loads(job["request"])
        result = {field: job[field] for field in fields}
        result.update({key: request[key] for key in ("name", "type", "preset")})
        result["revision"] = revision(job)
        result["refining"] = job["refine_state"] in {"queued", "running"}
        # NaN is not JSON; one bad metrics file must not break the phone's whole job list.
        result["metrics"] = (json.loads(self.published(job, "metrics.json").read_bytes(),
                                        parse_constant=lambda _: None)
                             if job["state"] == "ready" else None)
        if job["state"] == "queued":
            result["ahead"] = self.db.execute("""
                SELECT (SELECT COUNT(*) FROM jobs WHERE state='running')
                     + (SELECT COUNT(*) FROM jobs WHERE state='queued' AND (arrived,id)<(?,?))
            """, (job["arrived"], job["id"])).fetchone()[0]
        return result

    def space(self, extra, budget=True, guest=False):
        projected = extra + self.reserved
        if shutil.disk_usage(self.root).free - projected < self.args.free_bytes:
            raise no_space()
        if not budget:
            return
        # The reservation covers temporary files. Unfinished sources count at their announced size.
        total = self.db.execute("SELECT COALESCE(SUM(bytes-offset),0) FROM jobs "
                                "WHERE state='uploading'").fetchone()[0]
        for folder in self.root.iterdir():
            for path in folder.iterdir():
                if not path.name.startswith(".result-"):
                    total += path.stat().st_size
        # An announced upload already counts, so guests must leave a quarter for the owner.
        if total + projected > self.args.store_bytes * (0.75 if guest else 1):
            raise no_space()

    def create(self, body, phone=OWNER):
        if set(body) - {"progressive"} != {"key", "name", "type", "preset", "sizes"}:
            raise bad("Expected key, name, type, preset and sizes")
        if "progressive" in body and type(body["progressive"]) is not bool:
            raise bad("Invalid progressive option")
        key, name, kind, preset, sizes = (body[k] for k in
                                           ("key", "name", "type", "preset", "sizes"))
        if not all(isinstance(x, str) and x.strip() for x in (key, name, kind, preset)):
            raise bad("Expected nonempty strings")
        if kind not in ("video", "photos") or preset not in MODEL_LIMIT:
            raise bad("Invalid type or preset")
        if (not isinstance(sizes, list) or not sizes
                or any(type(n) is not int or n <= 0 for n in sizes)
                or (kind == "video" and len(sizes) != 1)):
            raise bad("Invalid file sizes")
        total = sum(sizes)
        if total > 2 * (1 << 30) or len(sizes) > 120:
            raise Error(413, "job_too_large", "Job exceeds size or photo limit")
        request = json.dumps(body, sort_keys=True)
        with self.lock:
            self.check_phone(phone)
            job = self.db.execute("SELECT * FROM jobs WHERE phone=? AND key=?",
                                  (phone, key)).fetchone()
            if job:
                if job["request"] != request:
                    raise Error(409, "key_conflict", "Key belongs to a different request")
                return 200, dict(id=job["id"], offset=job["offset"], chunk_bytes=CHUNK)
            timestamp = now()
            if phone != OWNER:
                daily = self.db.execute("""
                    SELECT COUNT(*) FROM guest_creations WHERE phone=? AND created>?
                """, (phone, timestamp - DAY)).fetchone()[0]
                everyone = self.db.execute("SELECT COUNT(*) FROM guest_creations WHERE created>?",
                                           (timestamp - DAY,)).fetchone()[0]
                if daily >= GUEST_DAILY or everyone >= ALL_GUESTS_DAILY:
                    raise Error(429, "daily_limit", "Daily job limit reached")
            self.space(total, guest=phone != OWNER)
            job_id = secrets.token_hex(16)
            folder = self.root / job_id
            folder.mkdir(mode=0o700)
            sync_dir(self.root)
            with self.db:
                self.db.execute("""
                    INSERT INTO jobs(id,key,request,state,bytes,created,updated,phone)
                    VALUES(?,?,?,'uploading',?,?,?,?)
                """, (job_id, key, request, total, timestamp, timestamp, phone))
                if phone != OWNER:
                    self.db.execute("DELETE FROM guest_creations WHERE created<=?", (timestamp - DAY,))
                    self.db.execute("INSERT INTO guest_creations VALUES(?,?)", (phone, timestamp))
            return 201, dict(id=job_id, offset=0, chunk_bytes=CHUNK)

    def claim(self, body):
        presets = body.get("presets")
        if (not isinstance(presets, list) or not presets
                or any(not isinstance(p, str) or p not in MODEL_LIMIT for p in presets)):
            raise bad("Expected a list of supported presets")
        with self.lock:
            self.maintain()
            jobs = self.db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY arrived, id")
            job = next((row for row in jobs if self.pass_preset(row) in presets), None)
            if job is None and not self.first_pass_waits():
                jobs = self.db.execute("""
                    SELECT * FROM jobs WHERE refine_state='queued' ORDER BY updated,id
                """)
                job = next((row for row in jobs if self.pass_preset(row) in presets), None)
            if job is None:
                return None
            refine = job["refine_state"] == "queued"
            pass_update = ("refine_state='running', refine_attempts=refine_attempts+1" if refine
                           else "state='running', attempts=attempts+1")
            lease = secrets.token_hex(32)
            timestamp = now()
            with self.db:
                self.db.execute(f"""
                    UPDATE jobs SET {pass_update},
                        lease=?, expires=?, updated=?, stage=NULL, outcome=NULL,
                        error=NULL, message=NULL WHERE id=?
                """, (lease, timestamp + self.args.lease_seconds, timestamp, job["id"]))
            request = json.loads(job["request"])
            return dict(id=job["id"], type=request["type"], sizes=request["sizes"],
                        preset=self.pass_preset(job), lease=lease,
                        attempt=job["refine_attempts" if refine else "attempts"] + 1)

    def check_chunk(self, job, start, end, total, length):
        if start != job["offset"] or job["state"] != "uploading":
            raise Error(409, "wrong_offset", "Unexpected upload offset", offset=job["offset"])
        if (total != job["bytes"] or end != start + length - 1
                or length != min(CHUNK, total - start)):
            raise Error(416, "invalid_range", "Invalid chunk range")

    def append(self, job, data):
        self.space(len(data), budget=False)
        path = self.source(job)
        created = not path.exists()
        with path.open("w+b" if created else "r+b") as file:
            file.seek(job["offset"])
            file.write(data)
            offset = file.tell()
            file.truncate()
            file.flush()
            os.fsync(file.fileno())
        if created:
            sync_dir(path.parent)
        checksum = self.source_hashes.get(job["id"])
        checksum = checksum.copy() if checksum is not None else hashlib.sha256()
        checksum.update(data)
        if offset == job["bytes"]:
            timestamp = now()
            with self.db:
                # Keep arrival order when the system clock moves backward or repeats a tick.
                self.db.execute("""
                    UPDATE jobs SET offset=?, sha256=?, state='queued', updated=?,
                        arrived=MAX(?, COALESCE((SELECT MAX(arrived) + 0.000001 FROM jobs
                                                WHERE state IN ('queued','running')), ?))
                    WHERE id=?
                """, (offset, checksum.hexdigest(), timestamp, timestamp, timestamp, job["id"]))
            self.source_hashes.pop(job["id"], None)
        else:
            with self.db:
                self.db.execute("UPDATE jobs SET offset=?, updated=? WHERE id=?",
                                (offset, now(), job["id"]))
            self.source_hashes[job["id"]] = checksum
        return offset


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def extend_deadline(self):
        with self.server.active_lock:
            for key, (wrapped, _, peer) in self.server.active.items():
                if wrapped is self.connection:
                    self.server.active[key] = (wrapped, time.monotonic()
                                               + self.store.args.request_seconds, peer)
                    break

    def send_error(self, code, message=None, explain=None):
        self.reply(400, dict(error="bad_request", message="Invalid HTTP request"))

    @property
    def store(self):
        return self.server.store

    def reply(self, status, body=None):
        self.send_response(status)
        self.send_header("Connection", "close")
        if getattr(self, "path", None) in ("/v1/redeem", "/v1/register"):
            self.send_header("Cache-Control", "no-store")
            if status == 429:
                self.send_header("Retry-After", str(REDEEM_INTERVAL))
        if body is not None:
            body = json.dumps(body, separators=(",", ":")).encode()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body is not None:
            self.wfile.write(body)

    def length(self, limit):
        values = self.headers.get_all("Content-Length", [])
        if (len(values) != 1 or not re.fullmatch(r"[0-9]{1,12}", values[0])
                or self.headers.get("Transfer-Encoding") is not None):
            raise bad("A valid Content-Length is required")
        size = int(values[0])
        if size > limit:
            raise Error(413, "body_too_large", "Request body exceeds the size limit")
        return size

    def read(self, length):
        data = self.rfile.read(length)
        if len(data) != length:
            raise bad("Incomplete request body")
        return data

    def json(self, limit=16 * 1024):
        try:
            body = json.loads(self.read(self.length(limit)))
        except (ValueError, RecursionError):
            raise bad("Invalid JSON") from None
        if not isinstance(body, dict):
            raise bad("Expected a JSON object")
        return body

    def hash_header(self, name):
        value = self.headers.get(name, "").lower()
        if not re.fullmatch(r"[a-f0-9]{64}", value):
            raise bad(f"Invalid {name}")
        return value

    def upload(self, job_id, phone):
        match = re.fullmatch(r"bytes ([0-9]{1,12})-([0-9]{1,12})/([0-9]{1,12})",
                             self.headers.get("Content-Range", ""))
        if not match:
            raise Error(416, "invalid_range", "Expected a valid Content-Range")
        start, end, total = map(int, match.groups())
        length = self.length(CHUNK)
        expected = self.hash_header("X-Chunk-SHA256")
        with self.store.lock:
            self.store.check_chunk(self.store.job(job_id, phone), start, end, total, length)
        slots = self.store.owner_chunks if phone == OWNER else self.store.chunk_slots
        if not slots.acquire(timeout=CHUNK_WAIT):
            raise Error(503, "upload_busy", "Upload capacity reached, please try again")
        try:
            with self.store.lock:
                self.store.check_phone(phone)
                self.store.check_chunk(self.store.job(job_id, phone), start, end, total, length)
            chunk = bytearray(length)
            if self.rfile.readinto(chunk) != length:
                raise bad("Incomplete request body")
            if not hmac.compare_digest(digest(chunk), expected):
                raise Error(400, "bad_hash", "Chunk hash does not match")
            with self.store.lock:
                self.store.check_phone(phone)
                job = self.store.job(job_id, phone)
                self.store.check_chunk(job, start, end, total, length)
                offset = self.store.append(job, chunk)
        finally:
            chunk = None
            slots.release()
        self.reply(200, dict(offset=offset))

    def download(self, file, source_hash=None, model_revision=None):
        with file:
            model = source_hash is None
            if model:
                checksum = hashlib.sha256()
                for data in iter(lambda: file.read(PUMP), b""):
                    checksum.update(data)
                file.seek(0)
            self.send_response(200)
            self.send_header("Connection", "close")
            self.send_header("Content-Length", str(os.fstat(file.fileno()).st_size))
            self.send_header("Content-Type", "model/gltf-binary" if model else
                             "application/octet-stream")
            if model:
                self.send_header("ETag", f'"{checksum.hexdigest()}"')
                self.send_header("X-Model-Revision", str(model_revision))
            else:
                self.send_header("X-Content-SHA256", source_hash)
            self.end_headers()
            for data in iter(lambda: file.read(PUMP), b""):
                self.wfile.write(data)
                self.extend_deadline()

    def put_file(self, job_id, name, *, lease=None, phone=OWNER):
        expected = self.hash_header("X-Content-SHA256")
        store = self.store
        link = lease is None
        model = link or name == "model.glb"
        with store.lock:
            job = store.job(job_id, phone, own=link)
            if link:
                if job["state"] != "ready":
                    raise Error(404, "not_found", "Model is not ready")
                limit = SHARE_LIMIT
                key = (job_id, name)
                link_version = store.link_versions.get(key, 0)
            else:
                store.active(job, lease)
                limit = MODEL_LIMIT[store.pass_preset(job)] if model else MIB
            length = self.length(limit)
            if not length:
                raise bad("Result is empty")
            # A full upload quota must not discard a finished reconstruction.
            store.space(length, budget=link, guest=link and phone != OWNER)
            temp = store.folder(job) / (".result-" + secrets.token_hex(16))
            file = temp.open("xb")
            store.reserved += length
        committed = False
        try:
            checksum = hashlib.sha256()
            remaining = length
            header = None
            with file:
                while remaining:
                    part = self.read(min(PUMP, remaining))
                    header = header or part[:12]
                    file.write(part)
                    checksum.update(part)
                    remaining -= len(part)
                if not hmac.compare_digest(checksum.hexdigest(), expected):
                    raise Error(400, "bad_hash", "Result hash does not match")
                # The phone applies the same check and would download a bad model forever.
                if model and (
                        length < 20 or header != struct.pack("<4sII", b"glTF", 2, length)):
                    raise bad("Result is not a GLB 2.0 file")
                file.flush()
                os.fsync(file.fileno())
            with store.lock:
                job = store.job(job_id, phone, own=link)
                if link:
                    if store.link_versions.get(key, 0) != link_version:
                        store.check_phone(phone)
                        raise Error(409, "link_changed", "Link changed during upload")
                    response = dict(path=store.publish_link(job, name, temp))
                else:
                    store.active(job, lease)
                    target = store.result(job, name, job["refine_state"] == "running")
                    temp.replace(target)
                    sync_dir(target.parent)
                    response = dict(ok=True)
                store.reserved -= length
                committed = True
        finally:
            with store.lock:
                if not committed:
                    store.reserved -= length
                temp.unlink(missing_ok=True)
        self.reply(200, response)

    def worker_post(self, job_id, lease, action):
        if action in {"heartbeat", "fail"}:
            body = self.json()
        else:
            body = {}
        if action == "heartbeat":
            stage = body.get("stage")
            if stage is not None and (not isinstance(stage, str) or stage not in STAGES):
                raise bad("Invalid stage")
        if action == "fail":
            permanent, code, message = (body.get(k) for k in ("permanent", "code", "message"))
            if (type(permanent) is not bool or not isinstance(code, str) or not code
                    or not isinstance(message, str) or not message):
                raise bad("Invalid failure report")
        store = self.store
        response = dict(ok=True)
        with store.lock:
            job = store.job(job_id)
            if store.active(job, lease, action if action != "heartbeat" else None):
                timestamp = now()
                refine = job["refine_state"] == "running"
                if action == "heartbeat":
                    outcome = job["outcome"]
                    # Recovery must see the request even after the first-pass queue drains.
                    if refine and (outcome == "yield_requested" or store.first_pass_waits()):
                        outcome = "yield_requested"
                        response["yield"] = True
                    with store.db:
                        store.db.execute("""
                            UPDATE jobs SET expires=?, stage=COALESCE(?,stage), updated=?, outcome=? WHERE id=?
                        """, (timestamp + store.args.lease_seconds, stage, timestamp, outcome, job_id))
                elif action == "finish":
                    if not all(store.result(job, name, refine).is_file() for name in RESULTS):
                        raise Error(409, "missing_results", "Both results are required")
                    try:
                        metrics = json.loads(store.result(job, "metrics.json", refine).read_bytes())
                    except (ValueError, RecursionError):
                        raise bad("Invalid metrics JSON") from None
                    if not isinstance(metrics, dict):
                        raise bad("Expected a metrics object")
                    request = json.loads(job["request"])
                    next_pass = None
                    if refine:
                        next_pass = "finished"
                    elif request.get("progressive") and request["preset"] != "fast":
                        next_pass = "queued"
                    # Both files are durable before the database points readers to the new revision.
                    with store.db:
                        store.db.execute("""
                            UPDATE jobs SET state='ready', refine_state=?, expires=NULL, outcome='finish',
                                updated=? WHERE id=?
                        """, (next_pass, timestamp, job_id))
                    if refine:
                        for name in RESULTS:
                            store.result(job, name).unlink(missing_ok=True)
                elif action == "yield":
                    if not refine:
                        raise bad("Only refinement may yield")
                    store.requeue(job, timestamp, None, None, "yield")
                else:
                    store.requeue(job, timestamp, code, message, "fail", permanent)
        self.reply(200, response)

    def list_jobs(self, phone):
        store = self.store
        with store.lock:
            order = " ORDER BY created DESC, id DESC"
            if phone == OWNER:
                rows = store.db.execute("SELECT id FROM jobs" + order)
            else:
                rows = store.db.execute("SELECT id FROM jobs WHERE phone=?" + order, (phone,))
            ids = [row[0] for row in rows]
        self.send_response(200)
        self.send_header("Connection", "close")
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"[")
        separator = b""
        for job_id in ids:
            with store.lock:
                job = store.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
                if job is None:
                    continue
                result = store.object(job)
            self.wfile.write(separator + json.dumps(result, separators=(",", ":")).encode())
            separator = b","
        self.wfile.write(b"]")

    def route(self):
        method = self.command
        path = self.path
        if path == "/s" or path.startswith("/s/"):
            raise Error(404, "not_found", "Endpoint not found")
        if path == "/v1/redeem" and method == "POST":
            body = self.json(256)
            self.store.take_redeem_slot()
            if set(body) != {"code"}:
                raise bad("Expected code")
            return self.reply(201, dict(token=self.store.redeem(body["code"])))
        if path == "/v1/register" and method == "POST" and self.store.args.open_registration:
            self.store.take_redeem_slot()
            return self.reply(201, dict(token=self.store.register()))
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            raise unauthorized()
        token = auth[7:]
        supplied = digest(token.encode())
        matches = [role for role, token_hash in self.server.tokens.items()
                   if hmac.compare_digest(supplied, token_hash)]
        phone = OWNER
        if matches:
            role = matches[0]
        else:
            if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
                raise unauthorized()
            phone = self.store.guest(supplied)
            role = "phone"
        # Unauthenticated requests, including their drain, keep the short idle deadline.
        self.extend_deadline()
        if path == "/v1/health" and method == "GET":
            return self.reply(200, dict(ok=True))
        match = re.fullmatch(
            r"/v1/jobs/([a-f0-9]{32})(?:/(source|model\.glb|heartbeat|finish|fail|yield|share|room|"
            r"results/model\.glb|results/metrics\.json))?", path)
        routes = {
            ("GET", "job"): "phone", ("DELETE", "job"): "phone",
            ("PUT", "source"): "phone", ("GET", "model.glb"): "phone",
            ("GET", "source"): "worker", ("POST", "heartbeat"): "worker",
            ("POST", "finish"): "worker", ("POST", "fail"): "worker",
            ("POST", "yield"): "worker",
            ("PUT", "results/model.glb"): "worker", ("PUT", "results/metrics.json"): "worker",
            ("PUT", "share"): "phone", ("PUT", "room"): "phone", ("DELETE", "share"): "phone",
        }
        job_id, action = match.groups() if match else (None, None)
        if match:
            action = action or "job"
            required = routes.get((method, action))
        elif path == "/v1/jobs" and method in {"GET", "POST"}:
            required = "phone"
        elif path == "/v1/claim" and method == "POST":
            required = "worker"
        else:
            required = None
        if not required:
            raise Error(404, "not_found", "Endpoint not found")
        if role != required:
            raise Error(403, "forbidden", "Token role cannot access this endpoint")
        store = self.store
        if not match:
            if path == "/v1/claim":
                result = store.claim(self.json())
                return self.reply(204 if result is None else 200, result)
            if method == "POST":
                return self.reply(*store.create(self.json(), phone))
            return self.list_jobs(phone)
        if action == "source" and method == "PUT":
            return self.upload(job_id, phone)
        if action in {"share", "room"} and method == "PUT":
            return self.put_file(job_id, action, phone=phone)
        lease = self.headers.get("X-Lease", "")
        if role == "worker":
            if method == "PUT":
                return self.put_file(job_id, action.split("/")[1], lease=lease)
            if method == "POST":
                return self.worker_post(job_id, lease, action)
        with store.lock:
            job = store.job(job_id, phone, own=action == "share")
            if action == "job":
                if method == "DELETE":
                    store.maintain()
                    store.check_phone(phone)
                    job = store.job(job_id, phone)
                    if job["state"] == "running":
                        raise Error(409, "job_running", "Job is running")
                    store.remove(job)
                else:
                    result = store.object(job)
            elif action == "source":
                store.active(job, lease)
                file = store.source(job).open("rb")
            elif action == "model.glb":
                if job["state"] != "ready":
                    raise Error(404, "not_found", "Model is not ready")
                file = store.published(job, action).open("rb")
            elif action == "share":
                store.check_phone(phone)
                key = (job_id, action)
                store.link_versions[key] = store.link_versions.get(key, 0) + 1
                store.end_link(job_id, action)
        if method == "DELETE":
            return self.reply(204)
        if action == "job":
            return self.reply(200, result)
        if action == "source":
            return self.download(file, source_hash=job["sha256"])
        return self.download(file, model_revision=revision(job))

    def do_GET(self):
        try:
            self.route()
        except Error as error:
            self.reply(error.status, error.body)
        except (OSError, sqlite3.OperationalError) as error:
            if (getattr(error, "errno", None) in (28, 122)
                    or str(error) == "database or disk is full"):
                failure = no_space()
                self.reply(failure.status, failure.body)
            elif not isinstance(error, (TimeoutError, ConnectionError, ssl.SSLError)):
                raise

    do_POST = do_PUT = do_DELETE = do_GET


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, args):
        self.store = Store(args)
        self.tokens = {role: (args.data / f"{role}.sha256").read_text().strip()
                       for role in ("phone", "worker")}
        if (len(set(self.tokens.values())) != 2
                or not all(re.fullmatch(r"[a-f0-9]{64}", v) for v in self.tokens.values())):
            raise ValueError("Invalid role token digests")
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.load_cert_chain(args.data / "tls" / "tls.crt", args.data / "tls" / "tls.priv")
        self.active = {}
        self.active_lock = threading.Lock()
        self.next_maintenance = 0
        super().__init__((args.bind, args.port), Handler)

    def process_request(self, request, address):
        with self.active_lock:
            clients = self.store.args.clients
            same = sum(peer == address[0] for _, _, peer in self.active.values())
            if len(self.active) >= clients or same >= max(1, clients - SPARE_CLIENTS):
                self.shutdown_request(request)
                return
            self.active[request] = (request, time.monotonic() + self.store.args.idle_seconds, address[0])
        try:
            super().process_request(request, address)
        except Exception:
            with self.active_lock:
                self.active.pop(request, None)
            raise

    def process_request_thread(self, request, address):
        try:
            request.settimeout(self.store.args.idle_seconds)
            with self.active_lock:
                wrapped = self.context.wrap_socket(request, server_side=True,
                                                   do_handshake_on_connect=False)
                self.active[request] = (wrapped, *self.active[request][1:])
            with wrapped:
                wrapped.do_handshake()
                self.finish_request(wrapped, address)
                self.drain(wrapped)
        except (OSError, Error):
            pass
        except Exception:
            self.handle_error(request, address)
        finally:
            self.shutdown_request(request)
            with self.active_lock:
                self.active.pop(request, None)

    def drain(self, request):
        # Closing with unread body bytes sends RST, which destroys an early error reply.
        request.shutdown(socket.SHUT_WR)
        left = DRAIN
        while left > 0:
            data = request.recv(PUMP)
            if not data:
                break
            left -= len(data)

    def handle_error(self, request, address):
        print("Request failed", flush=True)

    def service_actions(self):
        current = time.monotonic()
        with self.active_lock:
            for request, deadline, _ in self.active.values():
                if current >= deadline:
                    try:
                        request.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
        if current >= self.next_maintenance:
            # An fsync in a request must not hold up accept or timeouts.
            if self.store.lock.acquire(blocking=False):
                try:
                    self.store.maintain()
                except (OSError, sqlite3.Error):
                    print("Maintenance failed", flush=True)
                finally:
                    self.store.lock.release()
                self.next_maintenance = current + min(1, self.store.args.lease_seconds / 2)


class SharePage:
    def __init__(self):
        self.template = Path(__file__).with_name("viewer.html").read_bytes()
        script, style = (self.hash_block(tag) for tag in (b"script", b"style"))
        self.csp = ("default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                    f"form-action 'none'; script-src {script}; style-src {style}; connect-src 'self'")

    def hash_block(self, tag):
        block = self.template.split(b"<" + tag + b">", 1)[1].split(b"</" + tag + b">", 1)[0]
        return "'sha256-" + base64.b64encode(hashlib.sha256(block).digest()).decode("ascii") + "'"

    def render(self, name):
        return self.template.replace(b"{{NAME}}", escape(name).encode("utf-8", "replace"))


class ShareHandler(BaseHTTPRequestHandler):
    ended_page = ('<!doctype html><html lang="id"><meta charset="utf-8">'
                  '<meta name="viewport" content="width=device-width, initial-scale=1">'
                  '<title>Tautan berakhir</title><p>Tautan ini sudah berakhir.</p>').encode()

    def log_message(self, *_):
        pass

    def headers_for(self, status, mime, size):
        if self.request_version == "HTTP/0.9":
            self.request_version = "HTTP/1.0"
        self.send_response(status)
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Robots-Tag", "noindex")
        if mime == "text/html; charset=utf-8":
            self.send_header("Content-Security-Policy", self.server.page.csp)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.end_headers()

    def html(self, status, body):
        self.headers_for(status, "text/html; charset=utf-8", len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_error(self, code, message=None, explain=None):
        self.html(404, self.ended_page)

    def do_GET(self):
        match = re.fullmatch(r"/s/([a-zA-Z0-9_-]{43})(/model\.glb)?", self.path)
        if match is None or self.requestline.split()[1] != self.path:
            return self.send_error(404)
        token, model = match.groups()
        content = self.server.store.public_link(token, model)
        if content is None:
            return self.send_error(404)
        if not model:
            return self.html(200, self.server.page.render(content))
        # Shows whether a viewer came for the model at all. The address stays out of the log: it is the key.
        print("Model", self.command, repr(self.headers.get("User-Agent", "")[:80]), flush=True)
        with content:
            self.headers_for(200, "model/gltf-binary", os.fstat(content.fileno()).st_size)
            if self.command == "HEAD":
                return
            for data in iter(lambda: content.read(PUMP), b""):
                self.wfile.write(data)
                self.server.extend(self.request)

    do_HEAD = do_GET  # viewers may ask for the size first


class ShareServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    request_queue_size = SHARE_CLIENTS

    def __init__(self, args, store):
        self.store = store
        self.page = SharePage()
        self.active = {}
        self.active_lock = threading.Lock()
        super().__init__((args.bind, args.share_port), ShareHandler)

    def extend(self, request):
        with self.active_lock:
            _, latest = self.active[request]
            self.active[request] = (min(time.monotonic() + SHARE_TIMEOUT, latest), latest)

    def process_request(self, request, address):
        with self.active_lock:
            if len(self.active) >= SHARE_CLIENTS:
                self.shutdown_request(request)
                return
            started = time.monotonic()
            self.active[request] = (started + SHARE_TIMEOUT, started + SHARE_TOTAL_SECONDS)
        request.settimeout(SHARE_TIMEOUT)
        try:
            super().process_request(request, address)
        except Exception:
            with self.active_lock:
                self.active.pop(request, None)
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            with self.active_lock:
                self.active.pop(request, None)

    def handle_error(self, request, address):
        pass

    def service_actions(self):
        timestamp = time.monotonic()
        with self.active_lock:
            for request, (deadline, _) in self.active.items():
                if timestamp >= deadline:
                    try:
                        request.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--share-port", type=int, help="Enable the separate plain HTTP share listener")
    parser.add_argument("--lease-seconds", type=float, default=300)
    parser.add_argument("--retention-seconds", type=float, default=48 * 3600)
    parser.add_argument("--upload-seconds", type=float, default=7 * 24 * 3600)
    parser.add_argument("--idle-seconds", type=float, default=10)
    parser.add_argument("--request-seconds", type=float, default=900)
    parser.add_argument("--store-bytes", type=int, default=12 * (1 << 30))
    parser.add_argument("--free-bytes", type=int, default=10 * (1 << 30))
    parser.add_argument("--clients", type=int, default=32)
    parser.add_argument("--open-registration", action="store_true",
                        help="Let any phone with the app register itself, within daily limits")
    args = parser.parse_args()
    if (min(args.lease_seconds, args.idle_seconds, args.request_seconds,
            args.upload_seconds, args.store_bytes, args.clients) <= 0
            or min(args.free_bytes, args.retention_seconds) < 0):
        parser.error("Invalid limits")
    os.umask(0o077)
    with Server(args) as server:
        share = ShareServer(args, server.store) if args.share_port is not None else None
        try:
            print(f"HTTPS listening on port {server.server_port}", flush=True)
            if share:
                print(f"Share HTTP listening on port {share.server_port}", flush=True)
                threading.Thread(target=share.serve_forever, args=(0.1,), daemon=True).start()
            server.serve_forever(poll_interval=0.1)
        finally:
            if share:
                share.server_close()


if __name__ == "__main__":
    main()
