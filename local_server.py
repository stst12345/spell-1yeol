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
MIGRATIONS_DIR = ROOT / "migrations"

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

ADMIN_COOKIE = "spell_admin"
ADMIN_SESSION_TTL = 12 * 3600
ADMIN_FAIL_MAX_DEFAULT = 10
ADMIN_FAIL_WINDOW_DEFAULT = 900
ADMIN_FAIL_DELAY_MS_DEFAULT = 400
ADMIN_STATUSES = ["new", "reviewed", "done", "rejected"]
ADMIN_STATUS_LABELS = {"new": "대기", "reviewed": "검토 중", "done": "처리 완료", "rejected": "보류"}
LANG_LABELS = {"ko": "한국어 맞춤법", "en": "English Spelling", "ko-learn": "Learn Korean"}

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


def env_value(env, key, default=None):
    try:
        return env.get(key, default) if env is not None else default
    except Exception:
        return default


def session_secret(env=None) -> str:
    val = env_value(env, "SP_SESSION_SECRET")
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


# ───────────────────────────── 관리자 인증 (/admin) ─────────────────────────────

def admin_configured(env) -> bool:
    pw = env_value(env, "SPELL_ADMIN_PASSWORD")
    return isinstance(pw, str) and len(pw) >= 8


def create_admin_token(admin_password: str, now_ms: int | None = None) -> str:
    now = int(now_ms / 1000) if now_ms is not None else int(time.time())
    payload = json.dumps({"v": 1, "sub": "admin", "iat": now, "exp": now + ADMIN_SESSION_TTL}, separators=(",", ":")).encode("utf-8")
    p64 = b64url_encode(payload)
    sig = hmac.new(f"{admin_password}|spell-admin-session-v1".encode("utf-8"), p64.encode("ascii"), hashlib.sha256).digest()
    return p64 + "." + b64url_encode(sig)


def verify_admin_token(admin_password, token, now_ms: int | None = None):
    if not isinstance(admin_password, str) or not admin_password or not isinstance(token, str) or token.count(".") != 1:
        return None
    p64, s64 = token.split(".")
    expect = hmac.new(f"{admin_password}|spell-admin-session-v1".encode("utf-8"), p64.encode("ascii"), hashlib.sha256).digest()
    try:
        got = b64url_decode(s64)
        if not hmac.compare_digest(expect, got):
            return None
        payload = json.loads(b64url_decode(p64).decode("utf-8"))
    except Exception:
        return None
    now = int(now_ms / 1000) if now_ms is not None else int(time.time())
    if not isinstance(payload, dict) or payload.get("sub") != "admin":
        return None
    if not isinstance(payload.get("exp"), int) or payload["exp"] <= now:
        return None
    return payload


def admin_cookie(token: str, secure: bool = False, clear: bool = False) -> str:
    if clear:
        return f"{ADMIN_COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
    val = f"{ADMIN_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={ADMIN_SESSION_TTL}"
    return val + ("; Secure" if secure else "")


# ───────────────────────────── DB ─────────────────────────────

def connect(db_path):
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def init_db(db_path) -> None:
    conn = connect(db_path)
    try:
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            conn.executescript(path.read_text(encoding="utf-8"))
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

    def num0(key, default):
        try:
            v = int(env.get(key, default))
            return v if v >= 0 else default
        except (TypeError, ValueError):
            return default

    return {
        "score": num("RATE_LIMIT_PER_HOUR", RATE_LIMIT_DEFAULT),
        "suggest": num("SUGGEST_RATE_PER_HOUR", SUGGEST_RATE_DEFAULT),
        "progress": num("PROGRESS_RATE_PER_HOUR", PROGRESS_RATE_DEFAULT),
        "login_max": num("LOGIN_MAX_FAILS", LOGIN_MAX_FAILS_DEFAULT),
        "login_window": num("LOGIN_FAIL_WINDOW_SEC", LOGIN_FAIL_WINDOW_DEFAULT),
        "admin_max": num("ADMIN_MAX_FAILS", ADMIN_FAIL_MAX_DEFAULT),
        "admin_window": num("ADMIN_FAIL_WINDOW_SEC", ADMIN_FAIL_WINDOW_DEFAULT),
        "admin_delay_ms": num0("ADMIN_FAIL_DELAY_MS", ADMIN_FAIL_DELAY_MS_DEFAULT),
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


# ───────────────────────────── 관리자 통계 · 관리 데이터 ─────────────────────────────

def admin_pct(correct: int, answers: int) -> int:
    return int(correct * 100 / answers + 0.5) if answers > 0 else 0


def _admin_scalar(conn, sql: str, params=()) -> int:
    row = one(conn, sql, params)
    return int(row["n"] or 0) if row else 0


def _map_wrong_row(r) -> dict:
    attempts = int(r["attempts"] or 0)
    correct = int(r["correct"] or 0)
    return {
        "questionId": r["question_id"], "lang": r["lang"], "attempts": attempts, "correct": correct,
        "wrong": int(r["wrong"] or 0), "accuracy": admin_pct(correct, attempts),
        "learners": int(r["learners"] or 0), "mastered": int(r["mastered"] or 0),
    }


def shift_day(day: str, delta: int) -> str:
    d = datetime.strptime(day, "%Y-%m-%d") + timedelta(days=delta)
    return d.strftime("%Y-%m-%d")


def day_start_iso(day: str) -> str:
    dt = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=KST).astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def admin_stats_payload(conn, days: int = 14) -> dict:
    today = kst_day_key()
    day_keys = [shift_day(today, -i) for i in range(days - 1, -1, -1)]
    first_day = day_keys[0]
    since_iso = day_start_iso(first_day)
    today_iso = kst_day_start_iso()
    week_start = shift_day(today, -6)
    week_start_iso = day_start_iso(week_start)

    users_total = _admin_scalar(conn, "SELECT COUNT(*) AS n FROM sp_users")
    users_today = _admin_scalar(conn, "SELECT COUNT(*) AS n FROM sp_users WHERE created_at >= ?", (today_iso,))
    users_7d = _admin_scalar(conn, "SELECT COUNT(*) AS n FROM sp_users WHERE created_at >= ?", (week_start_iso,))
    answers_today = _admin_scalar(conn, "SELECT COALESCE(SUM(answers), 0) AS n FROM sp_study_days WHERE day = ?", (today,))
    answers_7d = _admin_scalar(conn, "SELECT COALESCE(SUM(answers), 0) AS n FROM sp_study_days WHERE day >= ? AND day <= ?", (week_start, today))
    answers_total = _admin_scalar(conn, "SELECT COALESCE(SUM(answers), 0) AS n FROM sp_mode_stats")
    correct_total = _admin_scalar(conn, "SELECT COALESCE(SUM(correct), 0) AS n FROM sp_mode_stats")
    open_suggestions = _admin_scalar(conn, "SELECT COUNT(*) AS n FROM sp_suggestions WHERE status = 'new'")
    suggestions_total = _admin_scalar(conn, "SELECT COUNT(*) AS n FROM sp_suggestions")
    scores_total = _admin_scalar(conn, "SELECT COUNT(*) AS n FROM sp_scores")
    scores_today = _admin_scalar(conn, "SELECT COUNT(*) AS n FROM sp_scores WHERE created_at >= ?", (today_iso,))
    bank = {k: v["count"] for k, v in LANGS.items()}
    bank["total"] = sum(bank.values())

    day_map = {d: {"day": d, "answers": 0, "correct": 0, "newUsers": 0, "scores": 0, "hasDaily": False} for d in day_keys}
    for r in all_rows(conn, "SELECT day, COALESCE(SUM(answers), 0) AS answers FROM sp_study_days WHERE day >= ? AND day <= ? GROUP BY day", (first_day, today)):
        if r["day"] in day_map:
            day_map[r["day"]]["answers"] = int(r["answers"] or 0)
    for r in all_rows(conn, "SELECT day, COALESCE(SUM(answers), 0) AS answers, COALESCE(SUM(correct), 0) AS correct FROM sp_daily_stats WHERE day >= ? AND day <= ? GROUP BY day", (first_day, today)):
        if r["day"] in day_map:
            day_map[r["day"]]["correct"] = int(r["correct"] or 0)
            day_map[r["day"]]["hasDaily"] = int(r["answers"] or 0) > 0
    for r in all_rows(conn, "SELECT date(created_at, '+9 hours') AS day, COUNT(*) AS n FROM sp_users WHERE created_at >= ? GROUP BY day", (since_iso,)):
        if r["day"] in day_map:
            day_map[r["day"]]["newUsers"] = int(r["n"] or 0)
    for r in all_rows(conn, "SELECT date(created_at, '+9 hours') AS day, COUNT(*) AS n FROM sp_scores WHERE created_at >= ? GROUP BY day", (since_iso,)):
        if r["day"] in day_map:
            day_map[r["day"]]["scores"] = int(r["n"] or 0)
    daily = []
    for d in day_keys:
        x = day_map[d]
        acc = admin_pct(x["correct"], x["answers"]) if (x["hasDaily"] and x["answers"] > 0) else None
        daily.append({"day": x["day"], "answers": x["answers"], "correct": x["correct"], "accuracy": acc, "newUsers": x["newUsers"], "scores": x["scores"]})

    by_lang = {r["lang"]: r for r in all_rows(conn, "SELECT lang, COALESCE(SUM(answers), 0) AS answers, COALESCE(SUM(correct), 0) AS correct, COALESCE(SUM(sessions), 0) AS sessions, COUNT(DISTINCT user_id) AS learners FROM sp_mode_stats GROUP BY lang")}
    by_lang_period = {r["lang"]: r for r in all_rows(conn, "SELECT lang, COALESCE(SUM(answers), 0) AS answers, COALESCE(SUM(correct), 0) AS correct FROM sp_daily_stats WHERE day >= ? AND day <= ? GROUP BY lang", (first_day, today))}
    by_lang_users = {r["lang"]: r for r in all_rows(conn, "SELECT lang, COUNT(*) AS n FROM sp_users GROUP BY lang")}
    by_lang_scores = {r["lang"]: r for r in all_rows(conn, "SELECT lang, COUNT(*) AS n, COALESCE(AVG(score), 0) AS avg_score, COALESCE(MAX(score), 0) AS max_score FROM sp_scores GROUP BY lang")}
    total_lang_answers = sum(int((by_lang.get(k) or {})["answers"] if by_lang.get(k) else 0) or 0 for k in LANG_KEYS)
    languages = []
    for lang in LANG_KEYS:
        r = by_lang.get(lang) or {}
        p = by_lang_period.get(lang) or {}
        u = by_lang_users.get(lang) or {}
        s = by_lang_scores.get(lang) or {}
        answers = int(r.get("answers") or 0) if hasattr(r, "get") else int(r["answers"] or 0)
        correct = int(r["correct"] or 0) if r else 0
        p_answers = int(p["answers"] or 0) if p else 0
        p_correct = int(p["correct"] or 0) if p else 0
        languages.append({
            "lang": lang, "label": LANG_LABELS.get(lang, lang), "bankCount": LANGS[lang]["count"],
            "answers": answers, "correct": correct, "accuracy": admin_pct(correct, answers), "sessions": int(r["sessions"] or 0) if r else 0,
            "learners": int(r["learners"] or 0) if r else 0, "periodAnswers": p_answers, "periodCorrect": p_correct, "periodAccuracy": admin_pct(p_correct, p_answers),
            "share": int(answers * 100 / total_lang_answers + 0.5) if total_lang_answers > 0 else 0,
            "users": int(u["n"] or 0) if u else 0, "scores": int(s["n"] or 0) if s else 0,
            "avgScore": int(float(s["avg_score"] or 0) + 0.5) if s else 0, "maxScore": int(s["max_score"] or 0) if s else 0,
        })

    by_mode = {r["mode"]: r for r in all_rows(conn, "SELECT mode, COALESCE(SUM(answers), 0) AS answers, COALESCE(SUM(correct), 0) AS correct, COALESCE(SUM(sessions), 0) AS sessions FROM sp_mode_stats GROUP BY mode")}
    play_modes = []
    for mode in MODES_ALL:
        r = by_mode.get(mode) or {}
        answers = int(r["answers"] or 0) if r else 0
        correct = int(r["correct"] or 0) if r else 0
        play_modes.append({"mode": mode, "answers": answers, "correct": correct, "accuracy": admin_pct(correct, answers), "sessions": int(r["sessions"] or 0) if r else 0})

    wrong_rows = all_rows(conn,
        "SELECT question_id, lang, SUM(attempts) AS attempts, SUM(correct_count) AS correct, SUM(wrong_count) AS wrong, SUM(mastered) AS mastered, COUNT(DISTINCT user_id) AS learners "
        "FROM sp_progress GROUP BY question_id, lang HAVING SUM(wrong_count) > 0 ORDER BY wrong DESC, attempts DESC, question_id ASC LIMIT 10")
    stuck_rows = all_rows(conn,
        "SELECT question_id, lang, SUM(attempts) AS attempts, SUM(correct_count) AS correct, SUM(wrong_count) AS wrong, SUM(mastered) AS mastered, COUNT(DISTINCT user_id) AS learners "
        "FROM sp_progress GROUP BY question_id, lang HAVING SUM(attempts) >= 2 AND SUM(wrong_count) > 0 AND SUM(mastered) = 0 "
        "AND (CAST(SUM(correct_count) AS REAL) / SUM(attempts)) < 0.6 ORDER BY (CAST(SUM(correct_count) AS REAL) / SUM(attempts)) ASC, SUM(attempts) DESC LIMIT 5")

    return {
        "ok": True, "generatedAt": utc_now(), "days": days,
        "summary": {
            "users": users_total, "usersToday": users_today, "users7d": users_7d,
            "answersToday": answers_today, "answers7d": answers_7d, "answersTotal": answers_total, "correctTotal": correct_total,
            "accuracy": admin_pct(correct_total, answers_total),
            "openSuggestions": open_suggestions, "suggestionsTotal": suggestions_total, "bank": bank,
            "scoresTotal": scores_total, "scoresToday": scores_today,
        },
        "daily": daily, "languages": languages, "playModes": play_modes,
        "wrongTop": [_map_wrong_row(r) for r in wrong_rows],
        "stuck": [_map_wrong_row(r) for r in stuck_rows],
    }


def _like_escape(q: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", q)


def admin_users_payload(conn, q: str = "", limit: int = 100) -> dict:
    params = []
    total_sql = "SELECT COUNT(*) AS n FROM sp_users"
    if q:
        total_sql += " WHERE nickname LIKE ? ESCAPE '\\'"
        params.append("%" + _like_escape(q) + "%")
    total = _admin_scalar(conn, total_sql, tuple(params))
    rows = all_rows(conn,
        "SELECT u.id, u.nickname, u.lang, u.created_at, u.last_login_at, "
        "COALESCE((SELECT SUM(m.answers) FROM sp_mode_stats m WHERE m.user_id = u.id), 0) AS answers, "
        "COALESCE((SELECT SUM(m.correct) FROM sp_mode_stats m WHERE m.user_id = u.id), 0) AS correct, "
        "COALESCE((SELECT COUNT(*) FROM sp_progress p WHERE p.user_id = u.id AND p.mastered = 1), 0) AS mastered, "
        "COALESCE((SELECT MAX(p.last_seen_at) FROM sp_progress p WHERE p.user_id = u.id), NULL) AS last_active "
        "FROM sp_users u" + (" WHERE u.nickname LIKE ? ESCAPE '\\'" if q else "") +
        " ORDER BY COALESCE(last_active, u.last_login_at) DESC, u.id DESC LIMIT " + str(int(limit)), tuple(params))
    day_sets: dict[int, set] = {}
    ids = [int(r["id"]) for r in rows]
    if ids:
        marks = ",".join("?" for _ in ids)
        for r in all_rows(conn, f"SELECT user_id, day FROM sp_study_days WHERE user_id IN ({marks})", tuple(ids)):
            day_sets.setdefault(int(r["user_id"]), set()).add(r["day"])
    today = kst_day_key()
    users = []
    for r in rows:
        answers = int(r["answers"] or 0)
        correct = int(r["correct"] or 0)
        days = day_sets.get(int(r["id"]), set())
        users.append({
            "id": int(r["id"]), "nickname": r["nickname"], "lang": r["lang"],
            "createdAt": r["created_at"], "lastLoginAt": r["last_login_at"], "lastActiveAt": r["last_active"],
            "answers": answers, "correct": correct, "accuracy": admin_pct(correct, answers),
            "mastered": int(r["mastered"] or 0), "streakDays": compute_streak(days, today), "studyDays": len(days),
        })
    return {"ok": True, "query": q, "total": total, "users": users}


def admin_suggestions_payload(conn, status: str = "all") -> dict:
    status = status if status in ADMIN_STATUSES else "all"
    where_sql = "" if status == "all" else " WHERE status = ?"
    params = () if status == "all" else (status,)
    rows = all_rows(conn, "SELECT id, lang, kind, body, created_at, status FROM sp_suggestions" + where_sql + " ORDER BY created_at DESC, id DESC LIMIT 200", params)
    counts = {"all": 0, "new": 0, "reviewed": 0, "done": 0, "rejected": 0}
    for r in all_rows(conn, "SELECT status, COUNT(*) AS n FROM sp_suggestions GROUP BY status"):
        n = int(r["n"] or 0)
        if r["status"] in counts:
            counts[r["status"]] = n
        counts["all"] += n
    return {
        "ok": True, "status": status, "counts": counts,
        "suggestions": [{
            "id": int(r["id"]), "lang": r["lang"], "kind": r["kind"], "body": r["body"],
            "createdAt": r["created_at"], "status": r["status"], "statusLabel": ADMIN_STATUS_LABELS.get(r["status"], r["status"]),
        } for r in rows],
    }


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
        if path == "/api/admin/login":
            if method != "POST":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            return self._admin_login(body, client_ip, secure)
        if path == "/api/admin/logout":
            if method != "POST":
                return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
            return 200, {"ok": True, "authenticated": False, "message": "로그아웃했어요."}, {"Set-Cookie": admin_cookie("", secure, clear=True)}
        if path == "/api/admin" or path.startswith("/api/admin/"):
            return self._handle_admin(method, path, query, body, cookies, secure)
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

    # ── 관리자 (/api/admin/*) ──
    def _admin_login(self, body, client_ip, secure):
        env = self.env
        if not admin_configured(env):
            return self._err(503, "admin_not_configured", "관리자 비밀번호가 아직 설정되지 않았어요.")
        if not isinstance(body, dict):
            return self._err(400, "invalid_json", "요청 형식이 올바르지 않아요.")
        if isinstance(body.get("website"), str) and body.get("website").strip():
            return self._err(400, "spam", "요청을 처리할 수 없어요.")
        flags = db_flags(env)
        key = sha256_hex(f"{client_ip or 'local'}|spell-admin-auth-v1")[:32]
        ok_pw = False
        token = ""
        with _db_lock:
            conn = connect(self.db_path)
            try:
                recent_fail = int(one(
                    conn, "SELECT COUNT(*) AS n FROM sp_rate_events WHERE client_key = ? AND action = 'admin_login_fail' AND created_at >= ?",
                    (key, utc_iso_before(flags["admin_window"])),
                )["n"] or 0)
                if recent_fail >= flags["admin_max"]:
                    return self._err(429, "too_many_attempts", "로그인 시도가 너무 많아요. 잠시 후 다시 시도해 주세요.")
                password = body.get("password") if isinstance(body.get("password"), str) else ""
                expected = str(env_value(env, "SPELL_ADMIN_PASSWORD") or "")
                ok_pw = bool(password) and hmac.compare_digest(
                    hashlib.sha256(("spell-admin-pass:" + password).encode("utf-8")).digest(),
                    hashlib.sha256(("spell-admin-pass:" + expected).encode("utf-8")).digest(),
                )
                if not ok_pw:
                    conn.execute("DELETE FROM sp_rate_events WHERE created_at < ?", (utc_iso_before(86400),))
                    conn.execute("INSERT INTO sp_rate_events (client_key, action, created_at) VALUES (?, 'admin_login_fail', ?)", (key, utc_now()))
                    conn.commit()
                else:
                    token = create_admin_token(expected)
            finally:
                conn.close()
        if not ok_pw:
            if flags["admin_delay_ms"] > 0:
                time.sleep(flags["admin_delay_ms"] / 1000.0)
            return self._err(401, "invalid_credentials", "비밀번호가 올바르지 않아요.")
        return 200, {"ok": True, "authenticated": True, "expiresIn": ADMIN_SESSION_TTL}, {"Set-Cookie": admin_cookie(token, secure)}

    def _handle_admin(self, method, path, query, body, cookies, secure):
        env = self.env
        if not admin_configured(env):
            return self._err(503, "admin_not_configured", "관리자 비밀번호가 아직 설정되지 않았어요.")
        pw = str(env_value(env, "SPELL_ADMIN_PASSWORD") or "")
        token = (cookies or {}).get(ADMIN_COOKIE)
        if method == "GET" and path == "/api/admin/me":
            payload = verify_admin_token(pw, token)
            expires_at = None
            if payload:
                expires_at = datetime.fromtimestamp(payload["exp"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            return 200, {"ok": True, "authenticated": bool(payload), "expiresAt": expires_at}, {}
        if not verify_admin_token(pw, token):
            return self._err(401, "unauthorized", "관리자 로그인이 필요해요.")
        with _db_lock:
            conn = connect(self.db_path)
            try:
                if method == "GET" and path == "/api/admin/stats":
                    days = 30 if (q1(query, "days") or "14").strip() == "30" else 14
                    return 200, admin_stats_payload(conn, days), {}
                if method == "GET" and path == "/api/admin/users":
                    q = (q1(query, "q") or "").strip()[:40]
                    try:
                        limit = int(q1(query, "limit") or "100")
                    except ValueError:
                        limit = 100
                    limit = min(max(limit, 1), 200)
                    return 200, admin_users_payload(conn, q, limit), {}
                if method == "GET" and path == "/api/admin/suggestions":
                    return 200, admin_suggestions_payload(conn, (q1(query, "status") or "all").strip()), {}
                m = re.match(r"^/api/admin/suggestions/(\d+)/status$", path)
                if m and method == "POST":
                    if not isinstance(body, dict):
                        return self._err(400, "invalid_json", "요청 형식이 올바르지 않아요.")
                    status = body.get("status")
                    if status not in ADMIN_STATUSES:
                        return self._err(400, "validation", "상태 값이 올바르지 않아요.", {"fields": {"status": "상태 값이 올바르지 않아요."}})
                    sid = int(m.group(1))
                    row = one(conn, "SELECT id FROM sp_suggestions WHERE id = ?", (sid,))
                    if not row:
                        return self._err(404, "not_found", "제보를 찾을 수 없어요.")
                    conn.execute("UPDATE sp_suggestions SET status = ? WHERE id = ?", (status, sid))
                    conn.commit()
                    label = ADMIN_STATUS_LABELS[status]
                    return 200, {"ok": True, "id": sid, "status": status, "label": label, "message": f"제보 #{sid} 상태를 '{label}'(으)로 바꿨어요."}, {}
            finally:
                conn.close()
        if path in ("/api/admin/me", "/api/admin/stats", "/api/admin/users", "/api/admin/suggestions") or path.startswith("/api/admin/suggestions/"):
            return self._err(405, "method_not_allowed", "허용되지 않는 요청 방식이에요.")
        return self._err(404, "not_found", "없는 관리자 API 주소예요.")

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
                            conn2.execute(
                                "INSERT INTO sp_daily_stats (day, lang, mode, answers, correct) VALUES (?, ?, ?, ?, ?) "
                                "ON CONFLICT(day, lang, mode) DO UPDATE SET answers = answers + excluded.answers, correct = correct + excluded.correct",
                                (today, lang, mode, g["answers"], g["correct"]),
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
            if clean in ("/admin", "/admin/"):
                clean = "/admin.html"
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
