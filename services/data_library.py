"""Local index of collected data. The scanner output files remain authoritative."""

import json
import sqlite3
import time
import re
from datetime import datetime
from pathlib import Path
from services.post_metrics import METRICS, metric_value


class DataLibrary:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "library.sqlite3", timeout=30)
        self.db.create_function("casefold", 1, lambda value: str(value or "").casefold())
        self.db.execute("PRAGMA journal_mode=WAL")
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
            CREATE TABLE IF NOT EXISTS uid_sources (
                uid TEXT, path TEXT, kind TEXT, source TEXT, detail TEXT, stamp INTEGER,
                PRIMARY KEY(uid,path,kind,source,detail)
            );
            CREATE INDEX IF NOT EXISTS uid_source_lookup ON uid_sources(uid,source);
            CREATE TABLE IF NOT EXISTS uid_labels(uid TEXT,label TEXT,PRIMARY KEY(uid,label));
            CREATE TABLE IF NOT EXISTS uid_profiles(uid TEXT PRIMARY KEY,payload TEXT);
            CREATE TABLE IF NOT EXISTS group_names(id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE IF NOT EXISTS collection_clock(path TEXT PRIMARY KEY,estimated INTEGER);
            CREATE TABLE IF NOT EXISTS recipient_lists(name TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS recipient_members(name TEXT,uid TEXT,PRIMARY KEY(name,uid));
            CREATE TABLE IF NOT EXISTS contact_blocks(uid TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS sms_history(
                id INTEGER PRIMARY KEY, uid TEXT, campaign TEXT, account TEXT,
                status TEXT, detail TEXT, stamp INTEGER
            );
            CREATE INDEX IF NOT EXISTS sms_uid ON sms_history(uid,campaign,status);
            CREATE TABLE IF NOT EXISTS comment_authors(
                path TEXT, comment_id TEXT, uid TEXT, PRIMARY KEY(path,comment_id)
            );
            CREATE INDEX IF NOT EXISTS comment_author_lookup ON comment_authors(comment_id);
            CREATE TABLE IF NOT EXISTS post_metrics(
                path TEXT, post_id TEXT, payload TEXT, PRIMARY KEY(path,post_id)
            );
            CREATE INDEX IF NOT EXISTS post_metrics_lookup ON post_metrics(post_id);
            CREATE TABLE IF NOT EXISTS message_templates(name TEXT PRIMARY KEY,content TEXT);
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
                    if (self.db.execute("SELECT stamp,size FROM runs WHERE path=?", (key,)).fetchone() == version
                            and (kind != "posts" or self.db.execute("SELECT 1 FROM post_metrics WHERE path=? LIMIT 1", (key,)).fetchone())
                            and self.db.execute("SELECT 1 FROM collection_clock WHERE path=?", (key,)).fetchone()
                            and (kind != "comments" or self.db.execute("SELECT 1 FROM comment_authors WHERE path=? LIMIT 1", (key,)).fetchone())
                            and (kind == "posts" or self.db.execute("SELECT 1 FROM uid_sources WHERE path=? LIMIT 1", (key,)).fetchone())):
                        continue
                    with self.db, path.open(encoding="utf-8-sig") as stream:
                        self.db.execute("DELETE FROM entries WHERE path=?", (key,))
                        self.db.execute("DELETE FROM run_status WHERE path=?", (key,))
                        payload = {}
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
                        rows = list(rows)
                        self.db.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?)",
                                            self._records(key, kind, rows, path.stem))
                        stamp, estimated = self.collection_time(payload.get("exported_at"), path.name, stat.st_mtime_ns)
                        if estimated and rows:
                            estimated = not all(not self.collection_time(row.get('collected_at') or row.get('scraped_at'), '', stamp)[1] for row in rows)
                        self.db.execute("DELETE FROM uid_sources WHERE path=?", (key,))
                        self.db.execute("DELETE FROM comment_authors WHERE path=?", (key,))
                        self.db.execute("DELETE FROM post_metrics WHERE path=?", (key,))
                        self._sources(key, kind, rows, stamp)
                        self.db.execute("INSERT OR REPLACE INTO collection_clock VALUES (?,?)", (key, int(estimated)))
                        self.db.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?)", (key, *version))
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    errors.append(f"{key}: {exc}")
        return errors

    @staticmethod
    def collection_time(value, filename, fallback):
        if value:
            try:
                return int(datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp() * 1e9), False
            except ValueError:
                pass
        match = re.search(r'(\d{8}_\d{6})(?:\D|$)', filename)
        if match:
            try:
                return int(datetime.strptime(match[1], '%Y%m%d_%H%M%S').timestamp() * 1e9), False
            except ValueError:
                pass
        return fallback, True

    def remember_groups(self, groups):
        with self.db:
            for group in groups:
                ident, name = str(group.get('id') or '').strip(), str(group.get('name') or '').strip()
                if ident and name and name != ident:
                    self.db.execute("INSERT OR REPLACE INTO group_names VALUES (?,?)", (ident, name))

    def group_options(self):
        return self.db.execute("""SELECT s.source,coalesce(g.name,''),count(DISTINCT s.uid)
            FROM uid_sources s JOIN visible_runs r ON r.path=s.path
            LEFT JOIN group_names g ON g.id=s.source WHERE s.kind='members' AND s.source!=''
            AND EXISTS(SELECT 1 FROM visible_entries e WHERE e.path=s.path AND e.ident=s.uid AND e.kind='Người dùng')
            GROUP BY s.source ORDER BY coalesce(g.name,''),s.source""").fetchall()

    def _sources(self, path, kind, rows, stamp):
        for row in rows:
            if kind == "posts" and row.get("post_id"):
                payload = {key: metric_value(row.get(key)) for key in METRICS}
                self.db.execute("INSERT OR REPLACE INTO post_metrics VALUES (?,?,?)",
                                (path, str(row["post_id"]), json.dumps(payload, ensure_ascii=False)))
            uid = str(row.get("author_id") or row.get("user_id") or row.get("id") or "")
            if not uid or kind == "posts":
                continue
            if kind == "comments" and row.get("comment_id"):
                self.db.execute("INSERT OR REPLACE INTO comment_authors VALUES (?,?,?)",
                                (path, str(row["comment_id"]), uid))
            source = str(row.get("post_id") or row.get("group_id") or Path(path).stem.removeprefix("output_"))
            detail = str(row.get("content") or row.get("reaction_type") or "")
            row_stamp, _ = self.collection_time(row.get("collected_at") or row.get("scraped_at"), "", stamp)
            if kind == "members" and row.get("group_name"):
                self.db.execute("INSERT OR REPLACE INTO group_names VALUES (?,?)", (source, row["group_name"]))
            self.db.execute("INSERT OR REPLACE INTO uid_sources VALUES (?,?,?,?,?,?)",
                            (uid, path, kind, source, detail, row_stamp))
            profile = self.db.execute("SELECT payload FROM uid_profiles WHERE uid=?", (uid,)).fetchone()
            profile = json.loads(profile[0]) if profile else {}
            for key in ("name", "author_name", "user_name", "url", "profile_url", "avatar", "bio", "follower_count",
                        "is_verified", "category", "contribution_score", "membership_id", "join_status_text",
                        "added_by_id", "added_by_name", "friendship_status", "subscribe_status", "mutual_friends_count"):
                if row.get(key) is not None and row.get(key) != "":
                    profile[key] = row[key]
            self.db.execute("INSERT OR REPLACE INTO uid_profiles VALUES (?,?)", (uid, json.dumps(profile, ensure_ascii=False)))

    def ingest(self, kind, rows, run, source=""):
        rows = [dict(row) for row in rows]
        for row in rows:
            if source:
                row.setdefault("group_id" if kind == "members" else "post_id", source)
        key = f"live/{kind}_{run}"
        stamp = time.time_ns()
        records = list(self._records(key, kind, rows, source or run))
        primary_kind = {"posts": "Bài viết", "members": "Người dùng", "comments": "Bình luận", "reactions": "Reaction"}[kind]
        primary = [r for r in records if r[1] == primary_kind]
        ids = {(r[2], r[5] if kind == "reactions" else "") for r in primary}
        query_ids = list({uid for uid, _ in ids})
        before = set()
        with self.db:
            for offset in range(0, len(query_ids), 400):
                chunk = query_ids[offset:offset + 400]
                found = self.db.execute("SELECT DISTINCT ident,source FROM entries WHERE kind=? AND ident IN (" + ",".join("?" for _ in chunk) + ")", (primary_kind, *chunk))
                before.update((uid, origin if kind == "reactions" else "") for uid, origin in found)
            self.db.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?)", (key, stamp, 0))
            self.db.executemany("INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?,?)", records)
            self._sources(key, kind, rows, stamp)
        return {"new": len(ids - before), "duplicate": len(ids & before), "total": len(ids)}

    def set_label(self, uids, label):
        if label.strip():
            with self.db:
                self.db.executemany("INSERT OR IGNORE INTO uid_labels VALUES (?,?)", ((uid, label.strip()) for uid in uids))

    def set_list(self, uids, name, remove=False):
        name = name.strip()
        if not name:
            return
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO recipient_lists VALUES (?)", (name,))
            self.db.executemany("DELETE FROM recipient_members WHERE name=? AND uid=?" if remove else
                                "INSERT OR IGNORE INTO recipient_members VALUES (?,?)", ((name, uid) for uid in uids))

    def delete_list(self, name):
        with self.db:
            self.db.execute("DELETE FROM recipient_members WHERE name=?", (name,))
            self.db.execute("DELETE FROM recipient_lists WHERE name=?", (name,))

    def block(self, uids, blocked=True):
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO contact_blocks VALUES (?)" if blocked else
                                "DELETE FROM contact_blocks WHERE uid=?", ((uid,) for uid in uids))

    def contact_reason(self, uid, campaign=""):
        if self.db.execute("SELECT 1 FROM contact_blocks WHERE uid=?", (uid,)).fetchone():
            return "Không liên hệ"
        if campaign and self.db.execute("SELECT 1 FROM sms_history WHERE uid=? AND campaign=? AND status IN ('sending','attempted','confirmed')",
                                       (uid, campaign)).fetchone():
            return "Đã xử lý trong chiến dịch"
        return ""

    def sms_record(self, uid, campaign, account, status, detail=""):
        with self.db:
            cursor = self.db.execute("INSERT INTO sms_history(uid,campaign,account,status,detail,stamp) VALUES (?,?,?,?,?,?)",
                                    (uid, campaign, account, status, detail, time.time_ns()))
        return cursor.lastrowid

    def claim_sms(self, uid, campaign, account):
        # Serialize eligibility check + reservation across concurrent workers.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            reason = self.contact_reason(uid, campaign)
            if reason:
                self.db.rollback()
                return None, reason
            cursor = self.db.execute("INSERT INTO sms_history(uid,campaign,account,status,detail,stamp) VALUES (?,?,?,?,?,?)",
                                    (uid, campaign, account, "sending", "", time.time_ns()))
            self.db.commit()
            return cursor.lastrowid, ""
        except Exception:
            self.db.rollback()
            raise

    def sms_finish(self, ident, status, detail=""):
        with self.db:
            self.db.execute("UPDATE sms_history SET status=?,detail=? WHERE id=?", (status, detail, ident))

    def uid_detail(self, uid):
        sources = self.db.execute("SELECT DISTINCT kind,source,detail FROM uid_sources WHERE uid=? ORDER BY stamp DESC", (uid,)).fetchall()
        labels = [r[0] for r in self.db.execute("SELECT label FROM uid_labels WHERE uid=?", (uid,))]
        lists = [r[0] for r in self.db.execute("SELECT name FROM recipient_members WHERE uid=?", (uid,))]
        history = self.db.execute("SELECT campaign,status,detail,datetime(stamp/1000000000,'unixepoch','localtime') FROM sms_history WHERE uid=? ORDER BY id DESC LIMIT 100", (uid,)).fetchall()
        profile = self.db.execute("SELECT payload FROM uid_profiles WHERE uid=?", (uid,)).fetchone()
        events = self.db.execute("""SELECT DISTINCT s.kind,s.source,coalesce(g.name,''),s.detail,
            datetime(s.stamp/1000000000,'unixepoch','localtime'),coalesce(c.estimated,0)
            FROM uid_sources s LEFT JOIN group_names g ON g.id=s.source
            LEFT JOIN collection_clock c ON c.path=s.path WHERE s.uid=? ORDER BY s.stamp DESC""", (uid,)).fetchall()
        return {"sources": sources, "labels": labels, "lists": lists, "history": history,
                "blocked": bool(self.contact_reason(uid)), "profile": json.loads(profile[0]) if profile else {}, "source_events": events}

    def recipients(self, kind, records, run=""):
        """Resolve selected records to their authors, never treat comment IDs as UIDs."""
        found = {}
        for ident, title, url, source in records:
            if kind == "Bình luận":
                rows = self.db.execute("""SELECT DISTINCT a.uid FROM comment_authors a
                    JOIN visible_entries e ON e.path=a.path AND e.ident=a.comment_id AND e.kind='Bình luận'
                    WHERE a.comment_id=? AND e.source=? AND (?='' OR a.path=?)""",
                    (ident, source, run, run)).fetchall()
                for (uid,) in rows:
                    profile = self.db.execute("SELECT payload FROM uid_profiles WHERE uid=?", (uid,)).fetchone()
                    profile = json.loads(profile[0]) if profile else {}
                    found[uid] = (uid, profile.get("author_name") or profile.get("name") or "bạn",
                                  profile.get("profile_url") or profile.get("url") or "", source)
            elif kind in {"Người dùng", "Reaction"}:
                found[ident] = (ident, title.split(" · ")[0] if kind == "Reaction" else title, url, source)
        return list(found.values())

    def templates(self):
        return self.db.execute("SELECT name,content FROM message_templates ORDER BY name").fetchall()

    def post_counts(self, ids, run=""):
        result = {}
        ids = list(dict.fromkeys(ids))
        for offset in range(0, len(ids), 400):
            chunk = ids[offset:offset + 400]
            rows = self.db.execute("""SELECT m.post_id,m.payload FROM post_metrics m
                JOIN visible_runs r ON r.path=m.path
                WHERE m.post_id IN (""" + ",".join("?" for _ in chunk) + """)
                AND (?='' OR m.path=?) ORDER BY r.stamp DESC,m.path DESC""", (*chunk, run, run))
            for ident, payload in rows:
                result.setdefault(ident, json.loads(payload))
        return result

    def save_template(self, name, content):
        if not name.strip() or not content.strip():
            raise ValueError("Hãy nhập tên và nội dung mẫu.")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO message_templates VALUES (?,?)", (name.strip(), content))

    def delete_template(self, name):
        with self.db:
            self.db.execute("DELETE FROM message_templates WHERE name=?", (name,))

    def campaign_results(self, campaign):
        return self.db.execute("""SELECT h.uid,h.status,h.detail,h.account,
            datetime(h.stamp/1000000000,'unixepoch','localtime') FROM sms_history h
            WHERE h.campaign=? AND h.id=(SELECT max(x.id) FROM sms_history x
              WHERE x.uid=h.uid AND x.campaign=h.campaign) ORDER BY h.id DESC""", (campaign,)).fetchall()

    def retry_recipients(self, campaign):
        recipients = []
        for uid, status, *_ in self.campaign_results(campaign):
            if status == "failed" and not self.contact_reason(uid, campaign):
                profile = self.uid_detail(uid)["profile"]
                recipients.append({"user_id": uid, "name": profile.get("author_name") or profile.get("name") or "bạn"})
        return recipients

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
                    yield path, "Người dùng", uid, name, url, post or str(row.get("group_id") or stem)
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

    def unique_uid_sources(self):
        return [row[0] for row in self.db.execute("""
            SELECT DISTINCT s.source FROM uid_sources s
            JOIN visible_runs r ON r.path=s.path
            WHERE trim(s.source)!='' AND EXISTS (
                SELECT 1 FROM visible_entries e
                WHERE e.path=s.path AND e.kind='Người dùng' AND e.ident=s.uid
            ) ORDER BY s.source COLLATE NOCASE, s.source
        """)]

    def rows(self, kind, search="", run="", source="", limit=None, offset=0, count=False, filters=None):
        filters = filters or {}
        def execute(query, params):
            if count:
                return self.db.execute("SELECT count(*) FROM (" + query + ")", params).fetchone()[0]
            if limit is not None:
                query += " LIMIT ? OFFSET ?"
                params = (*params, max(1, int(limit)), max(0, int(offset)))
            return self.db.execute(query, params).fetchall()
        if kind == "Thùng rác":
            return execute("""SELECT ident,title,scope,kind FROM trash WHERE
                instr(lower(ident || ' ' || title || ' ' || kind),lower(?)) ORDER BY rowid DESC""",
                (search,))
        if kind == "Lần thu thập":
            return execute("""SELECT path,datetime(stamp/1000000000,'unixepoch','localtime')
                || coalesce((SELECT ' · ' || label FROM run_status WHERE path=runs.path),''),
                '',(SELECT count(*) FROM visible_entries e WHERE e.path=runs.path AND e.kind=
                  CASE WHEN path LIKE '%/comments_%' THEN 'Bình luận'
                       WHEN path LIKE '%/posts_%' THEN 'Bài viết'
                       WHEN path LIKE '%/reactions_%' THEN 'Reaction' ELSE 'Người dùng' END)
                FROM visible_runs runs WHERE instr(lower(path),lower(?)) ORDER BY stamp DESC,path""", (search,))
        extra = ""
        params = [kind, run, run, source, source, search]
        if kind == "Bình luận" and search:
            terms = [term.strip().casefold() for term in search.split(",") if term.strip()]
            if terms:
                params[-1] = ""
                extra += " AND (" + " OR ".join("instr(casefold(e.title),?)>0" for _ in terms) + ")"
                params.extend(terms)
        if kind == "Người dùng":
            for name, table, column in [("label", "uid_labels", "label"), ("list", "recipient_members", "name")]:
                if filters.get(name):
                    extra += f" AND EXISTS (SELECT 1 FROM {table} f WHERE f.uid=e.ident AND f.{column}=?)"
                    params.append(filters[name])
            source_clauses = []
            for name, expression in [("origin", "s.kind=?"), ("reaction", "s.kind='reactions' AND replace(replace(upper(s.detail),'ANGER','ANGRY'),'SUPPORT','CARE')=?"), ("source", "s.source=?"),
                                     ("since", "date(s.stamp/1000000000,'unixepoch','localtime')>=?"),
                                     ("until", "date(s.stamp/1000000000,'unixepoch','localtime')<=?")]:
                if filters.get(name):
                    source_clauses.append(expression)
                    params.append(filters[name])
            if source_clauses:
                extra += " AND EXISTS (SELECT 1 FROM uid_sources s JOIN visible_runs vr ON vr.path=s.path WHERE s.uid=e.ident AND " + " AND ".join(source_clauses) + ")"
            if filters.get("contact") == "blocked":
                extra += " AND EXISTS (SELECT 1 FROM contact_blocks b WHERE b.uid=e.ident)"
            elif filters.get("contact") == "available":
                extra += " AND NOT EXISTS (SELECT 1 FROM contact_blocks b WHERE b.uid=e.ident)"
            elif filters.get("contact") == "contacted":
                extra += " AND EXISTS (SELECT 1 FROM sms_history h WHERE h.uid=e.ident AND h.status IN ('attempted','confirmed'))"
            elif filters.get("contact") == "new":
                extra += " AND NOT EXISTS (SELECT 1 FROM sms_history h WHERE h.uid=e.ident AND h.status IN ('sending','attempted','confirmed'))"
        return execute("""
            WITH filtered AS (
                SELECT e.*, row_number() OVER (
                    PARTITION BY kind,ident,CASE WHEN kind='Reaction' THEN source ELSE '' END
                    ORDER BY CASE WHEN kind='Người dùng' AND title='' THEN 1 ELSE 0 END, stamp DESC,e.path DESC) AS position
                FROM visible_entries e JOIN runs USING(path)
                WHERE kind=? AND (?='' OR path=?) AND (?='' OR source=?)
                  AND instr(lower(ident || ' ' || title || ' ' || source),lower(?))
        """ + extra + """
            ) SELECT ident,title,url,CASE WHEN kind='Người dùng' THEN coalesce(
                (SELECT group_concat(DISTINCT CASE WHEN s.kind='members' THEN coalesce(g.name,'Nhóm chưa có tên · ' || s.source)
                    ELSE CASE WHEN s.kind='comments' THEN 'Bình luận · ' ELSE 'Reaction · ' END ||
                    strftime('%d/%m/%Y',s.stamp/1000000000,'unixepoch','localtime') ||
                    CASE WHEN c.estimated=1 THEN ' (ước tính)' ELSE '' END END)
                 FROM uid_sources s LEFT JOIN group_names g ON g.id=s.source
                 LEFT JOIN collection_clock c ON c.path=s.path WHERE s.uid=filtered.ident), source)
                ELSE source END AS source FROM filtered WHERE position=1 ORDER BY title,ident,source
        """, tuple(params))
