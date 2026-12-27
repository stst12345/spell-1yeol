#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""spell.1yeol.com 로컬 서버 — Cloudflare Pages Functions(/api/*) 와 같은 계약을 SQLite 로 구현하고
public/ 정적 파일을 서빙한다. (테스트는 이 모듈을 import 해 make_server/create_server 로 띄운다.)

실행:
  python3 local_server.py --port 8787 --db local.db
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import pathlib
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent
PUBLIC = ROOT / "public"
MIGRATION = ROOT / "migrations" / "0001_init.sql"

SITE_URL = "https://spell.1yeol.com"
SITE_NAME = "맞춤법 맞추기 / Spelling Quiz"
ADSENSE_CLIENT = "ca-pub-3132562341790872"
ADSENSE_ENABLED = True
ADSENSE_SLOTS = {"top": "2917016641", "mid": "8907709921", "bottom": "7935565724"}

LANGS = {
    "ko": {"prefix": "ko", "count": 115},
    "en": {"prefix": "en", "count": 115},
    "ko-learn": {"prefix": "kl", "count": 60},
}
LANG_KEYS = list(LANGS.keys())
SCORE_MODES = ["speed", "survival"]
MODES_ALL = ["speed", "survival", "review"]
LEADERBOARD_LIMIT = 10
DAILY_GOAL = 10
QUESTION_MS = 10000

RATE_LIMIT_DEFAULT = 60
SUGGEST_RATE_DEFAULT = 10
PROGRESS_RATE_DEFAULT = 240
LOGIN_MAX_FAILS_DEFAULT = 10
LOGIN_FAIL_WINDOW_DEFAULT = 900

NICKNAME_MIN = 2
NICKNAME_MAX = 12
PIN_RE = re.compile(r"^\d{4}$")
SESSION_COOKIE = "sp_session"
SESSION_TTL = 30 * 24 * 3600
DEFAULT_SESSION_SECRET = "spell-dev-session-secret-change-me"

KST = timezone(timedelta(hours=9))

NICKNAME_PROFANITY = [
    "시발", "씨발", "씨팔", "시팔", "개새끼", "새끼", "병신", "지랄", "좆", "좆같", "엿먹",
    "미친놈", "미친년", "개년", "개놈", "니미", "엠창", "창녀", "걸레", "똥개", "꺼져",
    "죽어라", "ㅅㅂ", "ㅂㅅ", "ㅈㄴ", "야동", "섹스", "자위", "강간", "성폭행",
    "fuck", "shit", "bitch", "asshole", "bastard", "cunt", "dick", "cock", "pussy",
    "whore", "slut", "nigger", "nigga", "faggot", "porn", "penis", "vagina", "boobs", "motherf",
]
LINK_RE = re.compile(
    r"(https?://|www\.|\b[a-z0-9-]+\.(?:com|net|org|kr|io|co|me|ly|gl|app|dev|xyz|shop|site|link)\b|t\.me/|bit\.ly|youtu\.be)",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?82[-\s.]?)?0?1[016789][-\s.]?\d{3,4}[-\s.]?\d{4}(?!\d)")

_db_lock = threading.Lock()


# ───────────────────────────── 시각/공통 헬퍼 ─────────────────────────────

def utc_now() -> str:
    dt = datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def utc_iso_before(seconds: float) -> str:
    dt = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def kst_day_key(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.astimezone(KST).strftime("%Y-%m-%d")


def kst_day_start_iso() -> str:
    now = datetime.now(KST)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    return start.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def normalize_text(raw) -> str:
    if not isinstance(raw, str):
        return ""
    return re.sub(r"\s+", " ", raw).strip()


def contains_profanity(text: str) -> bool:
    compact = re.sub(r"[\s_\-]+", "", text.lower())
    return any(w in compact for w in NICKNAME_PROFANITY)


def is_allowed_nickname_char(ch: str) -> bool:
    cp = ord(ch)
    if 0xAC00 <= cp <= 0xD7A3:
        return True
    if 0x3131 <= cp <= 0x318E or 0x1100 <= cp <= 0x11FF:
        return True
    if 65 <= cp <= 90 or 97 <= cp <= 122 or 48 <= cp <= 57:
        return True
    return cp in (32, 95, 45)  # space _ -


# ───────────────────────────── 검증 ─────────────────────────────

def validate_nickname(raw):
    if not isinstance(raw, str):
        return {"code": "err", "reason": "required", "message": "닉네임을 입력해 주세요."}
    nick = normalize_text(raw)
    if not nick:
        return {"code": "err", "reason": "required", "message": "닉네임을 입력해 주세요."}
    if len(nick) < NICKNAME_MIN or len(nick) > NICKNAME_MAX:
        return {"code": "err", "reason": "length", "message": "닉네임은 2~12자로 입력해 주세요."}
    if "@" in nick:
        return {"code": "err", "reason": "contact", "message": "닉네임에 전화번호를 넣을 수 없어요."}
    if LINK_RE.search(nick) or "/" in nick or ":" in nick or "." in nick:
        return {"code": "err", "reason": "link", "message": "닉네임에는 링크를 넣을 수 없어요."}
    digits = re.sub(r"\D", "", nick)
    if PHONE_RE.search(nick) or len(digits) >= 7 or "@" in nick:
        return {"code": "err", "reason": "contact", "message": "닉네임에 전화번호를 넣을 수 없어요."}
    for ch in nick:
        if not is_allowed_nickname_char(ch):
            return {"code": "err", "reason": "chars", "message": "닉네임에는 한글, 영문, 숫자, 공백, _, - 만 사용할 수 있어요."}
    if contains_profanity(nick):
        return {"code": "err", "reason": "profanity", "message": "닉네임에 사용할 수 없는 단어가 들어 있어요."}
    return {"code": "ok", "data": {"nickname": nick}}


def validate_pin(raw):
    if not isinstance(raw, str) or not PIN_RE.fullmatch(raw):
        return {"code": "err", "reason": "pin", "message": "PIN은 숫자 4자리로 입력해 주세요."}
    return {"code": "ok", "data": {"pin": raw}}


def validate_score_payload(body):
    if not isinstance(body, dict):
        return {"code": "err", "field": "body", "message": "요청 형식이 올바르지 않아요."}
    mode = body.get("mode")
    if mode not in SCORE_MODES:
        return {"code": "err", "field": "mode", "message": "게임 모드가 올바르지 않아요."}
    lang = body.get("lang")
    if lang not in LANGS:
        return {"code": "err", "field": "lang", "message": "언어가 올바르지 않아요."}
    vals = {}
    for f in ("score", "correct", "streak"):
        v = body.get(f)
        if isinstance(v, bool) or not isinstance(v, int):
            return {"code": "err", "field": f, "message": "점수 형식이 올바르지 않아요."}
        vals[f] = v
    score, correct, streak = vals["score"], vals["correct"], vals["streak"]
    if mode == "speed":
        if not (0 <= correct <= 10):
            return {"code": "err", "field": "correct", "message": "정답 수 범위가 올바르지 않아요."}
        if not (0 <= streak <= correct):
            return {"code": "err", "field": "streak", "message": "콤보 범위가 올바르지 않아요."}
        if correct > 0 and streak < 1:
            return {"code": "err", "field": "streak", "message": "콤보 범위가 올바르지 않아요."}
        if correct == 0:
            if score != 0:
                return {"code": "err", "field": "score", "message": "점수 범위가 올바르지 않아요."}
        elif score < correct * 100 or score > correct * 200:
            return {"code": "err", "field": "score", "message": "점수 범위가 올바르지 않아요."}
    else:
        max_correct = LANGS[lang]["count"]
        if not (0 <= correct <= max_correct):
            return {"code": "err", "field": "correct", "message": "정답 수 범위가 올바르지 않아요."}
        if streak != correct:
            return {"code": "err", "field": "streak", "message": "콤보 범위가 올바르지 않아요."}
        if correct == 0:
            if score != 0:
                return {"code": "err", "field": "score", "message": "점수 범위가 올바르지 않아요."}
        else:
            mx = (5 * correct * correct + 105 * correct) if correct <= 10 else (200 * correct - 450)
            if score < correct * 100 or score > mx:
                return {"code": "err", "field": "score", "message": "점수 범위가 올바르지 않아요."}
    return {"code": "ok", "data": {"mode": mode, "lang": lang, "score": score, "correct": correct, "streak": streak}}


def validate_suggestion(body):
    if not isinstance(body, dict):
        return {"code": "err", "field": "body", "message": "요청 형식이 올바르지 않아요."}
    lang = body.get("lang")
    if lang not in LANGS:
        return {"code": "err", "field": "lang", "message": "언어가 올바르지 않아요."}
    kind = body.get("kind")
    if kind not in ("question", "typo", "idea"):
        return {"code": "err", "field": "kind", "message": "제보 종류가 올바르지 않아요."}
    raw = body.get("body")
    if not isinstance(raw, str):
        return {"code": "err", "field": "body", "reason": "length", "message": "10~500자로 입력해 주세요."}
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    if len(text) < 10 or len(text) > 500:
        return {"code": "err", "field": "body", "reason": "length", "message": "10~500자로 입력해 주세요."}
    if EMAIL_RE.search(text) or PHONE_RE.search(text):
        return {"code": "err", "field": "body", "reason": "contact", "message": "전화번호나 이메일은 넣을 수 없어요."}
    digits = re.sub(r"[\s\-().+]", "", text)
    if re.search(r"\d{8,}", digits):
        return {"code": "err", "field": "body", "reason": "contact", "message": "전화번호나 이메일은 넣을 수 없어요."}
    if LINK_RE.search(text):
        return {"code": "err", "field": "body", "reason": "link", "message": "링크는 넣을 수 없어요."}
    if contains_profanity(text):
        return {"code": "err", "field": "body", "reason": "profanity", "message": "쓸 수 없는 단어가 들어 있어요."}
    return {"code": "ok", "data": {"lang": lang, "kind": kind, "body": text}}


def valid_question_id(lang: str, qid) -> bool:
    if not isinstance(qid, str):
        return False
    info = LANGS.get(lang)
    if not info:
        return False
    m = re.fullmatch(rf"{info['prefix']}-(\d{{3}})", qid)
    if not m:
        return False
    n = int(m.group(1))
    return 1 <= n <= info["count"]


def validate_sync(body):
    if not isinstance(body, dict):
        return {"code": "err", "field": "body", "message": "요청 형식이 올바르지 않아요."}
    lang = body.get("lang")
    if lang not in LANGS:
        return {"code": "err", "field": "lang", "message": "언어가 올바르지 않아요."}
    answers = body.get("answers")
    if not isinstance(answers, list):
        return {"code": "err", "field": "answers", "message": "답안 목록이 필요해요."}
    if len(answers) > 200:
        return {"code": "err", "field": "answers", "message": "한 번에 저장할 수 있는 답안이 너무 많아요."}
    cleaned = []
    for i, a in enumerate(answers):
        if not isinstance(a, dict):
            return {"code": "err", "field": "answers", "message": "답안 형식이 올바르지 않아요."}
        qid, correct, mode = a.get("questionId"), a.get("correct"), a.get("mode")
        if not valid_question_id(lang, qid):
            return {"code": "err", "field": "answers", "message": "문제 번호가 올바르지 않아요."}
        if not isinstance(correct, bool):
            return {"code": "err", "field": "answers", "message": "정답 여부 형식이 올바르지 않아요."}
        if mode not in MODES_ALL:
            return {"code": "err", "field": "answers", "message": "게임 모드가 올바르지 않아요."}
        cleaned.append({"questionId": qid, "correct": correct, "mode": mode})
    return {"code": "ok", "data": {"lang": lang, "answers": cleaned}}


# ───────────────────────────── PIN · 세션 ─────────────────────────────

def hash_pin(salt: str, pin: str) -> str:
    return sha256_hex(f"{salt}:{pin}")


def session_secret(env=None) -> str:
    env = env or {}
    val = env.get("SP_SESSION_SECRET") if isinstance(env, dict) else None
    return val if isinstance(val, str) and val else DEFAULT_SESSION_SECRET


def make_session_token(user_id: int, secret: str, now_ts: int | None = None) -> str:
    now_ts = int(now_ts if now_ts is not None else time.time())
    payload = json.dumps({"uid": int(user_id), "exp": now_ts + SESSION_TTL}, separators=(",", ":")).encode("utf-8")
    p64 = b64url_encode(payload)
    sig = hmac.new(secret.encode("utf-8"), p64.encode("ascii"), hashlib.sha256).digest()
    return p64 + "." + b64url_encode(sig)


def verify_session_token(token, secret: str, now_ts: int | None = None):
    if not isinstance(token, str) or token.count(".") != 1:
        return None
    p64, s64 = token.split(".")
    expect = hmac.new(secret.encode("utf-8"), p64.encode("ascii"), hashlib.sha256).digest()
    try:
        got = b64url_decode(s64)
        if not hmac.compare_digest(expect, got):
            return None
        payload = json.loads(b64url_decode(p64).decode("utf-8"))
    except Exception:
        return None
    now_ts = int(now_ts if now_ts is not None else time.time())
    if not isinstance(payload, dict) or not isinstance(payload.get("uid"), int) or not isinstance(payload.get("exp"), int):
        return None
    if payload["exp"] <= now_ts:
        return None
    return payload["uid"]


def session_cookie(token: str, secure: bool = False, clear: bool = False) -> str:
    if clear:
        return f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
    val = f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL}"
    return val + ("; Secure" if secure else "")


def parse_cookies(header) -> dict:
    out = {}
    if not header:
        return out
    for part in header.split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            out[k.strip()] = v.strip()
    return out


def public_user(row) -> dict:
    return {
        "id": row["id"],
        "nickname": row["nickname"],
        "lang": row["lang"],
        "createdAt": row["created_at"],
        "lastLoginAt": row["last_login_at"],
    }


# ───────────────────────────── DB ─────────────────────────────

def connect(db_path):
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(db_path) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(MIGRATION.read_text(encoding="utf-8"))
        conn.commit()
    finally:
        conn.close()


def one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()


def all_rows(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def db_flags(env):
    env = env or {}

    def num(key, default):
        try:
            v = int(env.get(key, default))
            return v if v > 0 else default
        except (TypeError, ValueError):
            return default

    return {
        "score": num("RATE_LIMIT_PER_HOUR", RATE_LIMIT_DEFAULT),
        "suggest": num("SUGGEST_RATE_PER_HOUR", SUGGEST_RATE_DEFAULT),
        "progress": num("PROGRESS_RATE_PER_HOUR", PROGRESS_RATE_DEFAULT),
        "login_max": num("LOGIN_MAX_FAILS", LOGIN_MAX_FAILS_DEFAULT),
        "login_window": num("LOGIN_FAIL_WINDOW_SEC", LOGIN_FAIL_WINDOW_DEFAULT),
    }


# ───────────────────────────── 진척 계산 ─────────────────────────────

def compute_mastered(correct_count: int, wrong_count: int, mode: str = "speed", correct: bool = True) -> int:
    """마스터 규칙(JS computeMastered 와 동일): 오답이면 해제. 복습 모드에서 맞히면 즉시 마스터,
    그 밖에는 두 번 이상 맞히고 (정답 - 오답) >= 1 이면 마스터."""
    if not correct:
        return 0
    if mode == "review":
        return 1
    return 1 if (correct_count >= 2 and (correct_count - wrong_count) >= 1) else 0


def compute_streak(days: set[str], today: str) -> int:
    if not days:
        return 0
    try:
        base = datetime.strptime(today, "%Y-%m-%d").date()
    except ValueError:
        return 0
    if today in days:
        cur = base
    elif (base - timedelta(days=1)).isoformat() in days:
        cur = base - timedelta(days=1)
    else:
        return 0
    n = 0
    while cur.isoformat() in days:
        n += 1
        cur = cur - timedelta(days=1)
    return n


def progress_payload(conn, user_row, lang: str) -> dict:
    uid = user_row["id"]
    rows = all_rows(
        conn,
        "SELECT question_id, lang, attempts, correct_count, wrong_count, mastered, last_seen_at "
        "FROM sp_progress WHERE user_id = ? AND lang = ? ORDER BY last_seen_at DESC, question_id ASC",
        (uid, lang),
    )
    questions = []
    correct = wrong = mastered = 0
    for r in rows:
        questions.append({
            "questionId": r["question_id"], "lang": r["lang"], "attempts": r["attempts"],
            "correctCount": r["correct_count"], "wrongCount": r["wrong_count"],
            "mastered": bool(r["mastered"]), "lastSeenAt": r["last_seen_at"],
        })
        correct += int(r["correct_count"])
        wrong += int(r["wrong_count"])
        mastered += 1 if r["mastered"] else 0
    total_attempts = correct + wrong
    xp = correct * 10 + mastered * 15
    today = kst_day_key()
    days_rows = all_rows(conn, "SELECT day, answers FROM sp_study_days WHERE user_id = ?", (uid,))
    days = {r["day"] for r in days_rows}
    today_answered = 0
    for r in days_rows:
        if r["day"] == today:
            today_answered = int(r["answers"])
    summary = {
        "totalQuestions": LANGS[lang]["count"],
        "studied": len(rows),
        "mastered": mastered,
        "correct": correct,
        "wrong": wrong,
        "totalAttempts": total_attempts,
        "accuracy": int(correct * 100 / total_attempts + 0.5) if total_attempts else 0,
        "streakDays": compute_streak(days, today),
        "studyDays": len(days),
        "todayAnswered": today_answered,
        "dailyGoal": DAILY_GOAL,
        "xp": xp,
        "level": 1 + xp // 100,
        "xpInto": xp % 100,
        "xpNext": 100,
    }
    mode_rows = all_rows(
        conn, "SELECT mode, answers, correct, sessions FROM sp_mode_stats WHERE user_id = ? AND lang = ?",
        (uid, lang),
    )
    order = {m: i for i, m in enumerate(MODES_ALL)}
    modes = []
    for r in sorted(mode_rows, key=lambda x: order.get(x["mode"], 9)):
        ans = int(r["answers"])
        cor = int(r["correct"])
        modes.append({
            "mode": r["mode"], "answers": ans, "correct": cor,
            "accuracy": int(cor * 100 / ans + 0.5) if ans else 0, "sessions": int(r["sessions"]),
        })
    return {
        "ok": True, "authenticated": True, "lang": lang,
        "user": public_user(user_row), "summary": summary, "questions": questions, "modes": modes,
    }


# ───────────────────────────── 랭킹 ─────────────────────────────

def leaderboard_scope(mode: str, lang: str, period: str):
    sql = "mode = ? AND lang = ? AND nickname IS NOT NULL AND correct >= 1"
    params = [mode, lang]
    if period == "today":
        sql += " AND created_at >= ?"
        params.append(kst_day_start_iso())
    return sql, params


def leaderboard_payload(conn, mode: str, lang: str, period: str) -> dict:
    scope_sql, params = leaderboard_scope(mode, lang, period)
    rows = all_rows(
        conn,
        "SELECT id, nickname, score, correct, streak, created_at FROM sp_scores WHERE " + scope_sql +
        " ORDER BY score DESC, created_at ASC, id ASC LIMIT " + str(LEADERBOARD_LIMIT),
        params,
    )
    count = int(one(conn, "SELECT COUNT(*) AS n FROM sp_scores WHERE " + scope_sql, params)["n"] or 0)
    entries = []
    prev_score = None
    prev_rank = 0
    for i, r in enumerate(rows):
        score = int(r["score"])
        rank = prev_rank if (i > 0 and score == prev_score) else i + 1
        prev_score, prev_rank = score, rank
        entries.append({
            "rank": rank, "nickname": str(r["nickname"]), "score": score,
            "correct": int(r["correct"]), "streak": int(r["streak"]), "created_at": str(r["created_at"]),
        })
    return {
        "ok": True, "mode": mode, "lang": lang, "period": period, "limit": LEADERBOARD_LIMIT,
        "entries": entries, "count": count,
        "topScore": entries[0]["score"] if entries else None,
        "tenthScore": entries[LEADERBOARD_LIMIT - 1]["score"] if len(entries) >= LEADERBOARD_LIMIT else None,
        "updatedAt": utc_now(),
    }


def rank_info(conn, mode: str, lang: str, score: int, correct: int, period: str = "all") -> dict:
    info = {"eligible": correct >= 1, "rank": None, "in_top10": False, "leaderboardCount": 0,
            "topScore": None, "tenthScore": None}
    scope_sql, params = leaderboard_scope(mode, lang, period)
    count = int(one(conn, "SELECT COUNT(*) AS n FROM sp_scores WHERE " + scope_sql, params)["n"] or 0)
    info["leaderboardCount"] = count
    top = one(conn, "SELECT score FROM sp_scores WHERE " + scope_sql + " ORDER BY score DESC, created_at ASC, id ASC LIMIT 1", params)
    tenth = all_rows(conn, "SELECT score FROM sp_scores WHERE " + scope_sql + " ORDER BY score DESC, created_at ASC, id ASC LIMIT 1 OFFSET 9", params)
    info["topScore"] = int(top["score"]) if top else None
    info["tenthScore"] = int(tenth[0]["score"]) if tenth else None
    if info["eligible"]:
        better = int(one(conn, "SELECT COUNT(*) AS n FROM sp_scores WHERE " + scope_sql + " AND score > ?", params + [score])["n"] or 0)
        info["rank"] = 1 + better
        info["in_top10"] = info["rank"] <= LEADERBOARD_LIMIT
    return info


# ───────────────────────────── API ─────────────────────────────

class Api:
    def __init__(self, db_path, env=None):
        self.db_path = str(db_path)
        self.env = env or {}

    def _err(self, status, code, message, extra=None):
        data = {"ok": False, "error": code, "message": message}
        if extra:
            data.update(extra)
        return status, data, {}

    def _limit(self, key):
        return db_flags(self.env)[key]

    def _record_rate(self, conn, key, action, limit, window_sec, now):
        recent = int(one(
            conn, "SELECT COUNT(*) AS n FROM sp_rate_events WHERE client_key = ? AND action = ? AND created_at >= ?",
            (key, action, utc_iso_before(window_sec)),
        )["n"] or 0)
        if recent >= limit:
            return False
        conn.execute("DELETE FROM sp_rate_events WHERE created_at < ?", (utc_iso_before(86400),))
        conn.execute("INSERT INTO sp_rate_events (client_key, action, created_at) VALUES (?, ?, ?)", (key, action, now))
        return True

    def _user_from_cookie(self, conn, cookies):
        token = (cookies or {}).get(SESSION_COOKIE)
        uid = verify_session_token(token, session_secret(self.env))
        if uid is None:
            return None
        return one(conn, "SELECT * FROM sp_users WHERE id = ?", (uid,))

    # ── GET ──
    def handle(self, method, path, query, body, client_ip, cookies=None, secure=False):
        if path == "/api/health":
            if method != "GET":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            try:
                conn = connect(self.db_path)
                try:
                    row = one(conn, "SELECT 1 AS ok")
                finally:
                    conn.close()
                ok = bool(row and int(row["ok"]) == 1)
            except Exception:
                ok = False
            return 200, {"ok": ok, "db": "ok" if ok else "error", "runtime": "local-sqlite"}, {}
        if path == "/api/config":
            if method != "GET":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            flags = db_flags(self.env)
            return 200, {
                "ok": True, "siteUrl": SITE_URL, "siteName": SITE_NAME,
                "adsense": {"client": ADSENSE_CLIENT, "enabled": ADSENSE_ENABLED, "slots": dict(ADSENSE_SLOTS)},
                "languages": LANG_KEYS, "modes": SCORE_MODES, "allModes": MODES_ALL,
                "questionCounts": {k: v["count"] for k, v in LANGS.items()},
                "dailyGoal": DAILY_GOAL, "questionMs": QUESTION_MS,
                "rateLimitPerHour": flags["score"], "suggestRatePerHour": flags["suggest"],
                "progressRatePerHour": flags["progress"], "loginMaxFails": flags["login_max"],
                "leaderboard": {"limit": LEADERBOARD_LIMIT, "periods": ["all", "today"], "modes": SCORE_MODES,
                                "languages": LANG_KEYS, "nickname": {"min": NICKNAME_MIN, "max": NICKNAME_MAX}},
                "auth": {"cookie": SESSION_COOKIE, "sessionDays": 30, "pinDigits": 4},
            }, {}
        if path == "/api/leaderboard":
            if method != "GET":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            mode = (q1(query, "mode") or "speed").strip().lower() or "speed"
            if mode not in SCORE_MODES:
                return self._err(400, "validation", "게임 모드가 올바르지 않아요.", {"fields": {"mode": "게임 모드가 올바르지 않아요."}})
            lang = (q1(query, "lang") or "ko").strip().lower()
            if lang not in LANGS:
                return self._err(400, "validation", "언어가 올바르지 않아요.", {"fields": {"lang": "언어가 올바르지 않아요."}})
            period = (q1(query, "period") or "all").strip().lower()
            if period not in ("all", "today"):
                return self._err(400, "validation", "기간은 all 또는 today 만 가능해요.", {"fields": {"period": "기간은 all 또는 today 만 가능해요."}})
            conn = connect(self.db_path)
            try:
                payload = leaderboard_payload(conn, mode, lang, period)
            finally:
                conn.close()
            return 200, payload, {}
        if path == "/api/auth/me":
            if method != "GET":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            conn = connect(self.db_path)
            try:
                user = self._user_from_cookie(conn, cookies)
            finally:
                conn.close()
            if not user:
                return 200, {"ok": True, "authenticated": False, "user": None}, {}
            return 200, {"ok": True, "authenticated": True, "user": public_user(user)}, {}
        if path == "/api/progress":
            if method != "GET":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            conn = connect(self.db_path)
            try:
                user = self._user_from_cookie(conn, cookies)
                if not user:
                    return self._err(401, "unauthorized", "로그인이 필요해요.")
                lang = (q1(query, "lang") or user["lang"] or "ko").strip().lower()
                if lang not in LANGS:
                    return self._err(400, "validation", "언어가 올바르지 않아요.", {"fields": {"lang": "언어가 올바르지 않아요."}})
                payload = progress_payload(conn, user, lang)
            finally:
                conn.close()
            return 200, payload, {}
        if path == "/api/scores":
            if method != "POST":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            return self._create_score(body, client_ip)
        if path == "/api/suggestions":
            if method != "POST":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            return self._create_suggestion(body, client_ip)
        if path == "/api/auth/login":
            if method != "POST":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            return self._auth_login(body, client_ip, secure)
        if path == "/api/auth/logout":
            if method != "POST":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            return 200, {"ok": True, "authenticated": False}, {"Set-Cookie": session_cookie("", secure, clear=True)}
        if path == "/api/progress/sync":
            if method != "POST":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            return self._progress_sync(body, client_ip, cookies)
        return self._err(404, "not_found", "없는 API 주소예요.")

    # ── POST /api/scores ──
    def _create_score(self, body, client_ip):
        if not isinstance(body, dict):
            return self._err(400, "invalid_json", "요청 형식이 올바르지 않아요.")
        if isinstance(body.get("website"), str) and body.get("website").strip():
            return self._err(400, "spam", "요청을 처리할 수 없어요.")
        v = validate_score_payload(body)
        if v["code"] != "ok":
            return self._err(400, "validation", v["message"], {"fields": {v["field"]: v["message"]}})
        d = v["data"]
        nick_raw = body.get("nickname")
        nick_requested = nick_raw is not None and not (isinstance(nick_raw, str) and not normalize_text(nick_raw))
        nick = None
        if nick_requested:
            nv = validate_nickname(nick_raw)
            if nv["code"] != "ok":
                return self._err(400, "validation", nv["message"], {"reason": nv["reason"], "fields": {"nickname": nv["message"]}})
            nick = nv["data"]["nickname"]
        eligible = d["correct"] >= 1
        nickname_to_store = nick if (nick and eligible) else None
        key = sha256_hex(f"{client_ip or 'local'}|spell-v1")[:32]
        limit = self._limit("score")
        with _db_lock:
            conn = connect(self.db_path)
            try:
                if not self._record_rate(conn, key, "score", limit, 3600, utc_now()):
                    conn.rollback()
                    return self._err(429, "rate_limited", "기록이 너무 많아요. 잠시 후 다시 시도해 주세요.")
                now = utc_now()
                cur = conn.execute(
                    "INSERT INTO sp_scores (mode, lang, nickname, score, correct, streak, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (d["mode"], d["lang"], nickname_to_store, d["score"], d["correct"], d["streak"], now),
                )
                new_id = cur.lastrowid
                conn.commit()
                info = rank_info(conn, d["mode"], d["lang"], d["score"], d["correct"])
            finally:
                conn.close()
        registered = nickname_to_store is not None
        payload = {
            "ok": True, "id": new_id, "mode": d["mode"], "lang": d["lang"], "score": d["score"],
            "correct": d["correct"], "streak": d["streak"], "eligible": eligible, "registered": registered,
            "nickname": nickname_to_store, "rank": info["rank"] if registered else None,
            "in_top10": info["in_top10"] if registered else False,
            "leaderboardCount": info["leaderboardCount"], "topScore": info["topScore"], "tenthScore": info["tenthScore"],
            "message": "순위표에 등록했어요." if registered else ("기록을 저장했어요." if not nick_requested else "순위표 등재 기준에 미달해 통계에만 저장했어요."),
        }
        if nick_requested and not registered:
            payload["reason"] = "not_eligible"
        return 201, payload, {}

    # ── POST /api/suggestions ──
    def _create_suggestion(self, body, client_ip):
        if not isinstance(body, dict):
            return self._err(400, "invalid_json", "요청 형식이 올바르지 않아요.")
        if isinstance(body.get("website"), str) and body.get("website").strip():
            return self._err(400, "spam", "요청을 처리할 수 없어요.")
        v = validate_suggestion(body)
        if v["code"] != "ok":
            return self._err(400, "validation", v["message"], {"reason": v.get("reason"), "fields": {v["field"]: v["message"]}})
        d = v["data"]
        key = sha256_hex(f"{client_ip or 'local'}|spell-v1")[:32]
        limit = self._limit("suggest")
        with _db_lock:
            conn = connect(self.db_path)
            try:
                if not self._record_rate(conn, key, "suggest", limit, 3600, utc_now()):
                    conn.rollback()
                    return self._err(429, "rate_limited", "제보가 너무 많아요. 잠시 후 다시 시도해 주세요.")
                cur = conn.execute(
                    "INSERT INTO sp_suggestions (lang, kind, body, created_at) VALUES (?, ?, ?, ?)",
                    (d["lang"], d["kind"], d["body"], utc_now()),
                )
                new_id = cur.lastrowid
                conn.commit()
            finally:
                conn.close()
        return 201, {"ok": True, "id": new_id, "message": "제보 감사합니다!"}, {}

    # ── POST /api/auth/login ──
    def _auth_login(self, body, client_ip, secure):
        if not isinstance(body, dict):
            return self._err(400, "invalid_json", "요청 형식이 올바르지 않아요.")
        if isinstance(body.get("website"), str) and body.get("website").strip():
            return self._err(400, "spam", "요청을 처리할 수 없어요.")
        nv = validate_nickname(body.get("nickname"))
        if nv["code"] != "ok":
            return self._err(400, "validation", nv["message"], {"reason": nv["reason"], "fields": {"nickname": nv["message"]}})
        pv = validate_pin(body.get("pin"))
        if pv["code"] != "ok":
            return self._err(400, "validation", pv["message"], {"reason": "pin", "fields": {"pin": pv["message"]}})
        nickname, pin = nv["data"]["nickname"], pv["data"]["pin"]
        lang = body.get("lang") if body.get("lang") in LANGS else "ko"
        key = sha256_hex(f"{client_ip or 'local'}|spell-auth-v1")[:32]
        flags = db_flags(self.env)
        with _db_lock:
            conn = connect(self.db_path)
            try:
                recent_fail = int(one(
                    conn, "SELECT COUNT(*) AS n FROM sp_rate_events WHERE client_key = ? AND action = 'login_fail' AND created_at >= ?",
                    (key, utc_iso_before(flags["login_window"])),
                )["n"] or 0)
                if recent_fail >= flags["login_max"]:
                    return self._err(429, "too_many_attempts", "로그인 시도가 너무 많아요. 잠시 후 다시 시도해 주세요.")
                now = utc_now()
                user = one(conn, "SELECT * FROM sp_users WHERE nickname = ?", (nickname,))
                if user is None:
                    salt = secrets.token_hex(16)
                    cur = conn.execute(
                        "INSERT INTO sp_users (nickname, pin_hash, pin_salt, lang, created_at, last_login_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (nickname, hash_pin(salt, pin), salt, lang, now, now),
                    )
                    uid = cur.lastrowid
                    conn.execute("DELETE FROM sp_rate_events WHERE created_at < ?", (utc_iso_before(86400),))
                    conn.commit()
                    created = True
                    user = one(conn, "SELECT * FROM sp_users WHERE id = ?", (uid,))
                else:
                    if not hmac.compare_digest(hash_pin(user["pin_salt"], pin), user["pin_hash"]):
                        conn.execute("DELETE FROM sp_rate_events WHERE created_at < ?", (utc_iso_before(86400),))
                        conn.execute("INSERT INTO sp_rate_events (client_key, action, created_at) VALUES (?, 'login_fail', ?)", (key, now))
                        conn.commit()
                        return self._err(401, "invalid_credentials", "닉네임 또는 PIN이 맞지 않아요.")
                    conn.execute("UPDATE sp_users SET last_login_at = ? WHERE id = ?", (now, user["id"]))
                    conn.commit()
                    user = one(conn, "SELECT * FROM sp_users WHERE id = ?", (user["id"],))
                    created = False
                token = make_session_token(user["id"], session_secret(self.env))
            finally:
                conn.close()
        headers = {"Set-Cookie": session_cookie(token, secure)}
        return 200, {"ok": True, "authenticated": True, "created": created, "user": public_user(user)}, headers

    # ── POST /api/progress/sync ──
    def _progress_sync(self, body, client_ip, cookies):
        conn = connect(self.db_path)
        try:
            user = self._user_from_cookie(conn, cookies)
            if not user:
                return self._err(401, "unauthorized", "로그인이 필요해요.")
            v = validate_sync(body)
            if v["code"] != "ok":
                return self._err(400, "validation", v["message"], {"fields": {v["field"]: v["message"]}})
            d = v["data"]
            answers, lang = d["answers"], d["lang"]
            key = sha256_hex(f"{client_ip or 'local'}|spell-v1")[:32]
            limit = self._limit("progress")
            with _db_lock:
                conn2 = connect(self.db_path)
                try:
                    if not self._record_rate(conn2, key, "progress", limit, 3600, utc_now()):
                        conn2.rollback()
                        return self._err(429, "rate_limited", "요청이 너무 많아요. 잠시 후 다시 시도해 주세요.")
                    now = utc_now()
                    today = kst_day_key()
                    uid = user["id"]
                    for a in answers:
                        row = one(conn2, "SELECT * FROM sp_progress WHERE user_id = ? AND question_id = ?", (uid, a["questionId"]))
                        attempts = int(row["attempts"]) if row else 0
                        cc = int(row["correct_count"]) if row else 0
                        wc = int(row["wrong_count"]) if row else 0
                        attempts += 1
                        if a["correct"]:
                            cc += 1
                            mastered = compute_mastered(cc, wc, a["mode"], True)
                        else:
                            wc += 1
                            mastered = 0
                        conn2.execute(
                            "INSERT INTO sp_progress (user_id, question_id, lang, attempts, correct_count, wrong_count, mastered, last_seen_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                            "ON CONFLICT(user_id, question_id) DO UPDATE SET lang = excluded.lang, attempts = excluded.attempts, "
                            "correct_count = excluded.correct_count, wrong_count = excluded.wrong_count, mastered = excluded.mastered, last_seen_at = excluded.last_seen_at",
                            (uid, a["questionId"], lang, attempts, cc, wc, mastered, now),
                        )
                    if answers:
                        conn2.execute(
                            "INSERT INTO sp_study_days (user_id, day, answers) VALUES (?, ?, ?) "
                            "ON CONFLICT(user_id, day) DO UPDATE SET answers = answers + excluded.answers",
                            (uid, today, len(answers)),
                        )
                        groups = {}
                        for a in answers:
                            g = groups.setdefault(a["mode"], {"answers": 0, "correct": 0})
                            g["answers"] += 1
                            g["correct"] += 1 if a["correct"] else 0
                        for mode, g in groups.items():
                            conn2.execute(
                                "INSERT INTO sp_mode_stats (user_id, lang, mode, answers, correct, sessions, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?) "
                                "ON CONFLICT(user_id, lang, mode) DO UPDATE SET answers = answers + excluded.answers, "
                                "correct = correct + excluded.correct, sessions = sessions + 1, updated_at = excluded.updated_at",
                                (uid, lang, mode, g["answers"], g["correct"], now),
                            )
                    conn2.commit()
                    payload = progress_payload(conn2, user, lang)
                finally:
                    conn2.close()
            payload["synced"] = len(answers)
            return 200, payload, {}
        finally:
            conn.close()


def q1(query, key, default=""):
    vals = query.get(key) if isinstance(query, dict) else None
    if not vals:
        return default
    return vals[0]


# ───────────────────────────── HTTP 서버 ─────────────────────────────

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".png": "image/png", ".svg": "image/svg+xml", ".xml": "application/xml; charset=utf-8",
    ".txt": "text/plain; charset=utf-8", ".ico": "image/x-icon",
}


def make_handler(api: Api, public_dir: pathlib.Path):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(public_dir), **kwargs)

        def log_message(self, *args):
            pass

        def _send_json(self, status, data, headers=None):
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _api(self, method):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = urllib.parse.parse_qs(parsed.query)
            body = None
            if method == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length > 0 else b""
                if len(raw) > 20000:
                    self._send_json(413, {"ok": False, "error": "too_large", "message": "요청이 너무 커요."})
                    return
                if raw:
                    try:
                        body = json.loads(raw.decode("utf-8"))
                    except Exception:
                        self._send_json(400, {"ok": False, "error": "invalid_json", "message": "요청 형식이 올바르지 않아요."})
                        return
                else:
                    body = {}
            cookies = parse_cookies(self.headers.get("Cookie"))
            ip = self.headers.get("CF-Connecting-IP") or "127.0.0.1"
            secure = (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"
            status, data, headers = api.handle(method, path, query, body, ip, cookies, secure)
            self._send_json(status, data, headers)

        def do_OPTIONS(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path.startswith("/api/"):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path.startswith("/api/"):
                return self._api("GET")
            clean = parsed.path
            if clean in ("/privacy", "/privacy/"):
                clean = "/privacy.html"
            self.path = clean + (("?" + parsed.query) if parsed.query else "")
            return super().do_GET()

        def do_HEAD(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path.startswith("/api/"):
                return self._api("GET")
            return super().do_HEAD()

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path.startswith("/api/"):
                return self._api("POST")
            self.send_response(405)
            self.end_headers()

    return Handler


def create_server(port=0, db_path=None, env=None, public_dir=None, host="127.0.0.1"):
    """테스트·개발용 서버 생성. (port=0 이면 임의 포트, 반환: (httpd, port))"""
    db_path = pathlib.Path(db_path) if db_path else (ROOT / "local.db")
    init_db(db_path)
    api = Api(db_path, env=env)
    handler = make_handler(api, pathlib.Path(public_dir) if public_dir else PUBLIC)
    ThreadingHTTPServer.allow_reuse_address = True
    httpd = ThreadingHTTPServer((host, port), handler)
    return httpd, httpd.server_address[1]


def make_server(db_path=None, port=0, env=None):
    return create_server(port=port, db_path=db_path, env=env)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8787")))
    ap.add_argument("--db", default=str(ROOT / "local.db"))
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()
    if args.reset and pathlib.Path(args.db).exists():
        pathlib.Path(args.db).unlink()
    httpd, port = make_server(args.db, args.port, env=os.environ)
    print(f"spell-1yeol local server: http://127.0.0.1:{port}  (db={args.db})", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
