"""Publish scanner batches to the central library, retaining internal recovery files."""
from pathlib import Path
import time
from services.data_library import DataLibrary


def store_batch(worker, kind, rows, source=""):
    raw = getattr(worker, "data_dir", None)
    if not isinstance(raw, (str, Path)):
        return {}
    parent = Path(raw).parent
    root = parent.parent if parent.name.isdigit() else parent
    run = getattr(worker, "_collection_run", None)
    if run is None:
        run = str(time.time_ns())
        worker._collection_run = run
    library = DataLibrary(root)
    try:
        result = library.ingest(kind, rows, run, source)
        totals = getattr(worker, "collection_totals", None)
        if totals is None:
            totals = worker.collection_totals = {"new": 0, "duplicate": 0}
        for key in totals:
            totals[key] += result[key]
        print(f"[Library] {kind}: new={result['new']}, existing={result['duplicate']}")
        return result
    finally:
        library.db.close()
