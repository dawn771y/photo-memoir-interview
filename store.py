"""SQLite-backed interviews, with a separate record of permission and session state."""
import re
import sqlite3
from contextlib import closing, contextmanager

MAX_IMAGE_BYTES = 8 * 1024 * 1024

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS interviews (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'ready',
    light_rounds INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY,
    interview_id INTEGER NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    anchor TEXT NOT NULL,
    mime TEXT,
    image BLOB
);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY,
    interview_id INTEGER NOT NULL REFERENCES interviews(id) ON DELETE CASCADE,
    words TEXT NOT NULL,
    use_state TEXT NOT NULL,
    share_ai INTEGER NOT NULL DEFAULT 0,
    event_year TEXT NOT NULL DEFAULT '',
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class UserError(ValueError):
    pass


def image_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise UserError("请上传 JPG、PNG 或 WebP 图片。")


def field(values, name, limit, *, required=False):
    value = values.get(name, "")
    if not isinstance(value, str):
        raise UserError("文字字段格式无效。")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise UserError(f"请检查字段长度，最多 {limit} 个字符。")
    return value


class Store:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @contextmanager
    def transaction(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def interview(db, project):
        result = db.execute("SELECT * FROM interviews WHERE id = ?", (project,)).fetchone()
        if result is None:
            raise UserError("找不到这场访谈。")
        return result

    def list(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM interviews ORDER BY id DESC")]

    def create(self, data):
        title = field(data, "title", 80, required=True)
        with self.transaction() as db:
            return db.execute("INSERT INTO interviews (title) VALUES (?)", (title,)).lastrowid

    def snapshot(self, project):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            interview = dict(self.interview(db, project))
            photos = db.execute(
                """SELECT id, anchor, mime FROM photos WHERE interview_id = ? ORDER BY id DESC""",
                (project,),
            )
            turns = db.execute("SELECT * FROM turns WHERE interview_id = ? ORDER BY id DESC", (project,))
            return {
                "interview": interview,
                "photos": [dict(row) for row in photos],
                "turns": [dict(row) for row in turns],
            }

    def photo(self, project, photo_id):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT mime, image FROM photos WHERE id = ? AND interview_id = ?", (photo_id, project)
            ).fetchone()
            if row is None or row["image"] is None:
                raise UserError("图片不存在。")
            return row["mime"], row["image"]

    def add_photo(self, project, data, image):
        anchor = field(data, "anchor", 120, required=True)
        if image and len(image) > MAX_IMAGE_BYTES:
            raise UserError("图片超过 8 MB。")
        mime = image_type(image) if image else None
        with self.transaction() as db:
            self.interview(db, project)
            db.execute(
                "INSERT INTO photos (interview_id, anchor, mime, image) VALUES (?, ?, ?, ?)",
                (project, anchor, mime, image or None),
            )

    def remove(self, project, kind, item_id):
        if kind not in ("photos", "turns"):
            raise UserError("无效的记录类型。")
        with self.transaction() as db:
            self.interview(db, project)
            db.execute(f"DELETE FROM {kind} WHERE id = ? AND interview_id = ?", (item_id, project))

    def add_turn(self, project, data):
        signal = field(data, "signal", 16, required=True)
        use_state = field(data, "use_state", 16, required=True)
        if signal not in ("normal", "slow", "pause", "end", "light"):
            raise UserError("请选择这一轮的访谈状态。")
        if use_state not in ("skip", "draft", "private", "approved"):
            raise UserError("请选择口述的使用范围。")
        if use_state == "skip":
            words, year = "", ""
        else:
            words = field(data, "words", 8000, required=True)
            year = field(data, "year", 48)
        if signal in ("pause", "end") and use_state == "approved":
            raise UserError("请先记录暂停或结束。等老人确认后，可再单独调整这条口述的使用范围。")

        with self.transaction() as db:
            interview = self.interview(db, project)
            state, rounds = interview["state"], interview["light_rounds"]
            if state == "ended":
                raise UserError("这场访谈已结束。请为下一次聊天新建访谈。")
            if signal == "light":
                if state != "paused":
                    raise UserError("轻松交流轮次只在暂停后记录。")
                rounds += 1
            elif signal == "end":
                state, rounds = "ended", 0
            elif signal == "pause":
                state, rounds = "paused", 0
            elif state not in ("paused", "slow"):
                state = "slow" if signal == "slow" else "ready"
            elif state == "paused" and signal == "slow":
                rounds = 0

            db.execute(
                "UPDATE interviews SET state = ?, light_rounds = ? WHERE id = ?",
                (state, rounds, project),
            )
            if words:
                share_ai = int(
                    data.get("share_ai") == "on"
                    and use_state in ("draft", "approved")
                    and signal == "normal"
                    and state == "ready"
                )
                db.execute(
                    """INSERT INTO turns (interview_id, words, use_state, share_ai, event_year)
                       VALUES (?, ?, ?, ?, ?)""",
                    (project, words, use_state, share_ai, year),
                )

    def resume(self, project, data):
        if data.get("confirmed") != "on":
            raise UserError("需要老人明确愿意继续，并同意你将要聊的话题。")
        with self.transaction() as db:
            interview = self.interview(db, project)
            state = interview["state"]
            if state not in ("slow", "paused"):
                raise UserError("当前没有可以恢复的访谈。")
            if state == "paused" and interview["light_rounds"] < 2:
                raise UserError("请先尊重暂停。老人愿意聊天时，记录两轮轻松交流再判断。")
            db.execute("UPDATE interviews SET state = 'ready', light_rounds = 0 WHERE id = ?", (project,))

    def review_turn(self, project, turn_id, data):
        use_state = field(data, "use_state", 16, required=True)
        if use_state not in ("draft", "private", "approved"):
            raise UserError("无效的使用范围。")
        share_ai = int(data.get("share_ai") == "on" and use_state != "private")
        with self.transaction() as db:
            turn = db.execute(
                "SELECT words, event_year FROM turns WHERE id = ? AND interview_id = ?",
                (turn_id, project),
            ).fetchone()
            if turn is None:
                raise UserError("找不到这条口述，可能已被删除。")
            words = field(data, "words", 8000, required=True) if "words" in data else turn["words"]
            year = field(data, "year", 48) if "year" in data else turn["event_year"]
            db.execute(
                """UPDATE turns
                   SET words = ?, event_year = ?, use_state = ?, share_ai = ?
                   WHERE id = ? AND interview_id = ?""",
                (words, year, use_state, share_ai, turn_id, project),
            )


def markdown_text(value):
    value = re.sub(r"[\r\n]+", " ", value)
    return re.sub(r"([\\`*_{}\[\]<>()#+!|~])", r"\\\1", value)


def memoir_markdown(snapshot):
    rows = [row for row in snapshot["turns"] if row["use_state"] == "approved"]
    if not rows:
        raise UserError("请先确认至少一条允许入书的口述。")

    def year_key(row):
        match = re.fullmatch(r"\d{4}", row["event_year"])
        return (match is None, int(match[0]) if match else 0, row["id"])

    lines = ["# 回忆录口述素材", "", "以下为已获准入书的口述，按已明确的年份排列。", ""]
    for row in sorted(rows, key=year_key):
        year = markdown_text(row["event_year"] or "未提供年份")
        source = row["id"]
        lines.extend([f"## {year} · 口述 {source}", ""])
        for line in row["words"].splitlines():
            lines.append(f"> {markdown_text(line)}")
        lines.append("")
    return "\n".join(lines)
