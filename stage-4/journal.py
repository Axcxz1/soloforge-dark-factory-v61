"""One durable record per completed request, shared by replay and retries."""

import base64
import hmac
import json
import os
import sqlite3
import struct
import zlib

from fleet import Fleet
from validation import Error, encode, fields, require


# All default instances interoperate. Operators can provision a private key
# across a trust domain when transporting a backup outside a test network.
TRANSFER_KEY = os.environ.get("EXPOSURE_TRANSFER_KEY", "exposure/transfer/v1").encode()
FORMAT = "exposure-4"
DOMAIN = b"exposure-4\0"
DOMAINS = {"exposure-1": b"", "exposure-2": b"exposure-2\0",
           "exposure-3": b"exposure-3\0", FORMAT: DOMAIN}
LENGTH = struct.Struct(">I")
INSERT = "INSERT INTO journal(caller, k, record) VALUES (?,?,?)"


def pack(meta, payload):
    return zlib.compress(encode(meta) + b"\n" + payload, 1)


def unpack(record):
    info, body = zlib.decompress(record).split(b"\n", 1)
    return json.loads(info), body


def replay(fleet, meta, payload):
    caller, key, fingerprint, status, action, day, detail = meta
    if action == "reset":
        return Fleet(json.loads(payload))
    if action == "floor":
        fleet.floor = day
    if action == "knowledge_floor":
        fleet.knowledge_floor = day
    if status in (200, 201):
        # The day suffices for a plan. Its (possibly very large) original
        # response is still in the journal, ready for an exact retry.
        result = None if action == "plan" else json.loads(payload)
        if action in ("scan", "change"):
            for item in result["deployment"]["packages"]:
                item.setdefault("ecosystem", "plain")
        elif action in ("release", "publish", "flag"):
            item = result["release" if action == "release" else "advisory"]
            item.setdefault("ecosystem", "plain")
            if action != "release":
                item.setdefault("amended_day", None)
                item.setdefault("withdrawn_day", None)
        fleet.apply(action, day, result, detail)
    return fleet


def records(raw):
    cursor = 0
    while cursor < len(raw):
        length, = LENGTH.unpack_from(raw, cursor)
        cursor += LENGTH.size
        require(0 < length <= len(raw) - cursor)
        record = raw[cursor:cursor + length]
        cursor += length
        yield record


class Export:
    """Incrementally encode whole 3-byte groups. Pad only when exporting."""

    def __init__(self):
        self.encoded = bytearray()
        self.tail = b""
        self.mac = hmac.new(TRANSFER_KEY, DOMAIN, "sha256")
        self.cached = None

    def append(self, record):
        block = self.tail + LENGTH.pack(len(record)) + record
        whole = len(block) // 3 * 3
        chunk = base64.b64encode(block[:whole])
        self.encoded.extend(chunk)
        self.mac.update(chunk)
        self.tail = block[whole:]
        self.cached = None

    def document(self):
        if self.cached is None:
            mac = self.mac.copy()
            tail = base64.b64encode(self.tail)
            mac.update(tail)
            self.cached = b"".join((b'{"format":"exposure-4","data":"', self.encoded, tail,
                                    b'","tag":"', mac.hexdigest().encode(), b'"}'))
        return self.cached


class Journal:
    """Call under the service lock. No response precedes the SQLite commit."""

    def __init__(self, filename):
        db = self.db = sqlite3.connect(filename, check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS journal (
            seq INTEGER PRIMARY KEY, caller TEXT NOT NULL, k TEXT NOT NULL,
            record BLOB NOT NULL, UNIQUE(caller, k))""")
        self.stream = Export()
        self.fleet = Fleet()
        for record, in db.execute("SELECT record FROM journal ORDER BY seq"):
            meta, body = unpack(record)
            self.fleet = replay(self.fleet, meta, body)
            self.stream.append(record)

    def lookup(self, caller, key):
        row = self.db.execute("SELECT record FROM journal WHERE caller=? AND k=?",
                              (caller, key)).fetchone()
        if row:
            meta, body = unpack(row[0])
            return meta[2], meta[3], body

    def commit(self, meta, payload, result):
        record = pack(meta, payload)
        with self.db:
            self.db.execute(INSERT, (meta[0], meta[1], record))
        self.stream.append(record)
        _, _, _, status, action, day, detail = meta
        if status in (200, 201):
            self.fleet.apply(action, day, result, detail)

    def reset(self, config):
        fresh = Fleet(config)
        record = pack(["", "", "", 204, "reset", 0, None], encode(config))
        with self.db:
            self.db.execute("DELETE FROM journal")
            self.db.execute(INSERT, ("", "", record))
        self.fleet = fresh
        self.stream = Export()
        self.stream.append(record)

    def export(self):
        return self.stream.document()

    def restore(self, doc):
        fields(doc, "format data tag")
        require(type(doc["format"]) is str and doc["format"] in DOMAINS)
        require(type(doc["data"]) is str and type(doc["tag"]) is str)
        try:
            data = doc["data"].encode("ascii")
            mac = hmac.new(TRANSFER_KEY, DOMAINS[doc["format"]], "sha256")
            mac.update(data)
            tag = mac.hexdigest().encode()
            require(hmac.compare_digest(tag, doc["tag"].encode("ascii")))
            raw = base64.b64decode(data, validate=True)
            del data
            stream = Export()
            # Replay into a separate projection while replacing the journal
            # in a single transaction. Any bad frame rolls the whole swap back.
            fresh = None
            with self.db:
                self.db.execute("DELETE FROM journal")
                for record in records(raw):
                    meta, body = unpack(record)
                    require((fresh is None) == (meta[4] == "reset"))
                    fresh = replay(fresh, meta, body)
                    stream.append(record)
                    self.db.execute(INSERT, (meta[0], meta[1], record))
                # Legacy floors apply to different queries. Preserve both
                # markers when a stage 3 backup already includes a stage 2 one.
                kind = {"exposure-2": "floor", "exposure-3": "knowledge_floor"}.get(doc["format"])
                if kind and fresh is not None:
                    meta = ["", kind, "", 204, kind, fresh.day, None]
                    marker = pack(meta, b"")
                    replay(fresh, meta, b"")
                    self.db.execute(INSERT, ("", kind, marker))
                    stream.append(marker)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, struct.error,
                sqlite3.IntegrityError, RecursionError, zlib.error, StopIteration, OverflowError):
            raise Error() from None
        self.fleet = fresh or Fleet()
        self.stream = stream
