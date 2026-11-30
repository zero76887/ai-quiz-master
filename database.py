"""SQLite persistence and question bank loading for AI Quiz Master."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = PROJECT_DIR / "data" / "quiz_master.db"
DEFAULT_QUESTIONS_PATH = PROJECT_DIR / "data" / "questions.json"


class Database:
    """Small local database wrapper used by both GUI and terminal demo."""

    def __init__(
        self,
        db_path: str | Path = DEFAULT_DB_PATH,
        questions_path: str | Path = DEFAULT_QUESTIONS_PATH,
    ) -> None:
        self.db_path = str(db_path)
        self.questions_path = Path(questions_path)
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.initialize()

    def initialize(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS questions (
                id TEXT PRIMARY KEY,
                subject_group TEXT NOT NULL,
                topic TEXT NOT NULL,
                difficulty INTEGER NOT NULL CHECK (difficulty BETWEEN 1 AND 3),
                text TEXT NOT NULL,
                options_json TEXT NOT NULL,
                correct_index INTEGER NOT NULL CHECK (correct_index BETWEEN 0 AND 3),
                explanation TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                topic TEXT NOT NULL,
                planned_count INTEGER NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT
            );
            CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL REFERENCES sessions(id),
                user_id INTEGER NOT NULL REFERENCES users(id),
                question_id TEXT NOT NULL REFERENCES questions(id),
                selected_index INTEGER NOT NULL CHECK (selected_index BETWEEN 0 AND 3),
                is_correct INTEGER NOT NULL CHECK (is_correct IN (0, 1)),
                elapsed_seconds REAL,
                created_at TEXT NOT NULL,
                UNIQUE(session_id, question_id)
            );
            CREATE INDEX IF NOT EXISTS idx_attempts_user_question
                ON attempts(user_id, question_id);
            CREATE INDEX IF NOT EXISTS idx_sessions_user
                ON sessions(user_id, started_at DESC);
            """
        )
        self.connection.commit()
        self._import_questions()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _normalize_name(name: str) -> tuple[str, str]:
        clean = " ".join(name.split())
        if not clean:
            raise ValueError("اكتب اسمًا قبل إنشاء الملف الشخصي.")
        return clean, clean.casefold()

    def _load_question_data(self) -> list[dict[str, Any]]:
        if not self.questions_path.exists():
            raise FileNotFoundError(f"ملف بنك الأسئلة غير موجود: {self.questions_path}")
        try:
            data = json.loads(self.questions_path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, UnicodeError) as exc:
            raise ValueError(f"ملف الأسئلة ليس JSON صالحًا أو ترميزه غير صالح: {exc}") from exc
        if not isinstance(data, list):
            raise ValueError("يجب أن يحتوي ملف الأسئلة على قائمة من الأسئلة.")

        required = {"id", "subject_group", "topic", "difficulty", "text", "options", "correct_index", "explanation"}
        seen: set[str] = set()
        for number, question in enumerate(data, start=1):
            if not isinstance(question, dict) or not required.issubset(question):
                raise ValueError(f"السؤال رقم {number} لا يحتوي على كل الحقول المطلوبة.")
            if not all(
                isinstance(question[key], str) and question[key].strip()
                for key in ("id", "subject_group", "topic", "text", "explanation")
            ):
                raise ValueError(f"السؤال رقم {number} يحتوي على حقل نصي فارغ.")
            if question["id"] in seen:
                raise ValueError(f"معرّف السؤال مكرر: {question['id']}")
            seen.add(question["id"])
            if isinstance(question["difficulty"], bool) or not isinstance(question["difficulty"], int) or question["difficulty"] not in (1, 2, 3):
                raise ValueError(f"صعوبة السؤال {question['id']} يجب أن تكون 1 أو 2 أو 3.")
            if not isinstance(question["options"], list) or len(question["options"]) != 4:
                raise ValueError(f"السؤال {question['id']} يجب أن يحتوي على أربعة اختيارات.")
            if any(not isinstance(option, str) or not option.strip() for option in question["options"]):
                raise ValueError(f"اختيارات السؤال {question['id']} يجب ألا تكون فارغة.")
            if isinstance(question["correct_index"], bool) or not isinstance(question["correct_index"], int) or question["correct_index"] not in range(4):
                raise ValueError(f"رقم الإجابة الصحيحة في السؤال {question['id']} غير صالح.")
        return data

    def _import_questions(self) -> None:
        data = self._load_question_data()
        with self.connection:
            self.connection.executemany(
                """INSERT OR IGNORE INTO questions
                   (id, subject_group, topic, difficulty, text, options_json, correct_index, explanation)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        q["id"], q["subject_group"], q["topic"], q["difficulty"], q["text"],
                        json.dumps(q["options"], ensure_ascii=False), q["correct_index"], q["explanation"],
                    )
                    for q in data
                ],
            )

    @staticmethod
    def _question_from_row(row: sqlite3.Row) -> dict[str, Any]:
        question = dict(row)
        question["options"] = json.loads(question.pop("options_json"))
        return question

    def list_users(self) -> list[dict[str, Any]]:
        rows = self.connection.execute("SELECT id, name FROM users ORDER BY name COLLATE NOCASE").fetchall()
        return [dict(row) for row in rows]

    def create_user(self, name: str) -> dict[str, Any]:
        clean, key = self._normalize_name(name)
        try:
            cursor = self.connection.execute(
                "INSERT INTO users(name, name_key, created_at) VALUES (?, ?, ?)",
                (clean, key, self._now()),
            )
            self.connection.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError("هذا الاسم مستخدم بالفعل؛ اختر اسمًا آخر أو اختر الملف الموجود.") from exc
        return {"id": cursor.lastrowid, "name": clean}

    def list_topics(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """SELECT topic, subject_group, COUNT(*) AS question_count
               FROM questions GROUP BY topic, subject_group ORDER BY topic"""
        ).fetchall()
        return [dict(row) for row in rows]

    def get_topic_capacity(self, topic: str) -> dict[str, int]:
        """Return exact-topic and same-subject counts for the quiz length control."""
        row = self.connection.execute(
            "SELECT subject_group FROM questions WHERE topic = ? LIMIT 1", (topic,)
        ).fetchone()
        if row is None:
            return {"topic_count": 0, "subject_count": 0}
        exact = self.connection.execute(
            "SELECT COUNT(*) FROM questions WHERE topic = ?", (topic,)
        ).fetchone()[0]
        subject = self.connection.execute(
            "SELECT COUNT(*) FROM questions WHERE subject_group = ?", (row["subject_group"],)
        ).fetchone()[0]
        return {"topic_count": int(exact), "subject_count": int(subject)}

    def get_topic_inventory(self, topic: str) -> dict[int, int]:
        """Number of questions per difficulty level (1 easy, 2 medium, 3 hard) in one topic."""
        rows = self.connection.execute(
            "SELECT difficulty, COUNT(*) AS n FROM questions WHERE topic = ? GROUP BY difficulty",
            (topic,),
        ).fetchall()
        counts = {int(row["difficulty"]): int(row["n"]) for row in rows}
        return {level: counts.get(level, 0) for level in (1, 2, 3)}

    def get_questions(self, topic: str | None = None) -> list[dict[str, Any]]:
        if topic:
            rows = self.connection.execute(
                "SELECT * FROM questions WHERE topic = ? ORDER BY difficulty, id", (topic,)
            ).fetchall()
        else:
            rows = self.connection.execute("SELECT * FROM questions ORDER BY topic, difficulty, id").fetchall()
        return [self._question_from_row(row) for row in rows]

    def create_session(self, user_id: int, topic: str, planned_count: int) -> int:
        cursor = self.connection.execute(
            "INSERT INTO sessions(user_id, topic, planned_count, started_at) VALUES (?, ?, ?, ?)",
            (user_id, topic, planned_count, self._now()),
        )
        self.connection.commit()
        return int(cursor.lastrowid)

    def record_attempt(
        self,
        session_id: int,
        user_id: int,
        question_id: str,
        selected_index: int,
        is_correct: bool,
        elapsed_seconds: float | None = None,
    ) -> None:
        self.connection.execute(
            """INSERT INTO attempts
               (session_id, user_id, question_id, selected_index, is_correct, elapsed_seconds, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (session_id, user_id, question_id, selected_index, int(is_correct), elapsed_seconds, self._now()),
        )
        self.connection.commit()

    def finish_session(self, session_id: int) -> None:
        self.connection.execute(
            "UPDATE sessions SET finished_at = COALESCE(finished_at, ?) WHERE id = ?",
            (self._now(), session_id),
        )
        self.connection.commit()

    def get_attempts(
        self,
        user_id: int,
        topic: str | None = None,
        difficulty: int | None = None,
        session_id: int | None = None,
    ) -> list[dict[str, Any]]:
        query = """SELECT a.id, a.session_id, a.user_id, a.question_id, a.selected_index,
                          a.is_correct, a.elapsed_seconds, a.created_at,
                          q.topic, q.subject_group, q.difficulty, q.correct_index, q.text
                   FROM attempts a JOIN questions q ON q.id = a.question_id
                   WHERE a.user_id = ?"""
        params: list[Any] = [user_id]
        if topic is not None:
            query += " AND q.topic = ?"
            params.append(topic)
        if difficulty is not None:
            query += " AND q.difficulty = ?"
            params.append(difficulty)
        if session_id is not None:
            query += " AND a.session_id = ?"
            params.append(session_id)
        query += " ORDER BY a.id"
        return [dict(row) for row in self.connection.execute(query, params).fetchall()]

    def get_session(self, session_id: int) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def list_open_sessions(self, user_id: int) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """SELECT s.*, COUNT(a.id) AS answered_count
               FROM sessions s LEFT JOIN attempts a ON a.session_id = s.id
               WHERE s.user_id = ? AND s.finished_at IS NULL
               GROUP BY s.id ORDER BY s.started_at DESC""",
            (user_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        self.connection.close()
