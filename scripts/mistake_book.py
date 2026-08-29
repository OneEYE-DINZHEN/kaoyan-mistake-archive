#!/usr/bin/env python3
"""Deterministic local store for the kaoyan-mistake-archive skill.

Python 3.9+; standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import unicodedata
import uuid
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


SCHEMA_VERSION = 1
MISSING = "未提供"
SUBJECTS = ("数学一", "英语二", "848理论力学", "政治")
CONTEXTS = ("做题", "批改", "复习", "提问")
MASTERY_STATUSES = ("未掌握", "掌握中", "已掌握但需间隔复习")
REVIEW_RESULTS = (
    "正确且能解释",
    "正确",
    "正确但猜测",
    "部分正确",
    "错误",
    "跳过",
)
RESULT_ALIASES = {
    "correct_explained": "正确且能解释",
    "mastered": "正确且能解释",
    "correct": "正确",
    "guessed": "正确但猜测",
    "correct_but_guessed": "正确但猜测",
    "partial": "部分正确",
    "wrong": "错误",
    "incorrect": "错误",
    "skipped": "跳过",
    "skip": "跳过",
    **{value: value for value in REVIEW_RESULTS},
}
INTERVAL_DAYS = (1, 3, 7, 14, 30, 60)
POSSIBLE_DUPLICATE_THRESHOLD = 0.82
CJK_RE = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")

CONTENT_FIELDS = {
    "recognizable_description",
    "source",
    "problem_number",
    "problem_text",
    "knowledge_points",
    "user_original_thought",
    "user_original_answer",
    "latest_user_thought",
    "latest_user_answer",
    "first_user_thought",
    "first_user_answer",
    "error_analysis",
    "error_types",
    "correct_approach",
    "key_formulas_methods",
    "pitfall_reminder",
    "user_thought",
    "user_answer",
    "notes",
}


class ValidationError(Exception):
    pass


class PossibleDuplicateError(Exception):
    def __init__(self, candidates: List[Dict[str, Any]]) -> None:
        super().__init__("possible duplicate")
        self.candidates = candidates


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8")


def emit(payload: Dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def local_now() -> datetime:
    return datetime.now().astimezone()


def parse_datetime(value: Optional[str], field: str = "time") -> datetime:
    if not value:
        return local_now()
    candidate = str(value).strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        result = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValidationError(f"{field} 必须是 ISO 8601 时间：{value}") from exc
    if result.tzinfo is None:
        result = result.replace(tzinfo=local_now().tzinfo)
    return result.astimezone()


def parse_stored_datetime(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return parse_datetime(value)
    except ValidationError:
        return None


def iso_time(value: Optional[datetime] = None) -> str:
    return (value or local_now()).astimezone().isoformat(timespec="seconds")


def default_db_path() -> Path:
    explicit_db = os.environ.get("KAOYAN_MISTAKE_DB")
    if explicit_db:
        return Path(explicit_db).expanduser().resolve()
    explicit_dir = os.environ.get("KAOYAN_MISTAKE_BOOK_DIR")
    if explicit_dir:
        return (Path(explicit_dir).expanduser() / "mistakes.sqlite3").resolve()
    return (Path.home() / ".codex" / "data" / "kaoyan-mistake-archive" / "mistakes.sqlite3").resolve()


def resolve_db_path(value: Optional[str]) -> Path:
    if value:
        return Path(value).expanduser().resolve()
    return default_db_path()


def default_export_path(db_path: Path) -> Path:
    explicit_dir = os.environ.get("KAOYAN_MISTAKE_EXPORT_DIR")
    if explicit_dir:
        return (Path(explicit_dir).expanduser() / "错题集.md").resolve()
    return db_path.parent / "错题集.md"


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mistakes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL CHECK (subject IN ('数学一','英语二','848理论力学','政治')),
    recognizable_description TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '未提供',
    problem_number TEXT NOT NULL DEFAULT '未提供',
    problem_text TEXT NOT NULL DEFAULT '未提供',
    dedupe_key TEXT NOT NULL DEFAULT '',
    knowledge_points_json TEXT NOT NULL,
    first_user_thought TEXT NOT NULL,
    first_user_answer TEXT NOT NULL,
    latest_user_thought TEXT NOT NULL,
    latest_user_answer TEXT NOT NULL,
    error_types_json TEXT NOT NULL,
    error_analysis TEXT NOT NULL,
    correct_approach TEXT NOT NULL,
    key_formulas_methods TEXT NOT NULL,
    pitfall_reminder TEXT NOT NULL,
    mastery_status TEXT NOT NULL,
    review_status TEXT NOT NULL,
    last_review_at TEXT,
    last_review_result TEXT NOT NULL DEFAULT '尚未复习',
    next_review_at TEXT,
    exposure_count INTEGER NOT NULL DEFAULT 0 CHECK (exposure_count >= 0),
    error_count INTEGER NOT NULL DEFAULT 0 CHECK (error_count >= 0),
    correct_streak INTEGER NOT NULL DEFAULT 0 CHECK (correct_streak >= 0),
    review_stage INTEGER NOT NULL DEFAULT 0 CHECK (review_stage >= 0),
    repeat_label TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 0 CHECK (priority BETWEEN 0 AND 100),
    possible_duplicate_of INTEGER REFERENCES mistakes(id),
    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0,1)),
    created_at TEXT NOT NULL,
    last_exposed_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mistake_id INTEGER NOT NULL REFERENCES mistakes(id) ON DELETE CASCADE,
    alias_type TEXT NOT NULL,
    alias_key TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mistake_id INTEGER NOT NULL REFERENCES mistakes(id) ON DELETE CASCADE,
    attempt_key TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    context TEXT NOT NULL,
    event_kind TEXT NOT NULL DEFAULT 'mistake' CHECK (event_kind IN ('mistake','review')),
    result TEXT NOT NULL,
    user_thought TEXT NOT NULL,
    user_answer TEXT NOT NULL,
    knowledge_points_json TEXT NOT NULL DEFAULT '[]',
    error_types_json TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    record_snapshot_json TEXT NOT NULL DEFAULT '{}',
    voided_at TEXT,
    void_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (mistake_id, attempt_key)
);

CREATE INDEX IF NOT EXISTS idx_mistakes_subject_active
    ON mistakes(subject, archived, priority DESC);
CREATE INDEX IF NOT EXISTS idx_mistakes_next_review
    ON mistakes(archived, next_review_at);
CREATE INDEX IF NOT EXISTS idx_attempts_mistake_time
    ON attempts(mistake_id, occurred_at, id);
"""


def connect_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path), timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 15000")
    connection.execute("PRAGMA journal_mode = WAL")
    initialize_db(connection)
    return connection


def initialize_db(connection: sqlite3.Connection) -> None:
    connection.executescript(SCHEMA_SQL)
    row = connection.execute(
        "SELECT value FROM metadata WHERE key = 'schema_version'"
    ).fetchone()
    if row is None:
        now = iso_time()
        with connection:
            connection.execute(
                "INSERT INTO metadata(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            connection.execute(
                "INSERT OR IGNORE INTO metadata(key, value) VALUES('created_at', ?)",
                (now,),
            )
    else:
        try:
            version = int(row["value"])
        except (TypeError, ValueError) as exc:
            raise ValidationError("数据库 schema_version 无效") from exc
        if version != SCHEMA_VERSION:
            raise ValidationError(
                f"数据库结构版本为 {version}，脚本只支持 {SCHEMA_VERSION}；请先迁移"
            )
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def public_id(internal_id: int) -> str:
    return f"KMA-{internal_id:06d}"


def parse_record_id(value: Any) -> int:
    if isinstance(value, int):
        if value > 0:
            return value
        raise ValidationError("record_id 必须大于 0")
    text = str(value or "").strip().upper()
    match = re.fullmatch(r"(?:KMA-)?(\d+)", text)
    if not match:
        raise ValidationError(f"无效 record_id：{value}")
    result = int(match.group(1))
    if result <= 0:
        raise ValidationError("record_id 必须大于 0")
    return result


def get_record_row(connection: sqlite3.Connection, record_id: Any) -> sqlite3.Row:
    internal_id = parse_record_id(record_id)
    row = connection.execute("SELECT * FROM mistakes WHERE id = ?", (internal_id,)).fetchone()
    if row is None:
        raise ValidationError(f"找不到记录 {public_id(internal_id)}")
    return row


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = text.replace("\\left", "").replace("\\right", "")
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[，。！？、；：,.!?;:“”‘’`´]", "", text)
    return text


def digest(kind: str, subject: str, value: str) -> str:
    raw = f"{subject}|{normalize_text(value)}".encode("utf-8")
    return f"{kind}:{hashlib.sha256(raw).hexdigest()}"


def meaningful(value: Any) -> bool:
    text = str(value or "").strip()
    return bool(text and text not in {MISSING, "无法辨识"})


def build_aliases(data: Dict[str, Any]) -> List[Tuple[str, str]]:
    subject = data["subject"]
    aliases: List[Tuple[str, str]] = []
    dedupe_key = str(data.get("dedupe_key") or "").strip()
    if meaningful(dedupe_key):
        aliases.append(("dedupe", digest("dedupe", subject, dedupe_key)))
    source = str(data.get("source") or "").strip()
    number = str(data.get("problem_number") or "").strip()
    if meaningful(source) and meaningful(number):
        aliases.append(
            ("source_number", digest("source_number", subject, f"{source}|{number}"))
        )
    problem_text = str(data.get("problem_text") or "").strip()
    if meaningful(problem_text) and len(normalize_text(problem_text)) >= 20:
        aliases.append(("problem_text", digest("problem_text", subject, problem_text)))
    description = str(data.get("recognizable_description") or "").strip()
    if meaningful(description) and len(normalize_text(description)) >= 24:
        aliases.append(("description", digest("description", subject, description)))
    unique: Dict[str, Tuple[str, str]] = {}
    for alias_type, alias_key in aliases:
        unique[alias_key] = (alias_type, alias_key)
    return list(unique.values())


def merge_unique(first: Iterable[str], second: Iterable[str]) -> List[str]:
    result: List[str] = []
    seen = set()
    for item in list(first) + list(second):
        cleaned = str(item).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def json_list(value: Any, field: str, required: bool = True) -> List[str]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    elif value is None and not required:
        return []
    else:
        raise ValidationError(f"{field} 必须是字符串数组")
    result = merge_unique([], [str(item) for item in items])
    if required and not result:
        raise ValidationError(f"{field} 至少需要一项")
    return result


def required_text(payload: Dict[str, Any], field: str) -> str:
    value = str(payload.get(field) or "").strip()
    if not value:
        raise ValidationError(f"缺少必填字段 {field}")
    return value


def optional_text(payload: Dict[str, Any], field: str, default: str = MISSING) -> str:
    value = str(payload.get(field) or "").strip()
    return value or default


def lint_markdown(text: str, field: str) -> List[str]:
    issues: List[str] = []
    if not text:
        return issues

    bracket_depth = 0
    for token in re.finditer(r"\\\[|\\\]", text):
        if token.group(0) == r"\[":
            if bracket_depth:
                issues.append(f"{field}: 展示数学分隔符嵌套")
            bracket_depth += 1
        elif bracket_depth == 0:
            issues.append(f"{field}: 存在未配对的 \\]")
        else:
            bracket_depth -= 1
    if bracket_depth:
        issues.append(f"{field}: 存在未闭合的 \\[")

    dollar_block_tokens = list(re.finditer(r"(?<!\\)\$\$", text))
    if len(dollar_block_tokens) % 2:
        issues.append(f"{field}: 存在未配对的 $$")

    display_spans: List[Tuple[int, int]] = []
    for match in re.finditer(r"\\\[(.*?)\\\]", text, flags=re.DOTALL):
        display_spans.append((match.start(), match.end()))
        if CJK_RE.search(match.group(1)):
            issues.append(f"{field}: 展示数学环境内含中文")
    for match in re.finditer(r"\$\$(.*?)\$\$", text, flags=re.DOTALL):
        display_spans.append((match.start(), match.end()))
        if CJK_RE.search(match.group(1)):
            issues.append(f"{field}: 展示数学环境内含中文")

    if r"\(" in text or r"\)" in text:
        issues.append(f"{field}: 使用了行内数学；公式必须单独使用展示块")

    # English II source text can legitimately contain several currency
    # amounts such as "$5 to $10". Mask standalone currency tokens before
    # checking every remaining single-dollar token, including unclosed math.
    currency_masked = re.sub(
        r"(?<![\w\\])\$\d+(?:,\d{3})*(?:\.\d+)?(?=$|\s|[，。,.!?;:])",
        "CURRENCY",
        text,
    )
    without_display_dollars = re.sub(r"(?<!\\)\$\$", "", currency_masked)
    if re.search(r"(?<!\\)\$", without_display_dollars):
        issues.append(f"{field}: 使用了行内或未闭合的单美元数学分隔符")

    for token in re.finditer(r"\\(?:begin|end)\{[^{}]+\}", text):
        if not any(start <= token.start() < end for start, end in display_spans):
            issues.append(f"{field}: LaTeX 环境必须放在独立展示数学块内")

    delimiter_tokens = ("\\[", "\\]", "$$")
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        for token in delimiter_tokens:
            if token in line and stripped != token:
                issues.append(f"{field}: 第 {line_number} 行的 {token} 必须独占一行")
    return issues


def lint_payload(payload: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    for field in sorted(CONTENT_FIELDS):
        value = payload.get(field)
        if isinstance(value, str):
            issues.extend(lint_markdown(value, field))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                if isinstance(item, str):
                    issues.extend(lint_markdown(item, f"{field}[{index}]"))
    return list(dict.fromkeys(issues))


def validate_latex(payload: Dict[str, Any]) -> None:
    issues = lint_payload(payload)
    if issues:
        raise ValidationError("手机移动端数学排版校验失败：" + "；".join(issues))


UPSERT_KEYS = {
    "subject",
    "recognizable_description",
    "source",
    "problem_number",
    "problem_text",
    "knowledge_points",
    "user_original_thought",
    "user_original_answer",
    "error_types",
    "error_analysis",
    "correct_approach",
    "key_formulas_methods",
    "pitfall_reminder",
    "context",
    "attempt_key",
    "dedupe_key",
    "record_id",
    "force_create",
    "possible_duplicate_of",
    "occurred_at",
}


def normalize_upsert_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    unknown = sorted(set(payload) - UPSERT_KEYS)
    if unknown:
        raise ValidationError("未知字段：" + ", ".join(unknown))
    subject = required_text(payload, "subject")
    if subject not in SUBJECTS:
        raise ValidationError("subject 必须是：" + "、".join(SUBJECTS))
    context = optional_text(payload, "context", "提问")
    if context not in CONTEXTS:
        raise ValidationError("context 必须是：" + "、".join(CONTEXTS))
    normalized: Dict[str, Any] = {
        "subject": subject,
        "recognizable_description": required_text(payload, "recognizable_description"),
        "source": optional_text(payload, "source"),
        "problem_number": optional_text(payload, "problem_number"),
        "problem_text": optional_text(payload, "problem_text"),
        "knowledge_points": json_list(payload.get("knowledge_points"), "knowledge_points"),
        "user_original_thought": optional_text(payload, "user_original_thought"),
        "user_original_answer": optional_text(payload, "user_original_answer"),
        "error_types": json_list(payload.get("error_types"), "error_types"),
        "error_analysis": required_text(payload, "error_analysis"),
        "correct_approach": required_text(payload, "correct_approach"),
        "key_formulas_methods": required_text(payload, "key_formulas_methods"),
        "pitfall_reminder": required_text(payload, "pitfall_reminder"),
        "context": context,
        "attempt_key": optional_text(payload, "attempt_key", f"attempt-{uuid.uuid4().hex}"),
        "dedupe_key": str(payload.get("dedupe_key") or "").strip(),
        "record_id": payload.get("record_id"),
        "force_create": bool(payload.get("force_create", False)),
        "possible_duplicate_of": payload.get("possible_duplicate_of"),
        "occurred_at": iso_time(parse_datetime(payload.get("occurred_at"), "occurred_at")),
        "_provided_fields": set(payload.keys()),
    }
    if normalized["record_id"]:
        normalized["record_id"] = public_id(parse_record_id(normalized["record_id"]))
    if normalized["possible_duplicate_of"]:
        normalized["possible_duplicate_of"] = public_id(
            parse_record_id(normalized["possible_duplicate_of"])
        )
    validate_latex(normalized)
    return normalized


def load_payload(path: str) -> Dict[str, Any]:
    try:
        if path == "-":
            value = json.load(sys.stdin)
        else:
            with open(path, "r", encoding="utf-8-sig") as handle:
                value = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"无法读取 JSON 载荷：{exc}") from exc
    if not isinstance(value, dict):
        raise ValidationError("JSON 载荷顶层必须是对象")
    return value


def ngrams(value: str, size: int = 2) -> set:
    if len(value) < size:
        return {value} if value else set()
    return {value[index : index + size] for index in range(len(value) - size + 1)}


def text_similarity(left: str, right: str) -> float:
    a = normalize_text(left)
    b = normalize_text(right)
    if not a or not b:
        return 0.0
    ratio = SequenceMatcher(None, a, b, autojunk=False).ratio()
    a_set = ngrams(a)
    b_set = ngrams(b)
    union = a_set | b_set
    jaccard = len(a_set & b_set) / len(union) if union else 0.0
    return max(ratio, 0.65 * jaccard + 0.35 * ratio)


def exact_alias_match(
    connection: sqlite3.Connection,
    aliases: Sequence[Tuple[str, str]],
    probe: Optional[Dict[str, Any]] = None,
) -> Optional[sqlite3.Row]:
    matches: Dict[int, sqlite3.Row] = {}
    for alias_type, alias_key in aliases:
        row = connection.execute(
            """
            SELECT m.* FROM aliases a
            JOIN mistakes m ON m.id = a.mistake_id
            WHERE a.alias_key = ?
            """,
            (alias_key,),
        ).fetchone()
        if row is not None:
            if probe is not None and alias_type in {"problem_text", "description"}:
                source_conflict = (
                    meaningful(probe.get("source"))
                    and meaningful(row["source"])
                    and normalize_text(probe["source"]) != normalize_text(row["source"])
                )
                number_conflict = (
                    meaningful(probe.get("problem_number"))
                    and meaningful(row["problem_number"])
                    and normalize_text(probe["problem_number"])
                    != normalize_text(row["problem_number"])
                )
                if source_conflict or number_conflict:
                    continue
            matches[row["id"]] = row
    if len(matches) > 1:
        identifiers = "、".join(public_id(item) for item in sorted(matches))
        raise ValidationError(
            f"精确去重键分别指向多个记录（{identifiers}）；为防止覆盖，尚未写入，请先更正去重键"
        )
    return next(iter(matches.values()), None)


def candidate_summary(row: sqlite3.Row, score: float, match_type: str) -> Dict[str, Any]:
    return {
        "record_id": public_id(row["id"]),
        "subject": row["subject"],
        "recognizable_description": row["recognizable_description"],
        "source": row["source"],
        "problem_number": row["problem_number"],
        "score": round(score, 4),
        "match_type": match_type,
        "archived": bool(row["archived"]),
    }


def find_candidates(
    connection: sqlite3.Connection,
    subject: str,
    query: str,
    source: str = MISSING,
    problem_number: str = MISSING,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    if subject not in SUBJECTS:
        raise ValidationError("subject 必须是：" + "、".join(SUBJECTS))
    query = str(query or "").strip()
    if not query:
        raise ValidationError("find 需要非空 query")
    probe = {
        "subject": subject,
        "recognizable_description": query,
        "problem_text": query,
        "source": source or MISSING,
        "problem_number": problem_number or MISSING,
        "dedupe_key": "",
    }
    exact = exact_alias_match(connection, build_aliases(probe), probe)
    if exact is not None:
        return [candidate_summary(exact, 1.0, "exact")]

    rows = connection.execute(
        "SELECT * FROM mistakes WHERE subject = ? ORDER BY archived, updated_at DESC",
        (subject,),
    ).fetchall()
    candidates: List[Dict[str, Any]] = []
    for row in rows:
        score = max(
            text_similarity(query, row["recognizable_description"]),
            text_similarity(query, row["problem_text"]),
        )
        if meaningful(source) and normalize_text(source) == normalize_text(row["source"]):
            score = min(1.0, score + 0.08)
        if meaningful(problem_number) and normalize_text(problem_number) == normalize_text(
            row["problem_number"]
        ):
            score = min(1.0, score + 0.15)
        if score >= 0.35:
            candidates.append(candidate_summary(row, score, "similar"))
    candidates.sort(key=lambda item: (-item["score"], item["archived"], item["record_id"]))
    return candidates[: max(1, limit)]


def repeat_label(error_count: int) -> str:
    if error_count == 2:
        return "二刷仍错"
    if error_count >= 3:
        return f"重复错误（{error_count} 次）"
    return ""


def calculate_priority(error_count: int, mastery_status: str) -> int:
    mastery_bonus = {"未掌握": 25, "掌握中": 15, "已掌握但需间隔复习": 0}
    repeat_bonus = min(30, max(0, error_count - 1) * 10)
    return max(0, min(100, 45 + mastery_bonus.get(mastery_status, 0) + repeat_bonus))


def next_review_time(moment: datetime, stage: int) -> str:
    index = max(0, min(stage - 1, len(INTERVAL_DAYS) - 1))
    return iso_time(moment + timedelta(days=INTERVAL_DAYS[index]))


def effective_review_status(row: sqlite3.Row, now: Optional[datetime] = None) -> str:
    if row["archived"]:
        return "已归档"
    due_at = parse_stored_datetime(row["next_review_at"])
    if due_at is not None and due_at <= (now or local_now()):
        return "已到期"
    return row["review_status"]


def attempt_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "attempt_key": row["attempt_key"],
        "occurred_at": row["occurred_at"],
        "context": row["context"],
        "event_kind": row["event_kind"],
        "result": row["result"],
        "user_thought": row["user_thought"],
        "user_answer": row["user_answer"],
        "knowledge_points": json.loads(row["knowledge_points_json"]),
        "error_types": json.loads(row["error_types_json"]),
        "notes": row["notes"],
        "voided_at": row["voided_at"],
        "void_reason": row["void_reason"],
    }


def record_to_dict(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    include_attempts: bool = False,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "record_id": public_id(row["id"]),
        "subject": row["subject"],
        "recognizable_description": row["recognizable_description"],
        "source": row["source"],
        "problem_number": row["problem_number"],
        "problem_text": row["problem_text"],
        "knowledge_points": json.loads(row["knowledge_points_json"]),
        "first_user_thought": row["first_user_thought"],
        "first_user_answer": row["first_user_answer"],
        "latest_user_thought": row["latest_user_thought"],
        "latest_user_answer": row["latest_user_answer"],
        "error_types": json.loads(row["error_types_json"]),
        "error_analysis": row["error_analysis"],
        "correct_approach": row["correct_approach"],
        "key_formulas_methods": row["key_formulas_methods"],
        "pitfall_reminder": row["pitfall_reminder"],
        "mastery_status": row["mastery_status"],
        "review_status": effective_review_status(row, now),
        "stored_review_status": row["review_status"],
        "last_review_at": row["last_review_at"],
        "last_review_result": row["last_review_result"],
        "next_review_at": row["next_review_at"],
        "exposure_count": row["exposure_count"],
        "error_count": row["error_count"],
        "correct_streak": row["correct_streak"],
        "review_stage": row["review_stage"],
        "repeat_label": row["repeat_label"],
        "priority": row["priority"],
        "possible_duplicate_of": (
            public_id(row["possible_duplicate_of"]) if row["possible_duplicate_of"] else None
        ),
        "archived": bool(row["archived"]),
        "created_at": row["created_at"],
        "last_exposed_at": row["last_exposed_at"],
        "updated_at": row["updated_at"],
    }
    if include_attempts:
        attempts = connection.execute(
            "SELECT * FROM attempts WHERE mistake_id = ? ORDER BY occurred_at, id",
            (row["id"],),
        ).fetchall()
        result["attempts"] = [attempt_to_dict(item) for item in attempts]
    return result


def insert_aliases(
    connection: sqlite3.Connection, record_id: int, aliases: Sequence[Tuple[str, str]], now: str
) -> List[str]:
    warnings: List[str] = []
    for alias_type, alias_key in aliases:
        owner = connection.execute(
            "SELECT mistake_id FROM aliases WHERE alias_key = ?", (alias_key,)
        ).fetchone()
        if owner is not None and owner["mistake_id"] != record_id:
            warnings.append(
                f"{alias_type} 去重键已属于 {public_id(owner['mistake_id'])}，本记录未绑定该键"
            )
            continue
        connection.execute(
            "INSERT OR IGNORE INTO aliases(mistake_id, alias_type, alias_key, created_at) VALUES(?,?,?,?)",
            (record_id, alias_type, alias_key, now),
        )
    return warnings


def rebuild_aliases(connection: sqlite3.Connection, record_id: int) -> List[str]:
    row = get_record_row(connection, record_id)
    connection.execute("DELETE FROM aliases WHERE mistake_id=?", (record_id,))
    alias_data = {
        "subject": row["subject"],
        "recognizable_description": row["recognizable_description"],
        "source": row["source"],
        "problem_number": row["problem_number"],
        "problem_text": row["problem_text"],
        "dedupe_key": row["dedupe_key"],
    }
    return insert_aliases(connection, record_id, build_aliases(alias_data), iso_time())


def create_attempt(
    connection: sqlite3.Connection,
    record_id: int,
    attempt_key: str,
    occurred_at: str,
    context: str,
    event_kind: str,
    result: str,
    user_thought: str,
    user_answer: str,
    knowledge_points: Sequence[str],
    error_types: Sequence[str],
    notes: str,
) -> int:
    now = iso_time()
    cursor = connection.execute(
        """
        INSERT INTO attempts(
            mistake_id, attempt_key, occurred_at, context, event_kind, result,
            user_thought, user_answer, knowledge_points_json, error_types_json, notes,
            created_at, updated_at
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            record_id,
            attempt_key,
            occurred_at,
            context,
            event_kind,
            result,
            user_thought,
            user_answer,
            json.dumps(list(knowledge_points), ensure_ascii=False),
            json.dumps(list(error_types), ensure_ascii=False),
            notes,
            now,
            now,
        ),
    )
    return int(cursor.lastrowid)


def snapshot_record(connection: sqlite3.Connection, record_id: int) -> Dict[str, Any]:
    row = get_record_row(connection, record_id)
    return {
        "subject": row["subject"],
        "recognizable_description": row["recognizable_description"],
        "source": row["source"],
        "problem_number": row["problem_number"],
        "problem_text": row["problem_text"],
        "dedupe_key": row["dedupe_key"],
        "error_analysis": row["error_analysis"],
        "correct_approach": row["correct_approach"],
        "key_formulas_methods": row["key_formulas_methods"],
        "pitfall_reminder": row["pitfall_reminder"],
        "possible_duplicate_of": row["possible_duplicate_of"],
    }


def save_attempt_snapshot(
    connection: sqlite3.Connection, attempt_id: int, record_id: int
) -> None:
    connection.execute(
        "UPDATE attempts SET record_snapshot_json=?, updated_at=? WHERE id=?",
        (
            json.dumps(snapshot_record(connection, record_id), ensure_ascii=False),
            iso_time(),
            attempt_id,
        ),
    )


def export_warning(connection: sqlite3.Connection, db_path: Path) -> Tuple[Optional[str], List[str]]:
    output = default_export_path(db_path)
    try:
        export_markdown(connection, output)
        return str(output), []
    except (OSError, sqlite3.Error, ValidationError) as exc:
        return None, [f"数据库已更新，但 Markdown 导出失败：{exc}"]


def upsert_mistake(
    connection: sqlite3.Connection, db_path: Path, payload: Dict[str, Any]
) -> Dict[str, Any]:
    data = normalize_upsert_payload(payload)
    aliases = build_aliases(data)
    existing: Optional[sqlite3.Row] = None
    if data["record_id"]:
        existing = get_record_row(connection, data["record_id"])
        if existing["subject"] != data["subject"]:
            raise ValidationError("record_id 的科目与载荷 subject 不一致")
    elif data["force_create"]:
        strong_aliases = [item for item in aliases if item[0] in {"dedupe", "source_number"}]
        strong_match = exact_alias_match(connection, strong_aliases, data)
        if strong_match is not None:
            raise ValidationError(
                f"force_create 与 {public_id(strong_match['id'])} 的强去重键冲突；请更正来源/题号或使用该 record_id"
            )
    else:
        existing = exact_alias_match(connection, aliases, data)
    if existing is None and not data["force_create"]:
        candidates = find_candidates(
            connection,
            data["subject"],
            data["problem_text"] if meaningful(data["problem_text"]) else data["recognizable_description"],
            data["source"],
            data["problem_number"],
        )
        if candidates and candidates[0]["score"] >= POSSIBLE_DUPLICATE_THRESHOLD:
            raise PossibleDuplicateError(candidates)

    possible_duplicate_id: Optional[int] = None
    if data["possible_duplicate_of"]:
        possible_duplicate_id = get_record_row(
            connection, data["possible_duplicate_of"]
        )["id"]
    if existing is not None and possible_duplicate_id == existing["id"]:
        raise ValidationError("possible_duplicate_of 不能指向自身")
    occurred = parse_datetime(data["occurred_at"], "occurred_at")
    next_due = iso_time(occurred + timedelta(days=1))
    now = iso_time()
    warnings: List[str] = []

    with connection:
        if existing is None:
            priority = calculate_priority(1, "未掌握")
            last_review_at = data["occurred_at"] if data["context"] == "复习" else None
            last_review_result = "错误" if data["context"] == "复习" else "尚未复习"
            review_status = "待复习" if data["context"] == "复习" else "待首次复习"
            cursor = connection.execute(
                """
                INSERT INTO mistakes(
                    subject, recognizable_description, source, problem_number, problem_text,
                    dedupe_key, knowledge_points_json,
                    first_user_thought, first_user_answer, latest_user_thought, latest_user_answer,
                    error_types_json, error_analysis, correct_approach,
                    key_formulas_methods, pitfall_reminder,
                    mastery_status, review_status, last_review_at, last_review_result,
                    next_review_at, exposure_count, error_count, correct_streak, review_stage,
                    repeat_label, priority, possible_duplicate_of, archived,
                    created_at, last_exposed_at, updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    data["subject"],
                    data["recognizable_description"],
                    data["source"],
                    data["problem_number"],
                    data["problem_text"],
                    data["dedupe_key"],
                    json.dumps(data["knowledge_points"], ensure_ascii=False),
                    data["user_original_thought"],
                    data["user_original_answer"],
                    data["user_original_thought"],
                    data["user_original_answer"],
                    json.dumps(data["error_types"], ensure_ascii=False),
                    data["error_analysis"],
                    data["correct_approach"],
                    data["key_formulas_methods"],
                    data["pitfall_reminder"],
                    "未掌握",
                    review_status,
                    last_review_at,
                    last_review_result,
                    next_due,
                    1,
                    1,
                    0,
                    0,
                    "",
                    priority,
                    possible_duplicate_id,
                    0,
                    now,
                    data["occurred_at"],
                    now,
                ),
            )
            internal_id = int(cursor.lastrowid)
            attempt_id = create_attempt(
                connection,
                internal_id,
                data["attempt_key"],
                data["occurred_at"],
                data["context"],
                "mistake",
                "错误",
                data["user_original_thought"],
                data["user_original_answer"],
                data["knowledge_points"],
                data["error_types"],
                data["error_analysis"],
            )
            warnings.extend(insert_aliases(connection, internal_id, aliases, now))
            save_attempt_snapshot(connection, attempt_id, internal_id)
            replay_record(connection, internal_id)
            action = "created"
        else:
            internal_id = existing["id"]
            same_attempt = connection.execute(
                "SELECT * FROM attempts WHERE mistake_id = ? AND attempt_key = ?",
                (internal_id, data["attempt_key"]),
            ).fetchone()
            if same_attempt is not None and same_attempt["voided_at"] is not None:
                raise ValidationError("该 attempt_key 已被撤销；如属新尝试，请使用新的 attempt_key")
            if same_attempt is not None and same_attempt["event_kind"] != "mistake":
                raise ValidationError("该 attempt_key 已用于复习；新错题尝试请使用新的 attempt_key")
            old_knowledge = json.loads(existing["knowledge_points_json"])
            old_error_types = json.loads(existing["error_types_json"])
            knowledge = merge_unique(old_knowledge, data["knowledge_points"])
            error_types = merge_unique(old_error_types, data["error_types"])
            source = data["source"] if meaningful(data["source"]) else existing["source"]
            number = (
                data["problem_number"]
                if meaningful(data["problem_number"])
                else existing["problem_number"]
            )
            problem_text = (
                data["problem_text"]
                if meaningful(data["problem_text"])
                else existing["problem_text"]
            )
            dedupe_key = data["dedupe_key"] or existing["dedupe_key"]
            duplicate_ref = (
                possible_duplicate_id
                if possible_duplicate_id is not None
                else existing["possible_duplicate_of"]
            )
            if same_attempt is not None:
                provided = data["_provided_fields"]
                attempt_occurred_at = (
                    data["occurred_at"] if "occurred_at" in provided else same_attempt["occurred_at"]
                )
                attempt_context = (
                    data["context"] if "context" in provided else same_attempt["context"]
                )
                attempt_thought = (
                    data["user_original_thought"]
                    if "user_original_thought" in provided
                    else same_attempt["user_thought"]
                )
                attempt_answer = (
                    data["user_original_answer"]
                    if "user_original_answer" in provided
                    else same_attempt["user_answer"]
                )
                attempt_knowledge = merge_unique(
                    json.loads(same_attempt["knowledge_points_json"]), data["knowledge_points"]
                )
                attempt_error_types = merge_unique(
                    json.loads(same_attempt["error_types_json"]), data["error_types"]
                )
                connection.execute(
                    """
                    UPDATE attempts SET occurred_at=?, context=?, user_thought=?, user_answer=?,
                        knowledge_points_json=?, error_types_json=?, notes=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        attempt_occurred_at,
                        attempt_context,
                        attempt_thought,
                        attempt_answer,
                        json.dumps(attempt_knowledge, ensure_ascii=False),
                        json.dumps(attempt_error_types, ensure_ascii=False),
                        data["error_analysis"],
                        now,
                        same_attempt["id"],
                    ),
                )
                connection.execute(
                    """
                    UPDATE mistakes SET recognizable_description=?, source=?, problem_number=?,
                        problem_text=?, dedupe_key=?, knowledge_points_json=?,
                        latest_user_thought=?, latest_user_answer=?, error_types_json=?,
                        error_analysis=?, correct_approach=?, key_formulas_methods=?,
                        pitfall_reminder=?, possible_duplicate_of=?, archived=0, updated_at=?
                    WHERE id=?
                    """,
                    (
                        data["recognizable_description"],
                        source,
                        number,
                        problem_text,
                        dedupe_key,
                        json.dumps(knowledge, ensure_ascii=False),
                        attempt_thought,
                        attempt_answer,
                        json.dumps(error_types, ensure_ascii=False),
                        data["error_analysis"],
                        data["correct_approach"],
                        data["key_formulas_methods"],
                        data["pitfall_reminder"],
                        duplicate_ref,
                        now,
                        internal_id,
                    ),
                )
                save_attempt_snapshot(connection, same_attempt["id"], internal_id)
                replay_record(connection, internal_id)
                action = "same_attempt_updated"
            else:
                error_count = existing["error_count"] + 1
                exposure_count = existing["exposure_count"] + 1
                label = repeat_label(error_count)
                priority = calculate_priority(error_count, "未掌握")
                last_review_at = existing["last_review_at"]
                last_review_result = existing["last_review_result"]
                if data["context"] == "复习":
                    last_review_at = data["occurred_at"]
                    last_review_result = "错误"
                connection.execute(
                    """
                    UPDATE mistakes SET recognizable_description=?, source=?, problem_number=?,
                        problem_text=?, dedupe_key=?, knowledge_points_json=?,
                        latest_user_thought=?, latest_user_answer=?, error_types_json=?,
                        error_analysis=?, correct_approach=?, key_formulas_methods=?,
                        pitfall_reminder=?, mastery_status='未掌握', review_status='待复习',
                        last_review_at=?, last_review_result=?, next_review_at=?,
                        exposure_count=?, error_count=?, correct_streak=0, review_stage=0,
                        repeat_label=?, priority=?, possible_duplicate_of=?, archived=0,
                        last_exposed_at=?, updated_at=?
                    WHERE id=?
                    """,
                    (
                        data["recognizable_description"],
                        source,
                        number,
                        problem_text,
                        dedupe_key,
                        json.dumps(knowledge, ensure_ascii=False),
                        data["user_original_thought"],
                        data["user_original_answer"],
                        json.dumps(error_types, ensure_ascii=False),
                        data["error_analysis"],
                        data["correct_approach"],
                        data["key_formulas_methods"],
                        data["pitfall_reminder"],
                        last_review_at,
                        last_review_result,
                        next_due,
                        exposure_count,
                        error_count,
                        label,
                        priority,
                        duplicate_ref,
                        data["occurred_at"],
                        now,
                        internal_id,
                    ),
                )
                attempt_id = create_attempt(
                    connection,
                    internal_id,
                    data["attempt_key"],
                    data["occurred_at"],
                    data["context"],
                    "mistake",
                    "错误",
                    data["user_original_thought"],
                    data["user_original_answer"],
                    data["knowledge_points"],
                    data["error_types"],
                    data["error_analysis"],
                )
                save_attempt_snapshot(connection, attempt_id, internal_id)
                replay_record(connection, internal_id)
                action = "updated"
            alias_data = {
                **data,
                "source": source,
                "problem_number": number,
                "problem_text": problem_text,
                "dedupe_key": dedupe_key,
            }
            warnings.extend(insert_aliases(connection, internal_id, build_aliases(alias_data), now))

    row = get_record_row(connection, internal_id)
    export_path, export_warnings = export_warning(connection, db_path)
    warnings.extend(export_warnings)
    return {
        "status": "ok",
        "action": action,
        "attempt_key": data["attempt_key"],
        "record": record_to_dict(connection, row, include_attempts=False),
        "markdown_export": export_path,
        "warnings": warnings,
    }


REVIEW_KEYS = {
    "record_id",
    "result",
    "user_thought",
    "user_answer",
    "notes",
    "attempt_key",
    "reviewed_at",
}


def normalize_review_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    unknown = sorted(set(payload) - REVIEW_KEYS)
    if unknown:
        raise ValidationError("未知字段：" + ", ".join(unknown))
    record = public_id(parse_record_id(required_text(payload, "record_id")))
    raw_result = required_text(payload, "result")
    result = RESULT_ALIASES.get(raw_result)
    if result is None:
        raise ValidationError("result 必须是：" + "、".join(REVIEW_RESULTS))
    normalized = {
        "record_id": record,
        "result": result,
        "user_thought": optional_text(payload, "user_thought"),
        "user_answer": optional_text(payload, "user_answer"),
        "notes": optional_text(payload, "notes", ""),
        "attempt_key": optional_text(payload, "attempt_key", f"review-{uuid.uuid4().hex}"),
        "reviewed_at": iso_time(parse_datetime(payload.get("reviewed_at"), "reviewed_at")),
        "_provided_fields": set(payload.keys()),
    }
    validate_latex(normalized)
    return normalized


def record_review(
    connection: sqlite3.Connection, db_path: Path, payload: Dict[str, Any]
) -> Dict[str, Any]:
    data = normalize_review_payload(payload)
    row = get_record_row(connection, data["record_id"])
    existing_attempt = connection.execute(
        "SELECT * FROM attempts WHERE mistake_id=? AND attempt_key=?",
        (row["id"], data["attempt_key"]),
    ).fetchone()
    if existing_attempt is not None and existing_attempt["voided_at"] is not None:
        raise ValidationError("该 attempt_key 已被撤销；如属新复习，请使用新的 attempt_key")
    now = iso_time()
    warnings: List[str] = []
    with connection:
        if existing_attempt is not None:
            if existing_attempt["event_kind"] != "review":
                raise ValidationError("该 attempt_key 已用于错题尝试；复习请使用新的 attempt_key")
            if existing_attempt["result"] != data["result"]:
                raise ValidationError(
                    "同一 attempt_key 已有不同复习结果；请先 undo 该尝试，再按更正后的结果提交"
                )
            provided = data["_provided_fields"]
            reviewed_at = (
                data["reviewed_at"]
                if "reviewed_at" in provided
                else existing_attempt["occurred_at"]
            )
            user_thought = (
                data["user_thought"]
                if "user_thought" in provided
                else existing_attempt["user_thought"]
            )
            user_answer = (
                data["user_answer"]
                if "user_answer" in provided
                else existing_attempt["user_answer"]
            )
            notes = data["notes"] if "notes" in provided else existing_attempt["notes"]
            connection.execute(
                """
                UPDATE attempts SET occurred_at=?, user_thought=?, user_answer=?, notes=?, updated_at=?
                WHERE id=?
                """,
                (
                    reviewed_at,
                    user_thought,
                    user_answer,
                    notes,
                    now,
                    existing_attempt["id"],
                ),
            )
            replay_record(connection, row["id"])
            action = "same_attempt_updated"
        else:
            result = data["result"]
            error_count = row["error_count"]
            exposure_count = row["exposure_count"] + 1
            streak = row["correct_streak"]
            stage = row["review_stage"]
            reviewed = parse_datetime(data["reviewed_at"], "reviewed_at")
            mastery = row["mastery_status"]
            review_status = "待复习"

            if result == "正确且能解释":
                streak += 1
                stage += 1
                mastery = "已掌握但需间隔复习"
                review_status = "间隔复习中"
                next_due = next_review_time(reviewed, stage)
            elif result == "正确":
                streak += 1
                stage += 1
                mastery = "已掌握但需间隔复习" if streak >= 2 else "掌握中"
                review_status = "间隔复习中"
                next_due = next_review_time(reviewed, stage)
            elif result == "正确但猜测":
                streak = 0
                stage = 0
                mastery = "掌握中"
                next_due = iso_time(reviewed + timedelta(days=1))
            elif result in {"部分正确", "错误"}:
                error_count += 1
                streak = 0
                stage = 0
                mastery = "未掌握"
                next_due = iso_time(reviewed + timedelta(days=1))
            else:  # 跳过
                next_due = iso_time(reviewed + timedelta(days=1))

            label = repeat_label(error_count)
            priority = calculate_priority(error_count, mastery)
            connection.execute(
                """
                UPDATE mistakes SET latest_user_thought=?, latest_user_answer=?,
                    mastery_status=?, review_status=?, last_review_at=?, last_review_result=?,
                    next_review_at=?, exposure_count=?, error_count=?, correct_streak=?,
                    review_stage=?, repeat_label=?, priority=?, archived=0,
                    last_exposed_at=?, updated_at=?
                WHERE id=?
                """,
                (
                    data["user_thought"],
                    data["user_answer"],
                    mastery,
                    review_status,
                    data["reviewed_at"],
                    result,
                    next_due,
                    exposure_count,
                    error_count,
                    streak,
                    stage,
                    label,
                    priority,
                    data["reviewed_at"],
                    now,
                    row["id"],
                ),
            )
            create_attempt(
                connection,
                row["id"],
                data["attempt_key"],
                data["reviewed_at"],
                "复习",
                "review",
                result,
                data["user_thought"],
                data["user_answer"],
                [],
                [],
                data["notes"],
            )
            replay_record(connection, row["id"])
            action = "review_recorded"

    updated = get_record_row(connection, row["id"])
    export_path, export_warnings = export_warning(connection, db_path)
    warnings.extend(export_warnings)
    return {
        "status": "ok",
        "action": action,
        "attempt_key": data["attempt_key"],
        "record": record_to_dict(connection, updated),
        "markdown_export": export_path,
        "warnings": warnings,
    }


def review_score(row: sqlite3.Row, as_of: datetime) -> Tuple[float, bool, float]:
    due_at = parse_stored_datetime(row["next_review_at"])
    is_due = due_at is None or due_at <= as_of
    overdue_days = 0.0
    if due_at is not None and is_due:
        overdue_days = max(0.0, (as_of - due_at).total_seconds() / 86400)
    exposed = parse_stored_datetime(row["last_exposed_at"])
    recent_bonus = 0
    if exposed is not None:
        age = max(0.0, (as_of - exposed).total_seconds() / 86400)
        if age <= 7:
            recent_bonus = 15
        elif age <= 30:
            recent_bonus = 8
    score = float(row["priority"] + recent_bonus + (30 if is_due else 0))
    score += min(30.0, overdue_days)
    return score, is_due, overdue_days


def review_item(row: sqlite3.Row, score: float, is_due: bool, early: bool) -> Dict[str, Any]:
    return {
        "record_id": public_id(row["id"]),
        "subject": row["subject"],
        "recognizable_description": row["recognizable_description"],
        "source": row["source"],
        "problem_number": row["problem_number"],
        "problem_text": row["problem_text"],
        "knowledge_points": json.loads(row["knowledge_points_json"]),
        "mastery_status": row["mastery_status"],
        "repeat_label": row["repeat_label"],
        "priority": row["priority"],
        "next_review_at": row["next_review_at"],
        "review_score": round(score, 3),
        "due": is_due,
        "early_review": early,
    }


def build_review_queue(
    connection: sqlite3.Connection,
    subject: Optional[str],
    limit: int,
    allow_early: bool,
    as_of_value: Optional[str],
) -> Dict[str, Any]:
    if subject and subject not in SUBJECTS:
        raise ValidationError("subject 必须是：" + "、".join(SUBJECTS))
    if limit < 1 or limit > 100:
        raise ValidationError("limit 必须在 1 到 100 之间")
    as_of = parse_datetime(as_of_value, "as_of")
    sql = "SELECT * FROM mistakes WHERE archived=0"
    params: List[Any] = []
    if subject:
        sql += " AND subject=?"
        params.append(subject)
    rows = connection.execute(sql, params).fetchall()
    scored = []
    for row in rows:
        score, is_due, overdue = review_score(row, as_of)
        scored.append((row, score, is_due, overdue))
    due = [item for item in scored if item[2]]
    due.sort(key=lambda item: (-item[1], -item[3], item[0]["next_review_at"] or "", item[0]["id"]))
    selected = due[:limit]
    early = False
    if not selected and allow_early:
        upcoming = [item for item in scored if not item[2]]
        upcoming.sort(
            key=lambda item: (-item[1], item[0]["next_review_at"] or "9999", item[0]["id"])
        )
        selected = upcoming[:limit]
        early = bool(selected)
    return {
        "status": "ok",
        "as_of": iso_time(as_of),
        "subject": subject,
        "due_count": len(due),
        "early_review": early,
        "items": [review_item(row, score, is_due, early) for row, score, is_due, _ in selected],
    }


EDIT_KEYS = {
    "record_id",
    "subject",
    "recognizable_description",
    "source",
    "problem_number",
    "problem_text",
    "dedupe_key",
    "knowledge_points",
    "latest_user_thought",
    "latest_user_answer",
    "error_types",
    "error_analysis",
    "correct_approach",
    "key_formulas_methods",
    "pitfall_reminder",
    "possible_duplicate_of",
}


def edit_record(
    connection: sqlite3.Connection, db_path: Path, payload: Dict[str, Any]
) -> Dict[str, Any]:
    unknown = sorted(set(payload) - EDIT_KEYS)
    if unknown:
        raise ValidationError("未知字段：" + ", ".join(unknown))
    row = get_record_row(connection, required_text(payload, "record_id"))
    values = dict(row)
    if "subject" in payload:
        subject = required_text(payload, "subject")
        if subject not in SUBJECTS:
            raise ValidationError("subject 必须是：" + "、".join(SUBJECTS))
        values["subject"] = subject
    text_map = {
        "recognizable_description": "recognizable_description",
        "source": "source",
        "problem_number": "problem_number",
        "problem_text": "problem_text",
        "dedupe_key": "dedupe_key",
        "latest_user_thought": "latest_user_thought",
        "latest_user_answer": "latest_user_answer",
        "error_analysis": "error_analysis",
        "correct_approach": "correct_approach",
        "key_formulas_methods": "key_formulas_methods",
        "pitfall_reminder": "pitfall_reminder",
    }
    required_edit_fields = {
        "recognizable_description",
        "error_analysis",
        "correct_approach",
        "key_formulas_methods",
        "pitfall_reminder",
    }
    for source_key, column in text_map.items():
        if source_key in payload:
            if source_key in required_edit_fields:
                values[column] = required_text(payload, source_key)
            else:
                values[column] = optional_text(payload, source_key, "")
    if "knowledge_points" in payload:
        values["knowledge_points_json"] = json.dumps(
            json_list(payload["knowledge_points"], "knowledge_points"), ensure_ascii=False
        )
    if "error_types" in payload:
        values["error_types_json"] = json.dumps(
            json_list(payload["error_types"], "error_types"), ensure_ascii=False
        )
    if "possible_duplicate_of" in payload:
        duplicate = payload.get("possible_duplicate_of")
        values["possible_duplicate_of"] = (
            get_record_row(connection, duplicate)["id"] if duplicate else None
        )
        if values["possible_duplicate_of"] == row["id"]:
            raise ValidationError("possible_duplicate_of 不能指向自身")

    lint_view = {key: values.get(key) for key in CONTENT_FIELDS}
    lint_view["knowledge_points"] = json.loads(values["knowledge_points_json"])
    lint_view["error_types"] = json.loads(values["error_types_json"])
    validate_latex(lint_view)
    now = iso_time()
    with connection:
        connection.execute(
            """
            UPDATE mistakes SET subject=?, recognizable_description=?, source=?, problem_number=?,
                problem_text=?, dedupe_key=?, knowledge_points_json=?, latest_user_thought=?,
                latest_user_answer=?, error_types_json=?, error_analysis=?, correct_approach=?,
                key_formulas_methods=?, pitfall_reminder=?, possible_duplicate_of=?, updated_at=?
            WHERE id=?
            """,
            (
                values["subject"],
                values["recognizable_description"],
                values["source"] or MISSING,
                values["problem_number"] or MISSING,
                values["problem_text"] or MISSING,
                values["dedupe_key"],
                values["knowledge_points_json"],
                values["latest_user_thought"] or MISSING,
                values["latest_user_answer"] or MISSING,
                values["error_types_json"],
                values["error_analysis"],
                values["correct_approach"],
                values["key_formulas_methods"],
                values["pitfall_reminder"],
                values["possible_duplicate_of"],
                now,
                row["id"],
            ),
        )
        latest_mistake = connection.execute(
            """
            SELECT * FROM attempts
            WHERE mistake_id=? AND event_kind='mistake' AND voided_at IS NULL
            ORDER BY occurred_at DESC, id DESC LIMIT 1
            """,
            (row["id"],),
        ).fetchone()
        if latest_mistake is not None:
            if "latest_user_thought" in payload:
                connection.execute(
                    "UPDATE attempts SET user_thought=? WHERE id=?",
                    (values["latest_user_thought"] or MISSING, latest_mistake["id"]),
                )
            if "latest_user_answer" in payload:
                connection.execute(
                    "UPDATE attempts SET user_answer=? WHERE id=?",
                    (values["latest_user_answer"] or MISSING, latest_mistake["id"]),
                )
            if "knowledge_points" in payload:
                connection.execute(
                    "UPDATE attempts SET knowledge_points_json=? WHERE id=?",
                    (values["knowledge_points_json"], latest_mistake["id"]),
                )
            if "error_types" in payload:
                connection.execute(
                    "UPDATE attempts SET error_types_json=? WHERE id=?",
                    (values["error_types_json"], latest_mistake["id"]),
                )
            save_attempt_snapshot(connection, latest_mistake["id"], row["id"])
        connection.execute("DELETE FROM aliases WHERE mistake_id=?", (row["id"],))
        alias_data = {
            "subject": values["subject"],
            "recognizable_description": values["recognizable_description"],
            "source": values["source"],
            "problem_number": values["problem_number"],
            "problem_text": values["problem_text"],
            "dedupe_key": values["dedupe_key"],
        }
        warnings = insert_aliases(connection, row["id"], build_aliases(alias_data), now)
    updated = get_record_row(connection, row["id"])
    export_path, export_warnings = export_warning(connection, db_path)
    warnings.extend(export_warnings)
    return {
        "status": "ok",
        "action": "edited",
        "record": record_to_dict(connection, updated),
        "markdown_export": export_path,
        "warnings": warnings,
    }


def apply_replay_event(state: Dict[str, Any], attempt: sqlite3.Row) -> None:
    moment = parse_datetime(attempt["occurred_at"], "occurred_at")
    result = attempt["result"]
    state["exposure_count"] += 1
    state["last_exposed_at"] = attempt["occurred_at"]
    state["latest_user_thought"] = attempt["user_thought"]
    state["latest_user_answer"] = attempt["user_answer"]
    if state["exposure_count"] == 1:
        state["first_user_thought"] = attempt["user_thought"]
        state["first_user_answer"] = attempt["user_answer"]

    is_review = attempt["context"] == "复习"
    if result in {"错误", "部分正确"}:
        state["error_count"] += 1
        state["correct_streak"] = 0
        state["review_stage"] = 0
        state["mastery_status"] = "未掌握"
        state["review_status"] = (
            "待首次复习" if state["exposure_count"] == 1 and not is_review else "待复习"
        )
        state["next_review_at"] = iso_time(moment + timedelta(days=1))
    elif result == "正确且能解释":
        state["correct_streak"] += 1
        state["review_stage"] += 1
        state["mastery_status"] = "已掌握但需间隔复习"
        state["review_status"] = "间隔复习中"
        state["next_review_at"] = next_review_time(moment, state["review_stage"])
    elif result == "正确":
        state["correct_streak"] += 1
        state["review_stage"] += 1
        state["mastery_status"] = (
            "已掌握但需间隔复习" if state["correct_streak"] >= 2 else "掌握中"
        )
        state["review_status"] = "间隔复习中"
        state["next_review_at"] = next_review_time(moment, state["review_stage"])
    elif result == "正确但猜测":
        state["correct_streak"] = 0
        state["review_stage"] = 0
        state["mastery_status"] = "掌握中"
        state["review_status"] = "待复习"
        state["next_review_at"] = iso_time(moment + timedelta(days=1))
    elif result == "跳过":
        state["review_status"] = "待复习"
        state["next_review_at"] = iso_time(moment + timedelta(days=1))

    if is_review:
        state["last_review_at"] = attempt["occurred_at"]
        state["last_review_result"] = result


def replay_record(connection: sqlite3.Connection, record_id: int) -> None:
    row = get_record_row(connection, record_id)
    attempts = connection.execute(
        """
        SELECT * FROM attempts
        WHERE mistake_id=? AND voided_at IS NULL
        ORDER BY occurred_at, id
        """,
        (record_id,),
    ).fetchall()
    mistake_attempts = [attempt for attempt in attempts if attempt["event_kind"] == "mistake"]
    if not mistake_attempts:
        connection.execute(
            """
            UPDATE mistakes SET exposure_count=0, error_count=0, correct_streak=0,
                review_stage=0, repeat_label='', priority=0, archived=1,
                mastery_status='未掌握', review_status='待首次复习',
                last_review_at=NULL, last_review_result='尚未复习', next_review_at=NULL,
                first_user_thought='未提供', first_user_answer='未提供',
                latest_user_thought='未提供', latest_user_answer='未提供',
                last_exposed_at=NULL, updated_at=? WHERE id=?
            """,
            (iso_time(), record_id),
        )
        return
    latest_mistake = mistake_attempts[-1]
    try:
        metadata = json.loads(latest_mistake["record_snapshot_json"] or "{}")
    except json.JSONDecodeError as exc:
        raise ValidationError("尝试记录中的元数据快照损坏") from exc
    required_snapshot_fields = {
        "subject",
        "recognizable_description",
        "source",
        "problem_number",
        "problem_text",
        "dedupe_key",
        "error_analysis",
        "correct_approach",
        "key_formulas_methods",
        "pitfall_reminder",
        "possible_duplicate_of",
    }
    if not required_snapshot_fields.issubset(metadata):
        raise ValidationError("尝试记录缺少可重放的元数据快照")
    knowledge_points: List[str] = []
    error_types: List[str] = []
    for attempt in mistake_attempts:
        knowledge_points = merge_unique(
            knowledge_points, json.loads(attempt["knowledge_points_json"])
        )
        error_types = merge_unique(error_types, json.loads(attempt["error_types_json"]))
    state: Dict[str, Any] = {
        "exposure_count": 0,
        "error_count": 0,
        "correct_streak": 0,
        "review_stage": 0,
        "mastery_status": "未掌握",
        "review_status": "待首次复习",
        "last_review_at": None,
        "last_review_result": "尚未复习",
        "next_review_at": None,
        "first_user_thought": MISSING,
        "first_user_answer": MISSING,
        "latest_user_thought": MISSING,
        "latest_user_answer": MISSING,
        "last_exposed_at": None,
    }
    for attempt in attempts:
        apply_replay_event(state, attempt)
    label = repeat_label(state["error_count"])
    priority = calculate_priority(state["error_count"], state["mastery_status"])
    connection.execute(
        """
        UPDATE mistakes SET subject=?, recognizable_description=?, source=?, problem_number=?,
            problem_text=?, dedupe_key=?, knowledge_points_json=?, error_types_json=?,
            error_analysis=?, correct_approach=?, key_formulas_methods=?, pitfall_reminder=?,
            possible_duplicate_of=?, first_user_thought=?, first_user_answer=?,
            latest_user_thought=?, latest_user_answer=?, mastery_status=?, review_status=?,
            last_review_at=?, last_review_result=?, next_review_at=?, exposure_count=?,
            error_count=?, correct_streak=?, review_stage=?, repeat_label=?, priority=?,
            archived=?, last_exposed_at=?, updated_at=? WHERE id=?
        """,
        (
            metadata["subject"],
            metadata["recognizable_description"],
            metadata["source"],
            metadata["problem_number"],
            metadata["problem_text"],
            metadata["dedupe_key"],
            json.dumps(knowledge_points, ensure_ascii=False),
            json.dumps(error_types, ensure_ascii=False),
            metadata["error_analysis"],
            metadata["correct_approach"],
            metadata["key_formulas_methods"],
            metadata["pitfall_reminder"],
            metadata["possible_duplicate_of"],
            state["first_user_thought"],
            state["first_user_answer"],
            state["latest_user_thought"],
            state["latest_user_answer"],
            state["mastery_status"],
            state["review_status"],
            state["last_review_at"],
            state["last_review_result"],
            state["next_review_at"],
            state["exposure_count"],
            state["error_count"],
            state["correct_streak"],
            state["review_stage"],
            label,
            priority,
            row["archived"],
            state["last_exposed_at"],
            iso_time(),
            record_id,
        ),
    )


def undo_attempt(
    connection: sqlite3.Connection,
    db_path: Path,
    record_id_value: str,
    attempt_key: Optional[str],
    reason: str,
) -> Dict[str, Any]:
    row = get_record_row(connection, record_id_value)
    if attempt_key:
        attempt = connection.execute(
            """
            SELECT * FROM attempts
            WHERE mistake_id=? AND attempt_key=? AND voided_at IS NULL
            """,
            (row["id"], attempt_key),
        ).fetchone()
    else:
        attempt = connection.execute(
            """
            SELECT * FROM attempts
            WHERE mistake_id=? AND voided_at IS NULL
            ORDER BY occurred_at DESC, id DESC LIMIT 1
            """,
            (row["id"],),
        ).fetchone()
    if attempt is None:
        raise ValidationError("没有可撤销的有效尝试")
    alias_warnings: List[str] = []
    with connection:
        connection.execute(
            "UPDATE attempts SET voided_at=?, void_reason=?, updated_at=? WHERE id=?",
            (iso_time(), reason or "用户要求撤销", iso_time(), attempt["id"]),
        )
        replay_record(connection, row["id"])
        updated_for_alias = get_record_row(connection, row["id"])
        if not updated_for_alias["archived"]:
            alias_warnings.extend(rebuild_aliases(connection, row["id"]))
    updated = get_record_row(connection, row["id"])
    export_path, warnings = export_warning(connection, db_path)
    warnings = alias_warnings + warnings
    return {
        "status": "ok",
        "action": "attempt_voided",
        "voided_attempt_key": attempt["attempt_key"],
        "record": record_to_dict(connection, updated, include_attempts=True),
        "markdown_export": export_path,
        "warnings": warnings,
    }


def set_archived(
    connection: sqlite3.Connection, db_path: Path, record_id_value: str, archived: bool
) -> Dict[str, Any]:
    row = get_record_row(connection, record_id_value)
    if not archived:
        active_mistakes = connection.execute(
            """
            SELECT COUNT(*) AS n FROM attempts
            WHERE mistake_id=? AND event_kind='mistake' AND voided_at IS NULL
            """,
            (row["id"],),
        ).fetchone()["n"]
        if active_mistakes == 0:
            raise ValidationError("没有有效错题尝试，不能恢复该空记录")
    with connection:
        connection.execute(
            "UPDATE mistakes SET archived=?, updated_at=? WHERE id=?",
            (1 if archived else 0, iso_time(), row["id"]),
        )
    updated = get_record_row(connection, row["id"])
    export_path, warnings = export_warning(connection, db_path)
    return {
        "status": "ok",
        "action": "archived" if archived else "restored",
        "record": record_to_dict(connection, updated),
        "markdown_export": export_path,
        "warnings": warnings,
    }


def render_markdown(connection: sqlite3.Connection, include_archived: bool = False) -> str:
    where = "" if include_archived else "WHERE archived=0"
    rows = connection.execute(
        f"SELECT * FROM mistakes {where} ORDER BY subject, priority DESC, updated_at DESC, id"
    ).fetchall()
    generated = iso_time()
    active_count = sum(1 for row in rows if not row["archived"])
    lines = [
        "# 考研错题集",
        "",
        f"更新时间：{generated}",
        "",
        f"当前记录数：{active_count}",
        "",
        "此文件由考研错题自动归档 Skill 生成。结构化历史以 SQLite 数据库为准。",
        "",
    ]
    if not rows:
        lines.extend(["目前没有错题记录。", ""])
        return "\n".join(lines)

    for subject in SUBJECTS:
        subject_rows = [row for row in rows if row["subject"] == subject]
        if not subject_rows:
            continue
        lines.extend([f"## {subject}", ""])
        for row in subject_rows:
            label = f"，{row['repeat_label']}" if row["repeat_label"] else ""
            duplicate = (
                public_id(row["possible_duplicate_of"])
                if row["possible_duplicate_of"]
                else "无"
            )
            lines.extend(
                [
                    "---",
                    "",
                    f"### {public_id(row['id'])}",
                    "",
                    "#### 题目摘要",
                    "",
                    row["recognizable_description"],
                    "",
                    f"- 来源：{row['source']}",
                    f"- 题号或小问：{row['problem_number']}",
                    f"- 知识点：{'、'.join(json.loads(row['knowledge_points_json']))}",
                    f"- 错误类型：{'、'.join(json.loads(row['error_types_json']))}",
                    f"- 出错次数：{row['error_count']}{label}",
                    f"- 掌握状态：{row['mastery_status']}",
                    f"- 复习状态：{effective_review_status(row)}",
                    f"- 复习优先级：{row['priority']}",
                    f"- 最近一次复习结果：{row['last_review_result']}",
                    f"- 最近一次复习时间：{row['last_review_at'] or '尚未复习'}",
                    f"- 下次复习时间：{row['next_review_at'] or '未安排'}",
                    f"- 可能重复于：{duplicate}",
                    "",
                    "#### 题目或可识别内容",
                    "",
                    row["problem_text"],
                    "",
                    "#### 用户首次原思路",
                    "",
                    row["first_user_thought"],
                    "",
                    "#### 用户首次原答案",
                    "",
                    row["first_user_answer"],
                    "",
                    "#### 用户最近一次思路或答案",
                    "",
                    row["latest_user_thought"],
                    "",
                    row["latest_user_answer"],
                    "",
                    "#### 具体错因",
                    "",
                    row["error_analysis"],
                    "",
                    "#### 正确思路",
                    "",
                    row["correct_approach"],
                    "",
                    "#### 关键公式或方法",
                    "",
                    row["key_formulas_methods"],
                    "",
                    "#### 易错提醒",
                    "",
                    row["pitfall_reminder"],
                    "",
                ]
            )
    return "\n".join(lines)


def export_markdown(
    connection: sqlite3.Connection, output: Path, include_archived: bool = False
) -> None:
    output = output.expanduser().resolve()
    temporary = output.with_name(output.name + ".tmp")
    database_file = None
    for database_row in connection.execute("PRAGMA database_list").fetchall():
        if database_row[1] == "main" and database_row[2]:
            database_file = Path(database_row[2]).expanduser().resolve()
            break
    if database_file is not None:
        protected = {
            database_file,
            Path(str(database_file) + "-wal"),
            Path(str(database_file) + "-shm"),
            Path(str(database_file) + "-journal"),
        }
        if output in protected or temporary in protected:
            raise ValidationError("Markdown 输出路径不能覆盖 SQLite 数据库或其事务文件")
    content = render_markdown(connection, include_archived=include_archived)
    issues = lint_markdown(content, "错题集.md")
    if issues:
        raise ValidationError("导出内容排版校验失败：" + "；".join(issues))
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(output)
    with connection:
        connection.execute(
            "INSERT OR REPLACE INTO metadata(key, value) VALUES('last_export_at', ?)",
            (iso_time(),),
        )


def list_records(
    connection: sqlite3.Connection,
    subject: Optional[str],
    limit: int,
    include_archived: bool,
) -> Dict[str, Any]:
    if subject and subject not in SUBJECTS:
        raise ValidationError("subject 必须是：" + "、".join(SUBJECTS))
    if limit < 1 or limit > 500:
        raise ValidationError("limit 必须在 1 到 500 之间")
    clauses = [] if include_archived else ["archived=0"]
    params: List[Any] = []
    if subject:
        clauses.append("subject=?")
        params.append(subject)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(limit)
    rows = connection.execute(
        f"SELECT * FROM mistakes{where} ORDER BY priority DESC, updated_at DESC LIMIT ?",
        params,
    ).fetchall()
    items = []
    for row in rows:
        items.append(
            {
                "record_id": public_id(row["id"]),
                "subject": row["subject"],
                "recognizable_description": row["recognizable_description"],
                "knowledge_points": json.loads(row["knowledge_points_json"]),
                "mastery_status": row["mastery_status"],
                "review_status": effective_review_status(row),
                "repeat_label": row["repeat_label"],
                "priority": row["priority"],
                "archived": bool(row["archived"]),
                "updated_at": row["updated_at"],
            }
        )
    return {"status": "ok", "count": len(items), "items": items}


def stats(connection: sqlite3.Connection) -> Dict[str, Any]:
    total = connection.execute("SELECT COUNT(*) AS n FROM mistakes WHERE archived=0").fetchone()["n"]
    archived = connection.execute("SELECT COUNT(*) AS n FROM mistakes WHERE archived=1").fetchone()["n"]
    by_subject = {
        row["subject"]: row["n"]
        for row in connection.execute(
            "SELECT subject, COUNT(*) AS n FROM mistakes WHERE archived=0 GROUP BY subject"
        )
    }
    repeat_count = connection.execute(
        "SELECT COUNT(*) AS n FROM mistakes WHERE archived=0 AND error_count>=2"
    ).fetchone()["n"]
    unmastered = connection.execute(
        "SELECT COUNT(*) AS n FROM mistakes WHERE archived=0 AND mastery_status='未掌握'"
    ).fetchone()["n"]
    now = local_now()
    due = 0
    for due_row in connection.execute(
        "SELECT next_review_at FROM mistakes WHERE archived=0"
    ).fetchall():
        due_at = parse_stored_datetime(due_row["next_review_at"])
        if due_at is None or due_at <= now:
            due += 1
    return {
        "status": "ok",
        "total_active": total,
        "total_archived": archived,
        "by_subject": {subject: by_subject.get(subject, 0) for subject in SUBJECTS},
        "unmastered": unmastered,
        "repeat_error_records": repeat_count,
        "due_now": due,
    }


def doctor(connection: sqlite3.Connection, db_path: Path) -> Dict[str, Any]:
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    try:
        connection.execute("SAVEPOINT doctor_write_test")
        connection.execute(
            "INSERT OR REPLACE INTO metadata(key, value) VALUES('doctor_write_test', ?)",
            (iso_time(),),
        )
        connection.execute("ROLLBACK TO doctor_write_test")
        connection.execute("RELEASE doctor_write_test")
        writable = True
        write_error = None
    except sqlite3.Error as exc:
        writable = False
        write_error = str(exc)
    valid_sample = "中文说明。\n\n\\[\nx=1\n\\]\n"
    invalid_sample = "\\[\n\\text{速度}=1\n\\]\n"
    lint_self_test = not lint_markdown(valid_sample, "sample") and bool(
        lint_markdown(invalid_sample, "sample")
    )
    result = stats(connection)
    result.update(
        {
            "status": "ok" if integrity == "ok" and writable and lint_self_test else "error",
            "database": str(db_path),
            "markdown_export": str(default_export_path(db_path)),
            "schema_version": SCHEMA_VERSION,
            "integrity_check": integrity,
            "writable": writable,
            "write_error": write_error,
            "latex_lint_self_test": lint_self_test,
        }
    )
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="考研错题自动归档数据工具")
    parser.add_argument("--db", help="SQLite 数据库路径；默认使用个人 Codex 数据目录")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("paths", help="显示实际数据库和导出路径")
    sub.add_parser("doctor", help="初始化并检查数据库、写入和排版校验")
    sub.add_parser("stats", help="显示错题集统计")

    find_parser = sub.add_parser("find", help="写入前查找精确或相似记录")
    find_parser.add_argument("--subject", required=True, choices=SUBJECTS)
    find_parser.add_argument("--query", required=True)
    find_parser.add_argument("--source", default=MISSING)
    find_parser.add_argument("--problem-number", default=MISSING)
    find_parser.add_argument("--limit", type=int, default=5)

    for name, help_text in (
        ("upsert", "新建错题或记录同题再次出错"),
        ("review", "记录一次复习结果"),
        ("edit", "更正记录且不增加错误次数"),
        ("lint", "检查 JSON 载荷中的手机移动端数学排版"),
    ):
        command_parser = sub.add_parser(name, help=help_text)
        command_parser.add_argument("--input", required=True, help="UTF-8 JSON 文件；- 表示 stdin")

    queue_parser = sub.add_parser("queue", help="按到期和优先级抽取复习题")
    queue_parser.add_argument("--subject", choices=SUBJECTS)
    queue_parser.add_argument("--limit", type=int, default=5)
    queue_parser.add_argument("--allow-early", action="store_true")
    queue_parser.add_argument("--as-of", help="测试或指定抽题时间；ISO 8601")

    show_parser = sub.add_parser("show", help="显示一条完整记录")
    show_parser.add_argument("--record-id", required=True)

    list_parser = sub.add_parser("list", help="列出记录摘要")
    list_parser.add_argument("--subject", choices=SUBJECTS)
    list_parser.add_argument("--limit", type=int, default=20)
    list_parser.add_argument("--include-archived", action="store_true")

    export_parser = sub.add_parser("export", help="导出 Markdown 错题集")
    export_parser.add_argument("--output", help="输出路径；默认数据库同目录下的错题集.md")
    export_parser.add_argument("--include-archived", action="store_true")

    undo_parser = sub.add_parser("undo", help="审计式撤销一次尝试")
    undo_parser.add_argument("--record-id", required=True)
    undo_parser.add_argument("--attempt-key")
    undo_parser.add_argument("--reason", default="用户要求撤销")

    for name, help_text in (("archive", "软归档一条记录"), ("restore", "恢复归档记录")):
        command_parser = sub.add_parser(name, help=help_text)
        command_parser.add_argument("--record-id", required=True)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = resolve_db_path(args.db)
    if args.command == "paths":
        emit(
            {
                "status": "ok",
                "database": str(db_path),
                "markdown_export": str(default_export_path(db_path)),
                "database_exists": db_path.exists(),
            }
        )
        return 0

    connection: Optional[sqlite3.Connection] = None
    try:
        connection = connect_db(db_path)
        if args.command == "doctor":
            result = doctor(connection, db_path)
        elif args.command == "stats":
            result = stats(connection)
        elif args.command == "find":
            if args.limit < 1 or args.limit > 50:
                raise ValidationError("limit 必须在 1 到 50 之间")
            candidates = find_candidates(
                connection,
                args.subject,
                args.query,
                args.source,
                args.problem_number,
                args.limit,
            )
            result = {"status": "ok", "count": len(candidates), "candidates": candidates}
        elif args.command == "upsert":
            result = upsert_mistake(connection, db_path, load_payload(args.input))
        elif args.command == "review":
            result = record_review(connection, db_path, load_payload(args.input))
        elif args.command == "edit":
            result = edit_record(connection, db_path, load_payload(args.input))
        elif args.command == "lint":
            payload = load_payload(args.input)
            issues = lint_payload(payload)
            result = {"status": "ok" if not issues else "error", "issues": issues}
            if issues:
                emit(result)
                return 2
        elif args.command == "queue":
            result = build_review_queue(
                connection, args.subject, args.limit, args.allow_early, args.as_of
            )
        elif args.command == "show":
            row = get_record_row(connection, args.record_id)
            result = {"status": "ok", "record": record_to_dict(connection, row, True)}
        elif args.command == "list":
            result = list_records(
                connection, args.subject, args.limit, args.include_archived
            )
        elif args.command == "export":
            output = (
                Path(args.output).expanduser().resolve()
                if args.output
                else default_export_path(db_path)
            )
            export_markdown(connection, output, args.include_archived)
            result = {"status": "ok", "action": "exported", "output": str(output)}
        elif args.command == "undo":
            result = undo_attempt(
                connection, db_path, args.record_id, args.attempt_key, args.reason
            )
        elif args.command == "archive":
            result = set_archived(connection, db_path, args.record_id, True)
        elif args.command == "restore":
            result = set_archived(connection, db_path, args.record_id, False)
        else:
            raise ValidationError(f"未知命令：{args.command}")
        emit(result)
        return 0
    except PossibleDuplicateError as exc:
        emit(
            {
                "status": "possible_duplicate",
                "message": "尚未写入。确认同题后填写 record_id；确认不同题后设置 force_create。",
                "candidates": exc.candidates,
            }
        )
        return 3
    except ValidationError as exc:
        emit({"status": "error", "error_type": "validation", "message": str(exc)})
        return 2
    except (OSError, sqlite3.Error) as exc:
        emit({"status": "error", "error_type": "storage", "message": str(exc)})
        return 1
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    raise SystemExit(main())
