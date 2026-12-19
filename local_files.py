"""Publish local checkpoints and finished media without repeating a cloud operation."""
import json
import os
import tempfile
import time
from pathlib import Path


def publish(temp, destination):
    """Windows readers can briefly block replacement. Only retry the local rename."""
    for delay in (0.04, 0.1, 0.25, 0.5, 1.0, None):
        try:
            os.replace(temp, destination)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def save_json(path, record):
    """Finish writing and flushing a private file before replacing the last good record."""
    path = Path(path)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=path.stem + "-", suffix=".tmp", delete=False) as file:
            temp = Path(file.name)
            json.dump(record, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        publish(temp, path)
    except Exception:
        if temp:
            temp.unlink(missing_ok=True)
        raise
