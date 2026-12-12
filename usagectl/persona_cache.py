"""Private, disposable cache of Persona file summaries (never transcript text)."""

import hashlib
import json
import os
import stat
import tempfile

from . import __version__


def _private(mode):
    return os.name != "posix" or not mode & 0o077


def _directory(path):
    mode = path.parent.lstat().st_mode
    return stat.S_ISDIR(mode) and _private(mode)


def load(path):
    try:
        if not _directory(path) or path.is_symlink():
            return {}
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or not _private(mode):
                return {}
            version, checksum, payload = stream.read().split(b"\n", 2)
        if version == __version__.encode() and checksum == hashlib.sha256(payload).hexdigest().encode():
            entries = json.loads(payload)
            if isinstance(entries, dict):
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
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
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
