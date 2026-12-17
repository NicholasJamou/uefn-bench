"""Durable replacement of individual project files and recovery records."""
import hashlib
import json
import os
import tempfile
from pathlib import Path


def digest(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def atomic_write(path, data, *, before_replace=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.bench-', delete=False) as f:
        tmp = Path(f.name)
    try:
        with tmp.open('wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if before_replace:
            before_replace()
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path, data):
    atomic_write(path, json.dumps(data, indent=1).encode('utf-8'))
