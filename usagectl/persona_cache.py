"""Private Persona cache: log path keys, IDs, counts, categories, timestamps and digests.

No message text is saved. Deleting the cache file clears it.
"""

import hashlib
import json
import math
import os
import stat
import tempfile
from contextlib import contextmanager

from . import __version__

_TEXT = ("id", "harness", "origin", "template")
_OPTIONAL_TEXT = ("workspace_id", "directory_parent")
_NUMBERS = ("end", "active_seconds")
_OPTIONAL_NUMBERS = ("start", "future")
_FLAGS = ("redirected", "machine_session", "machine_opened", "orca_bot")
_COUNTS = ("turns", "mid_turns", "injected_turns", "interrupts")
_IDS = ("parents", "children", "aliases", "prompt_ids", "prompt_parents", "prompt_sessions")
_CATEGORIES = ("tools", "files", "commands")
_SUMMARY_FIELDS = {*_TEXT, *_OPTIONAL_TEXT, *_NUMBERS, *_OPTIONAL_NUMBERS, *_FLAGS, *_COUNTS,
                   *_IDS, *_CATEGORIES, "inline", "launches"}


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _strings(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _count(value):
    return type(value) is int and value >= 0


def _categories(row):
    return all(isinstance(row[key], dict) and all(_count(count) for count in row[key].values())
               for key in _CATEGORIES)


def _valid_entry(entry):
    if not isinstance(entry, list) or len(entry) != 2:
        return False
    signature, row = entry
    if not (isinstance(signature, list) and len(signature) == 4 and _count(signature[0])
            and type(signature[1]) is int and all(item is None or isinstance(item, str) for item in signature[2:])):
        return False
    if not isinstance(row, dict) or row.keys() != _SUMMARY_FIELDS:
        return False
    return (all(isinstance(row[key], str) for key in _TEXT)
            and all(row[key] is None or isinstance(row[key], str) for key in _OPTIONAL_TEXT)
            and all(_number(row[key]) for key in _NUMBERS)
            and all(row[key] is None or _number(row[key]) for key in _OPTIONAL_NUMBERS)
            and all(type(row[key]) is bool for key in _FLAGS)
            and all(_count(row[key]) for key in _COUNTS)
            and all(_strings(row[key]) for key in _IDS)
            and _categories(row)
            and isinstance(row["inline"], dict) and row["inline"].keys() == set(_CATEGORIES) and _categories(row["inline"])
            and isinstance(row["launches"], list)
            and all(isinstance(launch, list) and len(launch) == 3 and _strings(launch[0]) and _strings(launch[1])
                    and (launch[2] is None or _number(launch[2])) for launch in row["launches"]))


def _private(mode):
    return os.name != "posix" or not mode & 0o077


def _directory(path):
    mode = path.parent.lstat().st_mode
    return stat.S_ISDIR(mode) and _private(mode)


@contextmanager
def _write_lock(path):
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path.with_name(f".{path.name}.lock"), flags, 0o600), "r+b") as stream:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _cleanup(path):
    try:
        leftovers = list(path.parent.glob(f".{path.name}.*.tmp"))
        if leftovers:
            with _write_lock(path):
                for leftover in leftovers:
                    leftover.unlink(missing_ok=True)
    except OSError:
        pass


def load(path):
    try:
        if not _directory(path):
            return {}
        _cleanup(path)
        if path.is_symlink():
            return {}
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or not _private(mode):
                return {}
            version, checksum, payload = stream.read().split(b"\n", 2)
        if version == __version__.encode() and checksum == hashlib.sha256(payload).hexdigest().encode():
            entries = json.loads(payload)
            if isinstance(entries, dict) and all(_valid_entry(entry) for entry in entries.values()):
                return entries
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def save(path, entries):
    try:
        if not _directory(path):
            return
        payload = json.dumps(entries, separators=(",", ":")).encode()
        checksum = hashlib.sha256(payload).hexdigest().encode()
        with _write_lock(path):
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
                temporary = stream.name
                try:
                    stream.write(__version__.encode() + b"\n" + checksum + b"\n")
                    stream.write(payload)
                    stream.close()
                    os.replace(temporary, path)
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
    except OSError:
        pass
