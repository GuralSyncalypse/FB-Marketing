"""Bounded diagnostics, scan journals and UI progress delivery."""
import json
import os
import threading
import time
from pathlib import Path
from collections import deque

_log_lock = threading.Lock()


def append_json(path, record, max_bytes=10 * 1024 * 1024, backups=3):
    path = Path(path)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with _log_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size + len(line.encode("utf-8")) > max_bytes:
            for index in range(backups, 0, -1):
                source = path if index == 1 else Path(str(path) + f".{index - 1}")
                target = Path(str(path) + f".{index}")
                if source.exists():
                    os.replace(source, target)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(line)


def compact_response(record):
    if not isinstance(record, dict):
        return {"type": type(record).__name__}
    result = {k: record[k] for k in ("operation", "post_id", "source_post_id", "source_type",
              "target_group_id", "doc_id", "http_status", "exception", "request_ms", "merge_ms", "total_ms") if k in record}
    response = record.get("response", record)
    if isinstance(response, dict):
        result["errors"] = response.get("errors", [])
        result["has_data"] = bool(response.get("data"))
    return result


class LatestProgress:
    """Workers only update a slot; Tk polls it at most four times per second."""
    def __init__(self, widget):
        self.widget = widget
        self.latest = deque(maxlen=1)
        self.closed = False
        widget.after(250, self.poll)

    def __call__(self, message):
        self.latest.append(message)

    def poll(self):
        if self.closed:
            return
        if self.latest:
            self.widget.configure(text=self.latest.pop())
        self.widget.after(250, self.poll)

    def close(self):
        self.closed = True
        self.latest.clear()


def journal_page(worker, kind, source, page, rows, cursor):
    started = time.perf_counter()
    root = getattr(worker, "data_dir", None)
    if not isinstance(root, (str, Path)):
        return
    session = getattr(worker, "_journal_session", None)
    if session is None:
        session = str(time.time_ns())
        worker._journal_session = session
    path = Path(root).parent / "checkpoints" / f"{kind}_{session}.jsonl"
    # Append only this page, never rewrite the full collection for each request.
    record = {"source": str(source), "page": page, "next_cursor": cursor, "rows": rows}
    record["rows"] = [{key: value for key, value in row.items() if key != "raw_node"} for row in rows]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    from services.collection_store import store_batch
    store_batch(worker, "comments" if kind == "replies" else kind, rows, str(source).split(":")[0])
    print(f"[Perf] {kind} page={page} rows={len(rows)} save_ms={(time.perf_counter() - started) * 1000:.1f}")
