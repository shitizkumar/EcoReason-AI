import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from ecoreason_api.farms import FarmPage, FarmProfile, FarmRecord
from ecoreason_api.geometries import Boundary
from ecoreason_api.snapshots import FarmSnapshot, SnapshotPage


class FarmRepository(Protocol):
    def initialize(self) -> None: ...
    def ready(self) -> bool: ...
    def create(self, profile: FarmProfile) -> FarmRecord: ...
    def get(self, farm_id: UUID) -> FarmRecord | None: ...
    def list(self, offset: int, limit: int) -> FarmPage: ...
    def set_boundary(self, farm_id: UUID, boundary: Boundary) -> FarmRecord | None: ...
    def save_snapshot(self, snapshot: FarmSnapshot) -> None: ...
    def list_snapshots(self, farm_id: UUID, offset: int, limit: int) -> SnapshotPage: ...


class RepositoryUnavailable(RuntimeError):
    pass


class SQLiteFarmRepository:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()

    @contextmanager
    def _connection(self, mode: str = "rw") -> Iterator[sqlite3.Connection]:
        try:
            uri = f"{self.path.as_uri()}?mode={mode}"
            connection = sqlite3.connect(uri, uri=True, timeout=2)
            try:
                connection.execute("PRAGMA foreign_keys = ON")
                with connection:
                    yield connection
            finally:
                connection.close()
        except sqlite3.Error as exc:
            raise RepositoryUnavailable("Farm storage is unavailable.") from exc

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection("rwc") as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS farms (
                    sequence INTEGER PRIMARY KEY,
                    id TEXT NOT NULL UNIQUE,
                    profile TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS farm_snapshots (
                    sequence INTEGER PRIMARY KEY,
                    id TEXT NOT NULL UNIQUE,
                    farm_id TEXT NOT NULL REFERENCES farms(id),
                    payload TEXT NOT NULL
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS farm_snapshot_order ON farm_snapshots (farm_id, sequence)")

    def ready(self) -> bool:
        try:
            with self._connection("ro") as connection:
                connection.execute("SELECT id, profile FROM farms LIMIT 0")
        except RepositoryUnavailable:
            return False
        return True

    def create(self, profile: FarmProfile) -> FarmRecord:
        farm_id = uuid4()
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO farms (id, profile) VALUES (?, ?)",
                (str(farm_id), profile.model_dump_json()),
            )
        return FarmRecord(id=farm_id, **profile.model_dump())

    def get(self, farm_id: UUID) -> FarmRecord | None:
        with self._connection("ro") as connection:
            row = connection.execute(
                "SELECT id, profile FROM farms WHERE id = ?", (str(farm_id),)
            ).fetchone()
        return self._record(*row) if row else None

    def list(self, offset: int, limit: int) -> FarmPage:
        with self._connection("ro") as connection:
            rows = connection.execute(
                "SELECT id, profile FROM farms ORDER BY sequence LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
        return FarmPage(
            items=[self._record(*row) for row in rows[:limit]],
            next_offset=offset + limit if len(rows) > limit else None,
        )

    def set_boundary(self, farm_id: UUID, boundary: Boundary) -> FarmRecord | None:
        with self._connection() as connection:
            row = connection.execute(
                "UPDATE farms SET profile = json_set(profile, '$.boundary', json(?)) WHERE id = ? RETURNING profile",
                (boundary.model_dump_json(), str(farm_id)),
            ).fetchone()
        return self._record(str(farm_id), row[0]) if row else None

    def save_snapshot(self, snapshot: FarmSnapshot) -> None:
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO farm_snapshots (id, farm_id, payload) VALUES (?, ?, ?)",
                (str(snapshot.id), str(snapshot.farm.id), snapshot.model_dump_json(round_trip=True)),
            )

    def list_snapshots(self, farm_id: UUID, offset: int, limit: int) -> SnapshotPage:
        with self._connection("ro") as connection:
            rows = connection.execute(
                "SELECT payload FROM farm_snapshots WHERE farm_id = ? ORDER BY sequence DESC LIMIT ? OFFSET ?",
                (str(farm_id), limit + 1, offset),
            ).fetchall()
        return SnapshotPage(
            items=[FarmSnapshot.model_validate_json(payload) for payload, in rows[:limit]],
            next_offset=offset + limit if len(rows) > limit else None,
        )

    @staticmethod
    def _record(farm_id: str, payload: str) -> FarmRecord:
        return FarmRecord(id=UUID(farm_id), **FarmProfile.model_validate_json(payload).model_dump())
