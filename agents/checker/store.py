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

    def put_many(self, collection: str, docs: dict[str, dict]) -> None:
        for id, doc in docs.items():
            self.put(collection, id, doc)

    def delete(self, collection: str, id: str) -> None:
        self._data.get(collection, {}).pop(id, None)

    def delete_where(self, collection: str, **eq) -> None:
        for d in self.query(collection, **eq):
            self._data[collection].pop(next(k for k, v in self._data[collection].items() if v is d), None)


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

    def put_many(self, collection: str, docs: dict[str, dict]) -> None:
        items = list(docs.items())
        for i in range(0, len(items), 400):  # a batch holds at most 500 writes
            batch = self._db.batch()
            for id, doc in items[i:i + 400]:
                batch.set(self._db.collection(collection).document(id), doc)
            batch.commit()

    def delete(self, collection: str, id: str) -> None:
        self._db.collection(collection).document(id).delete()

    def delete_where(self, collection: str, **eq) -> None:
        from google.cloud.firestore_v1.base_query import FieldFilter

        q = self._db.collection(collection)
        for k, v in eq.items():
            q = q.where(filter=FieldFilter(k, "==", v))
        for snap in q.stream():
            snap.reference.delete()
