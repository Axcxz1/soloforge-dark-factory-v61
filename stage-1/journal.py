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
LENGTH = struct.Struct(">I")
INSERT = "INSERT INTO journal(caller, k, record) VALUES (?,?,?)"


def pack(meta, payload):
    return zlib.compress(encode(meta) + b"\n" + payload, 1)


def unpack(record):
    info, body = zlib.decompress(record).split(b"\n", 1)
    return json.loads(info), body


def replay(fleet, meta, payload):
    caller, key, fingerprint, status, action, day, token = meta
    if action == "reset":
        return Fleet(json.loads(payload))
    if status in (200, 201):
        fleet.apply(action, day, json.loads(payload), token)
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


class Journal:
    """Call under the service lock. No response precedes the SQLite commit."""

    def __init__(self, filename):
        db = self.db = sqlite3.connect(filename, check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS journal (
            seq INTEGER PRIMARY KEY, caller TEXT NOT NULL, k TEXT NOT NULL,
            record BLOB NOT NULL, UNIQUE(caller, k))""")
        self.stream = bytearray()
        self.cached = None
        self.fleet = Fleet()
        for record, in db.execute("SELECT record FROM journal ORDER BY seq"):
            meta, body = unpack(record)
            self.fleet = replay(self.fleet, meta, body)
            self._extend(record)

    def _extend(self, record):
        self.stream += LENGTH.pack(len(record))
        self.stream += record
        self.cached = None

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
        self._extend(record)
        _, _, _, status, action, day, token = meta
        if status in (200, 201):
            self.fleet.apply(action, day, result, token)

    def reset(self, config):
        fresh = Fleet(config)
        record = pack(["", "", "", 204, "reset", 0, None], encode(config))
        with self.db:
            self.db.execute("DELETE FROM journal")
            self.db.execute(INSERT, ("", "", record))
        self.fleet = fresh
        self.stream = bytearray()
        self._extend(record)

    def export(self):
        if self.cached is None:
            data = base64.b64encode(self.stream)
            tag = hmac.digest(TRANSFER_KEY, data, "sha256").hex().encode()
            # Both components are JSON-safe ASCII. Avoid re-escaping the log.
            self.cached = b"".join((b'{"format":"exposure-1","data":"', data,
                                    b'","tag":"', tag, b'"}'))
        return self.cached

    def restore(self, doc):
        fields(doc, "format data tag")
        require(doc["format"] == "exposure-1")
        require(type(doc["data"]) is str and type(doc["tag"]) is str)
        try:
            data = doc["data"].encode("ascii")
            tag = hmac.digest(TRANSFER_KEY, data, "sha256").hex().encode()
            require(hmac.compare_digest(tag, doc["tag"].encode("ascii")))
            stream = bytearray(base64.b64decode(data, validate=True))
            # Replay into a separate projection while replacing the journal
            # in a single transaction. Any bad frame rolls the whole swap back.
            fresh = None
            with self.db:
                self.db.execute("DELETE FROM journal")
                for record in records(stream):
                    meta, body = unpack(record)
                    require((fresh is None) == (meta[4] == "reset"))
                    fresh = replay(fresh, meta, body)
                    self.db.execute(INSERT, (meta[0], meta[1], record))
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, struct.error,
                sqlite3.IntegrityError, RecursionError, zlib.error):
            raise Error() from None
        self.fleet = fresh or Fleet()
        self.stream = stream
        self.cached = None
