from collections import OrderedDict
import threading
import uuid

from app.schemas import SearchResponse


class BoundedQueryCache:
    """
    Bounded LRU query cache scoped by user, filters, active index generations,
    model/retrieval versions, and query. Invalidated on replacement or deletion.
    """

    def __init__(self, max_entries: int = 256):
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._store: OrderedDict[tuple, tuple[uuid.UUID, SearchResponse]] = OrderedDict()

    def get(self, key: tuple) -> SearchResponse | None:
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            self._store.move_to_end(key)
            return entry[1].model_copy(deep=True)

    def put(self, key: tuple, user_id: uuid.UUID, response: SearchResponse) -> None:
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (user_id, response.model_copy(deep=True))
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)

    def invalidate_user(self, user_id: uuid.UUID) -> int:
        with self._lock:
            keys_to_drop = [k for k, (uid, _) in self._store.items() if uid == user_id]
            for k in keys_to_drop:
                del self._store[k]
            return len(keys_to_drop)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


_query_cache: BoundedQueryCache | None = None


def get_query_cache(max_entries: int = 256) -> BoundedQueryCache:
    global _query_cache
    if _query_cache is None:
        _query_cache = BoundedQueryCache(max_entries=max_entries)
    return _query_cache
