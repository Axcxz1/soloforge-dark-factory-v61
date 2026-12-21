"""Small dependency subset for reading, hashing and publishing immutable receipts."""
import hashlib
import json
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone

ROLES = ("planner", "builder", "checker")

def require(ok, why):
    if not ok:
        raise ValueError(why)

def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def put(path, obj):
    """Only publish complete JSON files. A second writer may never replace a receipt."""
    data = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".pending-", delete=False
    ) as tmp:
        temp = Path(tmp.name)
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    try:
        if os.name == "nt":
            temp.rename(path)  # Fails when path already exists on Windows.
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)
