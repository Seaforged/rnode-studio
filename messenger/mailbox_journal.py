"""Private LXMF deposits awaiting reconciliation, outside direct history.

Reserve before the first possible transport handoff. Do not remove an intent
on timeout, restart, or transport completion alone. The caller owns consent
and may clear the exact intent after reconciliation or a known pre-send abort.
Version 1 records contain only a token. Version 2 may also contain a bounded
self-encrypted envelope and review, authenticated by the live profile identity.
"""
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import os
from pathlib import Path
import secrets
import stat
from threading import Lock

import messenger


_LIMIT = 16
_MAGIC = b"RNDJ\x01"
_MAGIC2 = b"RNDJ\x02"
_PAYLOAD_LIMIT = 8192
_MAX_BYTES = len(_MAGIC) + 32 + (68 + _PAYLOAD_LIMIT) * _LIMIT
_guard = Lock()  # The OS profile lock excludes other processes, not sibling threads.


class JournalError(Exception):
    """No deposit is permitted if the outstanding state cannot be verified."""


class AlreadyPending(JournalError):
    """Resolve the prior intent before creating another for this pair."""


def _scope(sender, recipient, node):
    if (any(type(v) is not bytes or len(v) != 16 for v in (sender, recipient, node))
            or len({sender, recipient, node}) != 3):
        raise JournalError()
    return sha256(b"mailbox scope\0" + sender + recipient + node).digest()


def _private(path, *, directory=False, marker=False):
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            or (directory and not stat.S_ISDIR(info.st_mode))
            or (not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
            or (os.name == "posix" and (info.st_uid != os.geteuid()
                                        or (not marker and info.st_mode & 0o077)))):
        raise JournalError()
    return info


def _encode(records):
    if len(records) > _LIMIT or any(type(k) is not bytes or len(k) != 32
            or type(v) is not bytes or not 32 <= len(v) <= 32 + _PAYLOAD_LIMIT for k,v in records.items()):
        raise JournalError()
    extended = any(len(value) != 32 for value in records.values())
    data = b"".join(key + (len(records[key]).to_bytes(4, "big") if extended else b"")
                    + records[key] for key in sorted(records))
    return (_MAGIC2 if extended else _MAGIC) + sha256(data).digest() + data


def _sync(folder):
    # Same durability boundary as the inbox. Python offers directory fsync on POSIX.
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class Journal:
    def __init__(self, profile_directory, *, handle=None):
        try:
            self.folder = Path(profile_directory)
        except (TypeError, ValueError):
            raise JournalError() from None
        self.handle = handle
        self.store = self.folder / "mailbox-outstanding"
        self.file = self.store / "intents"

    @contextmanager
    def _locked(self):
        """Reuse the live inbox's profile handle or lock the folder independently."""
        with _guard:
            try:
                if not self.folder.is_absolute() or ".." in self.folder.parts:
                    raise JournalError()
                profile = _private(self.folder, directory=True)
                marker = self.folder / ".instance"
                try:
                    _private(marker, marker=True)
                except FileNotFoundError:
                    if self.handle is not None:
                        raise JournalError() from None
                lock = nullcontext(self.handle) if self.handle is not None else messenger._exclusive(self.folder)
                with lock as handle:
                    def check():
                        if (not os.path.samestat(profile, _private(self.folder, directory=True))
                                or not os.path.samestat(os.fstat(handle.fileno()), _private(marker, marker=True))):
                            raise JournalError()

                    check()
                    yield check
                    check()
            except (OSError, ValueError, messenger.UserError):
                raise JournalError() from None

    def _load(self):
        try:
            directory = _private(self.store, directory=True)
        except FileNotFoundError:
            return {}, None
        # An initialized journal with a missing file is never a fresh profile.
        before = _private(self.file)
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(self.file, flags | getattr(os, "O_NONBLOCK", 0)), "rb") as stream:
            if not os.path.samestat(before, os.fstat(stream.fileno())):
                raise JournalError()
            raw = stream.read(_MAX_BYTES + 1)
        if (len(raw) > _MAX_BYTES or before.st_size != len(raw)
                or not os.path.samestat(before, _private(self.file))
                or not os.path.samestat(directory, _private(self.store, directory=True))):
            raise JournalError()
        data = raw[len(_MAGIC) + 32:]
        records = {}
        if raw.startswith(_MAGIC2):
            offset = 0
            while offset < len(data):
                size = int.from_bytes(data[offset+32:offset+36], "big")
                if (len(data)-offset < 68 or not 32 <= size <= 32 + _PAYLOAD_LIMIT
                        or size > len(data)-offset-36):
                    raise JournalError()
                key = data[offset:offset+32]
                if key in records:
                    raise JournalError()
                records[key] = data[offset+36:offset+36+size]
                offset += 36+size
        else:
            if len(data) % 64:
                raise JournalError()
            records = {data[i:i+32]: data[i+32:i+64] for i in range(0, len(data), 64)}
        # Exact round trip verifies checksum, ordering, version and uniqueness.
        if _encode(records) != raw:
            raise JournalError()
        return records, directory

    def _save(self, records, directory, check):
        # Publish the initial directory and file together. A crash staging
        # the first intent cannot leave an initialized but unreadable store.
        first = directory is None
        work = self.folder / ".mailbox-setup" if first else self.store
        if first:
            work.mkdir(mode=0o700, exist_ok=True)
        info = _private(work, directory=True)
        if first:
            with os.scandir(work) as entries:
                if any(e.name != self.file.name for e in entries):
                    raise JournalError()
        elif not os.path.samestat(info, directory):
            raise JournalError()
        # Reclaim only the staging file, which never authorized a handoff.
        tmp = work / (self.file.name if first else ".next")
        try:
            _private(tmp)
        except FileNotFoundError:
            pass
        else:
            tmp.unlink()
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(_encode(records))
                out.flush()
                os.fsync(out.fileno())
                staged = os.fstat(out.fileno())
            check()
            if (not os.path.samestat(info, _private(work, directory=True))
                    or not os.path.samestat(staged, _private(tmp))):
                raise JournalError()
            if first:
                _sync(work)
                os.rename(work, self.store)
                _sync(self.folder)
            else:
                os.replace(tmp, self.file)
                _sync(self.store)
            restored, current = self._load()
            if current is None or not os.path.samestat(info, current) or restored != records:
                raise JournalError()
        finally:
            tmp.unlink(missing_ok=True)

    def pending(self, sender, recipient, node):
        key = _scope(sender, recipient, node)
        with self._locked():
            records, _ = self._load()
            value = records.get(key)
            return None if value is None else value[:32].hex()

    def reserve(self, sender, recipient, node, message_id, payload=b""):
        """Commit, sync and read back an opaque single-attempt token before returning."""
        key = _scope(sender, recipient, node)
        if (type(message_id) is not bytes or len(message_id) != 32 or type(payload) is not bytes
                or len(payload) > _PAYLOAD_LIMIT):
            raise JournalError()
        with self._locked() as check:
            records, directory = self._load()
            if key in records:
                raise AlreadyPending()
            if len(records) >= _LIMIT:
                raise JournalError()
            # Even reuse of the same message ID must invalidate stale decisions.
            token = sha256(b"mailbox intent\0" + key + message_id + secrets.token_bytes(32)).digest()
            records[key] = token + payload
            self._save(records, directory, check)
            return token.hex()

    def payload(self, sender, recipient, node, token):
        """Read only the immutable payload belonging to the exact current token."""
        key = _scope(sender, recipient, node)
        with self._locked():
            records, _ = self._load()
            value = records.get(key)
            if (value is None or type(token) is not str or token != value[:32].hex()):
                return None
            return value[32:] or None

    def resolve(self, sender, recipient, node, token):
        key = _scope(sender, recipient, node)
        with self._locked() as check:
            records, directory = self._load()
            if key not in records or type(token) is not str or token != records[key][:32].hex():
                return False
            del records[key]
            self._save(records, directory, check)
            return True
