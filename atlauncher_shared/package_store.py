"""Thunderstore mod lists kept on disk (SQLite) instead of in memory.

A big community's list is hundreds of MB of JSON. It is read piece by piece into `<slug>.sqlite3`, and only the
mods being shown or installed are loaded from there. Each app passes its own `parse` (raw dict -> its package
class), because the Linux and Windows apps have their own model classes.
"""

from __future__ import annotations

import codecs
import json
import os
import sqlite3
import threading
import time
import zlib
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Generic, Iterable, Iterator, Optional, Protocol, TypeVar, Union

SCHEMA_VERSION = 1
READ_CHUNK = 1 << 20

_ORDER = {
    "downloads": "pinned DESC, downloads DESC, id",
    "rating": "pinned DESC, rating DESC, downloads DESC, id",
    "updated": "pinned DESC, updated DESC, id",
    "name": "pinned DESC, name, id",
}

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE pkg (
    id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, name TEXT NOT NULL, hay TEXT NOT NULL,
    downloads INTEGER NOT NULL, rating INTEGER NOT NULL, updated TEXT NOT NULL,
    pinned INTEGER NOT NULL, deprecated INTEGER NOT NULL, nsfw INTEGER NOT NULL
);
CREATE TABLE category (name TEXT NOT NULL, pkg_id INTEGER NOT NULL, PRIMARY KEY (name, pkg_id)) WITHOUT ROWID;
CREATE TABLE body (id INTEGER PRIMARY KEY, data BLOB NOT NULL);
"""


class Package(Protocol):
    """What the store needs from either app's ThunderstorePackage."""

    name: str
    full_name: str
    owner: str
    date_updated: str
    rating_score: int
    is_pinned: bool
    is_deprecated: bool
    has_nsfw_content: bool
    categories: list[str]

    @property
    def description(self) -> str: ...

    @property
    def total_downloads(self) -> int: ...


P = TypeVar("P", bound=Package)


class BadListError(ValueError):
    """The mod list is not a complete JSON array."""


def iter_json_array(chunks: Iterable[bytes]) -> Iterator[tuple[Any, str]]:
    """Each item of a JSON array and its source text, without holding the whole array in memory."""
    decoder = json.JSONDecoder()
    utf8 = codecs.getincrementaldecoder("utf-8-sig")(errors="replace")
    source = iter(chunks)
    buf, pos, ended = "", 0, False

    def refill() -> None:
        """Read about as much as is still pending, so a huge item isn't re-parsed for every small chunk."""
        nonlocal buf, pos, ended
        parts = [buf[pos:]]
        wanted = max(1, len(parts[0]))
        while wanted > 0 and not ended:
            chunk = next(source, None)
            if chunk is None:
                ended = True
                parts.append(utf8.decode(b"", final=True))
            else:
                parts.append(utf8.decode(chunk))
                wanted -= len(parts[-1])
        buf, pos = "".join(parts), 0

    def peek() -> str:
        """The next character that isn't white space ("" at the end)."""
        nonlocal pos
        while True:
            while pos < len(buf) and buf[pos] in " \t\r\n":
                pos += 1
            if pos < len(buf):
                return buf[pos]
            if ended:
                return ""
            refill()

    if peek() != "[":
        raise BadListError("La lista de mods recibida no es válida.")
    pos += 1
    if peek() == "]":
        return
    while True:
        peek()
        while True:
            try:
                item, end = decoder.raw_decode(buf, pos)
                if end < len(buf) or ended:  # At the edge of the buffer a number could continue
                    break
            except ValueError as exc:
                if ended:
                    raise BadListError("La lista de mods llegó incompleta o dañada.") from exc
            refill()
        yield item, buf[pos:end]
        pos = end
        sep = peek()
        if sep == "]":
            return
        if sep != ",":
            raise BadListError("La lista de mods llegó incompleta o dañada.")
        pos += 1


def _text(value: Any) -> str:
    """SQLite can't store half of a surrogate pair, which JSON escapes may contain."""
    return str(value or "").encode("utf-8", "replace").decode("utf-8")


@dataclass
class PackagePage(Generic[P]):
    items: list[P]
    total: int
    page: int
    total_pages: int


class PackageIndex(Generic[P]):
    """One community's saved list. Every call opens and closes the file: Windows can't replace an open one."""

    def __init__(self, path: Path, parse: Callable[[dict], Optional[P]], lock: threading.RLock) -> None:
        self.path = path
        self._parse = parse
        self._lock = lock

    def _connect(self) -> sqlite3.Connection:
        # Read-only: a missing file is an error, not a new empty list
        return sqlite3.connect(f"{self.path.absolute().as_uri()}?mode=ro", uri=True)

    def _meta(self, key: str) -> Optional[str]:
        """None: no usable list there (missing, damaged, or from another version of the app)."""
        if not self.path.is_file():
            return None
        try:
            with self._lock, closing(self._connect()) as db:
                meta = dict(db.execute("SELECT key, value FROM meta"))
        except sqlite3.Error:
            return None
        return meta.get(key) if meta.get("schema") == str(SCHEMA_VERSION) else None

    @property
    def usable(self) -> bool:
        return self._meta("schema") is not None

    @property
    def fetched_at(self) -> float:
        return float(self._meta("fetched_at") or 0)

    @property
    def categories(self) -> list[str]:
        return json.loads(self._meta("categories") or "[]")

    def __len__(self) -> int:
        return int(self._meta("count") or 0)

    def _load(self, data: bytes) -> P:
        pkg = self._parse(json.loads(zlib.decompress(data)))
        assert pkg is not None  # Only items that parsed were saved
        return pkg

    def get(self, full_name: str) -> Optional[P]:
        with self._lock, closing(self._connect()) as db:
            rows = db.execute(
                "SELECT data FROM body WHERE id IN (SELECT id FROM pkg WHERE full_name = ?) ORDER BY id",
                (_text(full_name.lower()),),
            ).fetchall()
        return _best_match([self._load(r[0]) for r in rows], full_name)

    def page(
        self,
        *,
        search: str = "",
        category: str = "",
        sort: str = "downloads",
        deprecated: bool = False,
        nsfw: bool = False,
        page: int = 1,
        per_page: int = 25,
    ) -> PackagePage[P]:
        """One page of the mods that match. A page past the end gives the last one."""
        where, args = ["1"], []
        if not deprecated:
            where.append("NOT deprecated")
        if not nsfw:
            where.append("NOT nsfw")
        if category and category != "all":
            where.append("id IN (SELECT pkg_id FROM category WHERE name = ?)")
            args.append(_text(category.lower()))
        if search:
            where.append("instr(hay, ?)")  # Not LIKE: % and _ are ordinary characters here
            args.append(_text(search.lower()))
        cond = " AND ".join(where)
        order = _ORDER.get(sort, _ORDER["downloads"])
        with self._lock, closing(self._connect()) as db:
            total = db.execute(f"SELECT COUNT(*) FROM pkg WHERE {cond}", args).fetchone()[0]
            total_pages = max(1, (total + per_page - 1) // per_page)
            page = max(1, min(page, total_pages))
            ids = db.execute(
                f"SELECT id FROM pkg WHERE {cond} ORDER BY {order} LIMIT ? OFFSET ?",
                [*args, per_page, (page - 1) * per_page],
            ).fetchall()
            rows = [db.execute("SELECT data FROM body WHERE id = ?", i).fetchone()[0] for i in ids]
        return PackagePage([self._load(r) for r in rows], total, page, total_pages)


def _best_match(same_name: list[P], full_name: str) -> Optional[P]:
    """Some mods' names differ only in upper/lower case (often an old, deprecated copy): prefer the exact name,
    then one that isn't deprecated."""
    return min(same_name, key=lambda p: (p.full_name != full_name, p.is_deprecated), default=None)


def find_package(packages: Union[PackageIndex[P], Iterable[P]], full_name: str) -> Optional[P]:
    """The package called `full_name` (any case), from a saved list or a plain list of packages."""
    if isinstance(packages, PackageIndex):
        return packages.get(full_name)
    wanted = full_name.lower()
    return _best_match([p for p in packages if p.full_name.lower() == wanted], full_name)


class PackageStore(Generic[P]):
    """The saved lists in one folder, one file per community."""

    def __init__(self, folder: Callable[[], Path], parse: Callable[[dict], Optional[P]]) -> None:
        self._folder = folder  # A function: the data folder can change in Settings
        self._parse = parse
        self._file_lock = threading.RLock()  # Held while a list is read or replaced
        self._import_locks: dict[str, threading.RLock] = {}

    def path(self, slug: str) -> Path:
        return self._folder() / f"{slug}.sqlite3"

    def json_path(self, slug: str) -> Path:
        """Where versions up to 0.1 saved the list."""
        return self._folder() / f"{slug}.json"

    def import_lock(self, slug: str) -> threading.RLock:
        """Held while a list is downloaded or converted, so two requests don't both do it."""
        with self._file_lock:
            return self._import_locks.setdefault(slug, threading.RLock())

    def has(self, slug: str) -> bool:
        return self.path(slug).is_file() or self.json_path(slug).is_file()

    def open(self, slug: str) -> Optional[PackageIndex[P]]:
        index = PackageIndex(self.path(slug), self._parse, self._file_lock)
        return index if index.usable else None

    def saved_at(self, slug: str) -> Optional[float]:
        """When the newest saved copy was downloaded."""
        index = self.open(slug)
        times = [index.fetched_at] if index is not None else []
        try:
            times.append(self.json_path(slug).stat().st_mtime)
        except OSError:
            pass
        return max(times, default=None)

    def open_saved(self, slug: str, wait: bool = True) -> Optional[PackageIndex[P]]:
        """The newest saved copy. A .json one is converted the first time. With `wait` off, a list being
        downloaded or converted right now isn't waited for: what's there already is returned."""
        old = self.json_path(slug)
        if not old.is_file():
            return self.open(slug)
        lock = self.import_lock(slug)
        if not lock.acquire(blocking=wait):
            return self.open(slug)
        try:
            index = self.open(slug)
            try:
                old_time = old.stat().st_mtime
            except OSError:
                return index
            if index is not None and index.fetched_at >= old_time:
                return index
            try:
                with old.open("rb") as fh:
                    index = self._write(slug, iter(lambda: fh.read(READ_CHUNK), b""), old_time)
            except (OSError, ValueError, sqlite3.Error):
                return index
            self._drop_json(slug)  # Once closed: Windows can't delete an open file
            return index
        finally:
            lock.release()

    def save(self, slug: str, chunks: Iterable[bytes], fetched_at: Optional[float] = None) -> PackageIndex[P]:
        """Replace the saved list with this JSON array. If anything fails, the previous list stays as it was."""
        with self.import_lock(slug):
            index = self._write(slug, chunks, time.time() if fetched_at is None else fetched_at)
            self._drop_json(slug)
            return index

    def _drop_json(self, slug: str) -> None:
        try:
            self.json_path(slug).unlink(missing_ok=True)
        except OSError:
            pass

    def _write(self, slug: str, chunks: Iterable[bytes], fetched_at: float) -> PackageIndex[P]:
        with self.import_lock(slug):
            target = self.path(slug)
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_name(target.name + ".part")
            part.unlink(missing_ok=True)
            try:
                with closing(sqlite3.connect(part)) as db:
                    # No journal: an unfinished .part file is thrown away
                    db.execute("PRAGMA journal_mode = OFF")
                    db.execute("PRAGMA synchronous = OFF")
                    self._fill(db, chunks, fetched_at)
                with part.open("rb+") as fh:
                    os.fsync(fh.fileno())  # A power cut mustn't leave a half-written list under the real name
                with self._file_lock:
                    os.replace(part, target)
            except BaseException:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            return PackageIndex(target, self._parse, self._file_lock)

    def _fill(self, db: sqlite3.Connection, chunks: Iterable[bytes], fetched_at: float) -> None:
        db.executescript(_SCHEMA)
        categories: set[str] = set()
        count = 0
        for raw, source in iter_json_array(chunks):
            pkg = self._parse(raw) if isinstance(raw, dict) else None
            if pkg is None:
                continue
            count += 1
            categories.update(pkg.categories)
            db.execute(
                "INSERT INTO pkg VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    count, _text(pkg.full_name.lower()), _text(pkg.name.lower()),
                    _text(f"{pkg.name} {pkg.owner} {pkg.description}".lower()),
                    pkg.total_downloads, pkg.rating_score, _text(pkg.date_updated),
                    pkg.is_pinned, pkg.is_deprecated, pkg.has_nsfw_content,
                ),
            )
            db.executemany("INSERT OR IGNORE INTO category VALUES (?, ?)",
                           [(_text(c.lower()), count) for c in pkg.categories])
            db.execute("INSERT INTO body VALUES (?, ?)", (count, zlib.compress(source.encode("utf-8"), 1)))
        db.execute("CREATE INDEX pkg_full_name ON pkg (full_name)")
        db.executemany("INSERT INTO meta VALUES (?, ?)", [
            ("schema", str(SCHEMA_VERSION)), ("count", str(count)), ("fetched_at", repr(fetched_at)),
            ("categories", json.dumps(sorted(categories))),
        ])
        db.commit()
