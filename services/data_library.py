"""Local index of collected data. The scanner output files remain authoritative."""

import json
import sqlite3
from pathlib import Path


class DataLibrary:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "library.sqlite3")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                path TEXT PRIMARY KEY, stamp INTEGER, size INTEGER
            );
            CREATE TABLE IF NOT EXISTS entries (
                path TEXT, kind TEXT, ident TEXT, title TEXT, url TEXT, source TEXT,
                PRIMARY KEY(path,kind,ident)
            );
            CREATE INDEX IF NOT EXISTS library_kind ON entries(kind,ident);
            CREATE TABLE IF NOT EXISTS run_status(path TEXT PRIMARY KEY,label TEXT);
            CREATE TABLE IF NOT EXISTS trash (
                kind TEXT, ident TEXT, scope TEXT, title TEXT,
                PRIMARY KEY(kind,ident,scope)
            );
            CREATE VIEW IF NOT EXISTS visible_runs AS SELECT * FROM runs r WHERE NOT EXISTS
                (SELECT 1 FROM trash t WHERE t.kind='Lần thu thập' AND t.ident=r.path);
            CREATE VIEW IF NOT EXISTS visible_entries AS SELECT e.* FROM entries e
                JOIN visible_runs USING(path) WHERE NOT EXISTS
                (SELECT 1 FROM trash t WHERE t.kind=e.kind AND t.ident=e.ident AND
                 t.scope=CASE WHEN e.kind='Reaction' THEN e.source ELSE '' END);
        """)

    def sync(self):
        errors = []
        for folder in [self.root / "raw", *self.root.glob("*/raw")]:
            for path in sorted(folder.glob("*")):
                kind = path.name.split("_")[0]
                if path.suffix == ".jsonl":
                    kind = "members"
                elif path.suffix != ".json" or kind not in {"posts", "comments", "reactions"}:
                    continue
                key = path.relative_to(self.root).as_posix()
                try:
                    stat = path.stat()
                    version = (stat.st_mtime_ns, stat.st_size)
                    if self.db.execute("SELECT stamp,size FROM runs WHERE path=?", (key,)).fetchone() == version:
                        continue
                    with self.db, path.open(encoding="utf-8-sig") as stream:
                        self.db.execute("DELETE FROM entries WHERE path=?", (key,))
                        self.db.execute("DELETE FROM run_status WHERE path=?", (key,))
                        if kind == "members":
                            rows = (json.loads(line) for line in stream if line.strip())
                        else:
                            payload = json.load(stream)
                            rows = payload[kind]
                            label = {"source_unreadable": "Không đọc được bài nguồn",
                                     "partial": "Hoàn tất một phần",
                                     "complete": "Hoàn tất"}.get(payload.get("scan_status"))
                            if label:
                                self.db.execute("INSERT INTO run_status VALUES (?,?)", (key, label))
                        self.db.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?)",
                                            self._records(key, kind, rows, path.stem))
                        self.db.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?)", (key, *version))
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    errors.append(f"{key}: {exc}")
        return errors

    @staticmethod
    def _records(path, kind, rows, stem):
        for row in rows:
            post = str(row.get("post_id") or "")
            if kind == "posts" and post:
                yield (path, "Bài viết", post, row.get("content") or "", row.get("permalink") or "",
                       str(row.get("group_id") or row.get("source_name") or ""))
            elif kind in {"members", "comments", "reactions"}:
                uid = str(row.get("author_id") or row.get("user_id") or row.get("id") or "")
                name = row.get("author_name") or row.get("user_name") or row.get("name") or ""
                url = row.get("author_url") or row.get("profile_url") or row.get("url") or ""
                if uid:
                    yield path, "Người dùng", uid, name, url, post or stem
                if kind == "comments" and row.get("comment_id"):
                    yield path, "Bình luận", str(row["comment_id"]), row.get("content") or "", row.get("permalink") or "", post
                if kind == "reactions" and uid:
                    yield path, "Reaction", uid, f"{name} · {row.get('reaction_type') or ''}", url, post

    def move_to_trash(self, kind, records):
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO trash VALUES (?,?,?,?)", (
                (kind, ident, source if kind == "Reaction" else "", title)
                for ident, title, _, source in records
            ))

    def restore(self, records):
        with self.db:
            self.db.executemany("DELETE FROM trash WHERE kind=? AND ident=? AND scope=?",
                                ((kind, ident, scope) for ident, _, scope, kind in records))

    def origins(self, kind, ident, source):
        return [row[0] for row in self.db.execute(
            "SELECT DISTINCT path FROM entries WHERE kind=? AND ident=? AND (?!='Reaction' OR source=?) ORDER BY path",
            (kind, ident, kind, source))]

    def rows(self, kind, search="", run="", source=""):
        if kind == "Thùng rác":
            return self.db.execute("""SELECT ident,title,scope,kind FROM trash WHERE
                instr(lower(ident || ' ' || title || ' ' || kind),lower(?)) ORDER BY rowid DESC""",
                (search,)).fetchall()
        if kind == "Lần thu thập":
            return self.db.execute("""SELECT path,datetime(stamp/1000000000,'unixepoch','localtime')
                || coalesce((SELECT ' · ' || label FROM run_status WHERE path=runs.path),''),
                '',(SELECT count(*) FROM visible_entries e WHERE e.path=runs.path AND e.kind=
                  CASE WHEN path LIKE '%/comments_%' THEN 'Bình luận'
                       WHEN path LIKE '%/posts_%' THEN 'Bài viết'
                       WHEN path LIKE '%/reactions_%' THEN 'Reaction' ELSE 'Người dùng' END)
                FROM visible_runs runs WHERE instr(lower(path),lower(?)) ORDER BY stamp DESC""", (search,)).fetchall()
        return self.db.execute("""
            WITH filtered AS (
                SELECT e.*, row_number() OVER (
                    PARTITION BY kind,ident,CASE WHEN kind='Reaction' THEN source ELSE '' END
                    ORDER BY stamp DESC,e.path DESC) AS position
                FROM visible_entries e JOIN runs USING(path)
                WHERE kind=? AND (?='' OR path=?) AND (?='' OR source=?)
                  AND instr(lower(ident || ' ' || title || ' ' || source),lower(?))
            ) SELECT ident,title,url,source FROM filtered WHERE position=1 ORDER BY title,ident
        """, (kind, run, run, source, source, search)).fetchall()
