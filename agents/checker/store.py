"""Data store for the checker: in-memory (seed JSON) and Firestore implementations."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol


class DataStore(Protocol):
    def get(self, collection: str, id: str) -> dict | None: ...

    def query(self, collection: str, **eq) -> list[dict]: ...

    def put(self, collection: str, id: str, doc: dict) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, dict[str, dict]] = {}

    @classmethod
    def from_seed(cls, dir: str = "data/seed") -> "MemoryStore":
        store = cls()
        for path in sorted(Path(dir).glob("*.json")):
            for doc in json.loads(path.read_text(encoding="utf-8")):
                store.put(path.stem, doc["id"], doc)
        return store

    def get(self, collection: str, id: str) -> dict | None:
        return self._data.get(collection, {}).get(id)

    def query(self, collection: str, **eq) -> list[dict]:
        return [
            d for d in self._data.get(collection, {}).values()
            if all(d.get(k) == v for k, v in eq.items())
        ]

    def put(self, collection: str, id: str, doc: dict) -> None:
        self._data.setdefault(collection, {})[id] = doc


class FirestoreStore:
    def __init__(self, project: str) -> None:
        from google.cloud import firestore

        self._db = firestore.Client(project=project)

    def get(self, collection: str, id: str) -> dict | None:
        snap = self._db.collection(collection).document(id).get()
        return snap.to_dict() if snap.exists else None

    def query(self, collection: str, **eq) -> list[dict]:
        from google.cloud.firestore_v1.base_query import FieldFilter

        q = self._db.collection(collection)
        for k, v in eq.items():
            q = q.where(filter=FieldFilter(k, "==", v))
        return [s.to_dict() for s in q.stream()]

    def put(self, collection: str, id: str, doc: dict) -> None:
        self._db.collection(collection).document(id).set(doc)
