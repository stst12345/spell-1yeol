#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""spell.1yeol.com — API 계약 테스트 (local_server.py · SQLite · HTTP 실요청).

실행: python3 tests/test_api.py
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import sqlite3
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import local_server as LS  # noqa: E402

passes = 0
fails: list[str] = []


def check(name, cond, detail=""):
    global passes
    if cond:
        passes += 1
    else:
        fails.append(name)
        print(f"  FAIL {name}" + (f" — {detail}" if detail else ""))


def eq(name, got, want):
    check(name, got == want, f"got={got!r} want={want!r}")


class Client:
    def __init__(self, base, ip="1.2.3.4"):
        self.base = base
        self.cookie = ""
        self.ip = ip

    def req(self, method, path, body=None, raw=None, headers=None, ip=None):
        data = None
        hdrs = {"Accept": "application/json", "CF-Connecting-IP": ip or self.ip}
        if raw is not None:
            data = raw
            hdrs["Content-Type"] = "application/json"
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if self.cookie:
            hdrs["Cookie"] = self.cookie
        if headers:
            hdrs.update(headers)
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(r, timeout=15) as resp:
                status, rh, raw_body = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, rh, raw_body = e.code, e.headers, e.read()
        sc = rh.get("Set-Cookie")
        if sc:
            pair = sc.split(";", 1)[0].strip()
            if pair.endswith("="):
                self.cookie = ""
            else:
                self.cookie = pair
        ctype = rh.get("Content-Type", "")
        if "json" in ctype:
            return status, json.loads(raw_body.decode("utf-8")), rh
        return status, raw_body, rh

    def get(self, path, **kw):
        return self.req("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.req("POST", path, body=body, **kw)


def start(env=None, db=None):
    db = db or (pathlib.Path(tempfile.mkdtemp()) / "test.db")
    httpd, port = LS.create_server(0, db, env=env)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{port}", db


def row_count(db, table, where="", params=()):
    conn = sqlite3.connect(str(db))
    try:
        q = f"SELECT COUNT(*) FROM {table}" + (" WHERE " + where if where else "")
        return conn.execute(q, params).fetchone()[0]
    finally:
        conn.close()


def query(db, sql, params=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def test_basic(httpd, base, db):
    c = Client(base, "10.0.0.1")
    st, d, _ = c.get("/api/health")
    eq("health status", st, 200)
    eq("health ok", d["ok"], True)
    eq("health db", d["db"], "ok")

    st, d, _ = c.get("/api/config")
    eq("config status", st, 200)
    eq("config languages", d["languages"], ["ko", "en", "ko-learn"])
    eq("config counts", d["questionCounts"], {"ko": 115, "en": 115, "ko-learn": 60})
    eq("config adsense enabled", d["adsense"]["enabled"], True)
    eq("config adsense slots keys", sorted(d["adsense"]["slots"].keys()), ["bottom", "mid", "top"])
    eq("config adsense slots ids", d["adsense"]["slots"], {"top": "2917016641", "mid": "8907709921", "bottom": "7935565724"})
    eq("config adsense client", d["adsense"]["client"], "ca-pub-3132562341790872")
    eq("config modes", d["modes"], ["speed", "survival"])
    eq("config dailyGoal", d["dailyGoal"], 10)
    check("config no session secret", "SP_SESSION_SECRET" not in json.dumps(d))

    st, d, _ = c.get("/api/auth/me")
    eq("me unauth status 200", st, 200)
    eq("me unauth authenticated false", d["authenticated"], False)

    st, d, _ = c.get("/api/nope")
    eq("unknown api 404", st, 404)
    st, d, _ = c.get("/api/scores")
    eq("GET scores 405", st, 405)
    st, d, _ = c.post("/api/health", {})
    eq("POST health 405", st, 405)
    st, d, rh = c.req("OPTIONS", "/api/scores")
    eq("OPTIONS 204", st, 204)

    # 정적 파일
    st, body, rh = c.get("/")
    eq("static / 200", st, 200)
    check("static / html ko", "맞춤법 맞추기".encode("utf-8") in body)
    st, body, rh = c.get("/en/")
    eq("static /en/ 200", st, 200)
    check("static /en/ html lang en", b'<html lang="en">' in body and b"English Spelling Quiz" in body)
    st, body, rh = c.get("/ko-learn/")
    eq("static /ko-learn/ 200", st, 200)
    check("static /ko-learn/ content", "annyeonghaseyo".encode("utf-8") in body and b"Korean vocabulary test for beginners" in body)
    for path in ("/privacy", "/robots.txt", "/sitemap.xml", "/og-image.png", "/ads.txt", "/style.css", "/app.js",
                 "/i18n.js", "/questions.ko.js", "/questions.en.js", "/questions.ko-learn.js"):
        st, body, rh = c.get(path)
        eq(f"static {path} 200", st, 200)
    st, body, rh = c.get("/privacy")
    check("privacy content", "개인정보처리방침".encode("utf-8") in body)


def test_scores_and_leaderboard(httpd, base, db):
    c = Client(base, "10.0.0.2")
    # 빈 리더보드
    st, d, _ = c.get("/api/leaderboard?mode=speed&lang=ko")
    eq("lb empty status", st, 200)
    eq("lb empty entries", d["entries"], [])
    eq("lb empty count", d["count"], 0)
    st, d, _ = c.get("/api/leaderboard?lang=ko")
    eq("lb default mode status", st, 200)
    eq("lb default mode is speed", d["mode"], "speed")
    for q, name in (("?mode=review&lang=ko", "mode review invalid"), ("?mode=speed&lang=fr", "lang invalid"),
                    ("?mode=speed&lang=ko&period=week", "period invalid")):
        st, d, _ = c.get("/api/leaderboard" + q)
        eq(f"lb validation {name}", st, 400)

    # 점수 검증 실패 케이스
    bad_cases = [
        ({"mode": "review", "lang": "ko", "score": 100, "correct": 1, "streak": 1}, "mode"),
        ({"mode": "speed", "lang": "jp", "score": 100, "correct": 1, "streak": 1}, "lang"),
        ({"mode": "speed", "lang": "ko", "score": "100", "correct": 1, "streak": 1}, "score"),
        ({"mode": "speed", "lang": "ko", "score": 100.5, "correct": 1, "streak": 1}, "score"),
        ({"mode": "speed", "lang": "ko", "score": 99, "correct": 1, "streak": 1}, "score"),
        ({"mode": "speed", "lang": "ko", "score": 201, "correct": 1, "streak": 1}, "score"),
        ({"mode": "speed", "lang": "ko", "score": 1500, "correct": 11, "streak": 10}, "correct"),
        ({"mode": "speed", "lang": "ko", "score": 500, "correct": 5, "streak": 6}, "streak"),
        ({"mode": "speed", "lang": "ko", "score": 500, "correct": 5, "streak": 0}, "streak"),
        ({"mode": "speed", "lang": "ko", "score": 100, "correct": 0, "streak": 0}, "score"),
        ({"mode": "survival", "lang": "ko", "score": 500, "correct": 5, "streak": 4}, "streak"),
        ({"mode": "survival", "lang": "ko", "score": 1600, "correct": 10, "streak": 10}, "score"),
        ({"mode": "survival", "lang": "ko", "score": 50, "correct": 1, "streak": 1}, "score"),
        ({"mode": "survival", "lang": "ko-learn", "score": 100, "correct": 61, "streak": 61}, "correct"),
        ({"mode": "speed", "lang": "ko", "score": True, "correct": 1, "streak": 1}, "score"),
    ]
    for body, field in bad_cases:
        st, d, _ = c.post("/api/scores", body)
        eq(f"score invalid {field} {body.get('score')}/{body.get('correct')}", st, 400)
        check(f"score invalid fields {field}", "fields" in d and field in d["fields"])

    # honeypot
    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 100, "correct": 1, "streak": 1, "website": "http://spam"})
    eq("score honeypot 400", st, 400)
    eq("score honeypot error", d["error"], "spam")

    # 최소 정답(0) 은 저장되지만 랭킹 미등재
    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 0, "correct": 0, "streak": 0, "nickname": "영점"})
    eq("score zero correct 201", st, 201)
    eq("score zero not registered", d["registered"], False)
    eq("score zero reason", d.get("reason"), "not_eligible")

    # 닉네임 검증
    nick_bad = [("가", "length"), ("가나다라마바사아자차카타파하가", "length"),
                ("abc.com", "link"), ("http://a", "link"), ("01012345678", "contact"), ("010-123-4567", "contact"),
                ("me@x.com", "contact"), ("bad😀", "chars"), ("병신123", "profanity"), ("fuckyou", "profanity")]
    for nick, reason in nick_bad:
        st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 100, "correct": 1, "streak": 1, "nickname": nick}, ip="10.0.0.99")
        eq(f"nickname invalid {nick!r} 400", st, 400)
        eq(f"nickname invalid {nick!r} reason", d.get("reason"), reason)

    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 100, "correct": 1, "streak": 1, "nickname": "   "}, ip="10.0.0.98")
    eq("blank nickname stored anonymously", (st, d["registered"], d["nickname"]), (201, False, None))

    # 정상 등록 + 랭킹 순서/언어 분리
    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 1800, "correct": 10, "streak": 10, "nickname": "맞춤법왕"}, ip="10.0.1.1")
    eq("score 1 status", st, 201)
    eq("score 1 registered", d["registered"], True)
    eq("score 1 rank", d["rank"], 1)
    eq("score 1 in_top10", d["in_top10"], True)
    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 1500, "correct": 8, "streak": 5, "nickname": "학생"}, ip="10.0.1.2")
    eq("score 2 rank", d["rank"], 2)
    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 1800, "correct": 10, "streak": 10, "nickname": "동점자"}, ip="10.0.1.3")
    eq("score tie rank", d["rank"], 1)
    eq("score tie in_top10", d["in_top10"], True)

    st, d, _ = c.get("/api/leaderboard?mode=speed&lang=ko&period=all")
    eq("lb ko speed count", d["count"], 3)
    eq("lb ko speed top", d["entries"][0]["score"], 1800)
    eq("lb ko speed order", [e["nickname"] for e in d["entries"]], ["맞춤법왕", "동점자", "학생"])
    eq("lb ko speed ranks", [e["rank"] for e in d["entries"]], [1, 1, 3])
    eq("lb ko speed entry fields", sorted(d["entries"][0].keys()), ["correct", "created_at", "nickname", "rank", "score", "streak"])

    # 언어·모드 분리
    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "en", "score": 1600, "correct": 9, "streak": 7, "nickname": "Speller"}, ip="10.0.1.4")
    eq("score en registered", d["registered"], True)
    st, d, _ = c.post("/api/scores", {"mode": "survival", "lang": "ko", "score": 1550, "correct": 10, "streak": 10, "nickname": "서바이벌왕"}, ip="10.0.1.5")
    eq("score survival registered", d["registered"], True)
    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko-learn", "score": 900, "correct": 5, "streak": 3, "nickname": "HanLearner"}, ip="10.0.1.6")
    eq("score ko-learn registered", d["registered"], True)

    st, d, _ = c.get("/api/leaderboard?mode=speed&lang=ko&period=all")
    eq("lb ko speed unaffected by en", [e["nickname"] for e in d["entries"]], ["맞춤법왕", "동점자", "학생"])
    st, d, _ = c.get("/api/leaderboard?mode=speed&lang=en&period=all")
    eq("lb en speed only en", [e["nickname"] for e in d["entries"]], ["Speller"])
    st, d, _ = c.get("/api/leaderboard?mode=survival&lang=ko&period=all")
    eq("lb ko survival only survival", [e["nickname"] for e in d["entries"]], ["서바이벌왕"])
    st, d, _ = c.get("/api/leaderboard?mode=speed&lang=ko-learn&period=all")
    eq("lb ko-learn speed", [e["nickname"] for e in d["entries"]], ["HanLearner"])
    # today == all (방금 등록)
    st, d, _ = c.get("/api/leaderboard?mode=speed&lang=ko&period=today")
    eq("lb today same count", d["count"], 3)

    # 익명(닉네임 없음)은 저장되지만 랭킹에 안 뜸
    st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 1900, "correct": 10, "streak": 10}, ip="10.0.1.7")
    eq("anonymous 201", st, 201)
    eq("anonymous not registered", d["registered"], False)
    eq("anonymous stored", row_count(db, "sp_scores", "nickname IS NULL"), 3)
    st, d, _ = c.get("/api/leaderboard?mode=speed&lang=ko&period=all")
    check("anonymous not in leaderboard", all(e["nickname"] != None for e in d["entries"]))
    eq("lb excludes anonymous count", d["count"], 3)

    # TOP 10 제한
    for i in range(12):
        c.post("/api/scores", {"mode": "survival", "lang": "en", "score": 200 + i * 2, "correct": 2, "streak": 2, "nickname": f"Player{i:02d}"}, ip=f"10.1.0.{i + 1}")
    st, d, _ = c.get("/api/leaderboard?mode=survival&lang=en&period=all")
    eq("lb limit 10", len(d["entries"]), 10)
    eq("lb count all eligible", d["count"], 12)
    check("lb sorted desc", all(d["entries"][i]["score"] >= d["entries"][i + 1]["score"] for i in range(9)))
    eq("lb tenthScore", d["tenthScore"], d["entries"][9]["score"])
    # 11위 등재 시도 → rank 11, in_top10 False
    st, d, _ = c.post("/api/scores", {"mode": "survival", "lang": "en", "score": 200, "correct": 2, "streak": 2, "nickname": "Late"}, ip="10.1.1.1")
    eq("rank outside top10", d["rank"], 12)
    eq("rank outside in_top10 false", d["in_top10"], False)
    check("rank outside cut", d["tenthScore"] is not None)


def test_rates_and_suggestions():
    httpd, base, db = start(env={"RATE_LIMIT_PER_HOUR": "3", "SUGGEST_RATE_PER_HOUR": "2"})
    try:
        c = Client(base, "10.2.0.1")
        for i in range(3):
            st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 100 + 10 * i, "correct": 1, "streak": 1, "nickname": f"유저{i}"}, ip="10.2.0.2")
            eq(f"rate score {i} ok", st, 201)
        st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 100, "correct": 1, "streak": 1, "nickname": "유저9"}, ip="10.2.0.2")
        eq("rate score 4th 429", st, 429)
        eq("rate score error", d["error"], "rate_limited")
        st, d, _ = c.post("/api/scores", {"mode": "speed", "lang": "ko", "score": 100, "correct": 1, "streak": 1, "nickname": "다른아이피"}, ip="10.2.0.3")
        eq("rate score different ip ok", st, 201)

        # 문제 제보
        st, d, _ = c.post("/api/suggestions", {"lang": "ko", "kind": "question", "body": "‘납작’ 말고 다른 헷갈리는 단어 문제도 더 넣어 주세요!"}, ip="10.3.0.1")
        eq("suggest ok 201", st, 201)
        check("suggest id", isinstance(d.get("id"), int))
        eq("suggest row", row_count(db, "sp_suggestions", "lang = 'ko' AND kind = 'question'"), 1)
        st, d, _ = c.post("/api/suggestions", {"lang": "en", "kind": "typo", "body": "The tip for 'separate' could mention 'par' more clearly."}, ip="10.3.0.2")
        eq("suggest en typo 201", st, 201)
        st, d, _ = c.post("/api/suggestions", {"lang": "ko-learn", "kind": "idea", "body": "Please add a section about Korean numbers for beginners."}, ip="10.3.0.3")
        eq("suggest ko-learn idea 201", st, 201)
        rows = query(db, "SELECT lang, kind, body, status FROM sp_suggestions ORDER BY id")
        eq("suggest rows count", len(rows), 3)
        eq("suggest status default", rows[0]["status"], "new")

        bad = [
            ({"lang": "ko", "kind": "question", "body": "짧아요"}, "length"),
            ({"lang": "ko", "kind": "question", "body": "가" * 501}, "length"),
            ({"lang": "ko", "kind": "question", "body": "이 사이트 주소 www.spam-link.com 를 참고하세요 정말 좋아요"}, "link"),
            ({"lang": "ko", "kind": "question", "body": "여기로 연락 주세요 010-1234-5678 로 연락 바랍니다"}, "contact"),
            ({"lang": "ko", "kind": "question", "body": "이메일 test@example.com 으로 연락 주세요 부탁드립니다"}, "contact"),
            ({"lang": "ko", "kind": "question", "body": "이 문제는 정말 병신 같은 문제네요 더 넣지 마세요 정말로"}, "profanity"),
        ]
        for body, reason in bad:
            st, d, _ = c.post("/api/suggestions", body, ip="10.4.0.1")
            eq(f"suggest invalid reason {reason}", st, 400)
            eq(f"suggest invalid detail {reason}", d.get("reason"), reason)
        st, d, _ = c.post("/api/suggestions", {"lang": "fr", "kind": "idea", "body": "This is a perfectly long suggestion text."}, ip="10.4.0.2")
        eq("suggest invalid lang 400", st, 400)
        st, d, _ = c.post("/api/suggestions", {"lang": "ko", "kind": "other", "body": "This is a perfectly long suggestion text."}, ip="10.4.0.3")
        eq("suggest invalid kind 400", st, 400)
        st, d, _ = c.post("/api/suggestions", {"lang": "ko", "kind": "idea", "body": "This is a perfectly long suggestion text.", "website": "bot"}, ip="10.4.0.4")
        eq("suggest honeypot spam", d["error"], "spam")
        # rate limit 2/hour
        ip = "10.5.0.1"
        eq("suggest rate 1", c.post("/api/suggestions", {"lang": "ko", "kind": "idea", "body": "첫 번째로 긴 문제 제보 내용입니다 열 글자 넘게."}, ip=ip)[0], 201)
        eq("suggest rate 2", c.post("/api/suggestions", {"lang": "ko", "kind": "idea", "body": "두 번째로 긴 문제 제보 내용입니다 열 글자 넘게."}, ip=ip)[0], 201)
        st, d, _ = c.post("/api/suggestions", {"lang": "ko", "kind": "idea", "body": "세 번째로 긴 문제 제보 내용입니다 열 글자 넘게."}, ip=ip)
        eq("suggest rate 3rd 429", st, 429)
        eq("suggest rate error", d["error"], "rate_limited")
    finally:
        httpd.shutdown()


def test_auth_and_progress():
    httpd, base, db = start()
    try:
        c = Client(base, "10.6.0.1")
        # 비로그인 progress 차단
        st, d, _ = c.get("/api/progress?lang=ko")
        eq("progress unauth 401", st, 401)
        st, d, _ = c.post("/api/progress/sync", {"lang": "ko", "answers": []})
        eq("progress sync unauth 401", st, 401)

        # 잘못된 가입 입력
        for body, reason in [
            ({"nickname": "", "pin": "1234"}, "required"),
            ({"nickname": "가", "pin": "1234"}, "length"),
            ({"nickname": "abc.com", "pin": "1234"}, "link"),
            ({"nickname": "01012345678", "pin": "1234"}, "contact"),
            ({"nickname": "병신", "pin": "1234"}, "profanity"),
            ({"nickname": "learner", "pin": "123"}, "pin"),
            ({"nickname": "learner", "pin": "abcd"}, "pin"),
            ({"nickname": "learner", "pin": 1234}, "pin"),
        ]:
            st, d, _ = c.post("/api/auth/login", body, ip="10.6.1.1")
            eq(f"login invalid {body['nickname']!r}/{body['pin']!r} 400", st, 400)
            eq(f"login invalid reason {reason}", d.get("reason"), reason)

        # 자동 가입 (신규)
        st, d, rh = c.post("/api/auth/login", {"nickname": "학습자1", "pin": "2468", "lang": "ko"}, ip="10.6.0.1")
        eq("signup status 200", st, 200)
        eq("signup authenticated", d["authenticated"], True)
        eq("signup created", d["created"], True)
        eq("signup nickname", d["user"]["nickname"], "학습자1")
        check("signup no pin in response", "2468" not in json.dumps(d) and "pin" not in d["user"])
        check("signup set-cookie", rh.get("Set-Cookie") is not None)
        check("cookie HttpOnly", "HttpOnly" in rh.get("Set-Cookie", "") and "SameSite=Lax" in rh.get("Set-Cookie", ""))
        check("cookie not Secure on http", "Secure" not in rh.get("Set-Cookie", ""))
        check("cookie has session", "sp_session=" in rh.get("Set-Cookie", ""))
        users = query(db, "SELECT * FROM sp_users WHERE nickname = '학습자1'")
        eq("user row count", len(users), 1)
        u = users[0]
        check("pin not plaintext", u["pin_hash"] != "2468" and "2468" not in u["pin_hash"])
        eq("pin hash is salted sha256", u["pin_hash"], hashlib.sha256((u["pin_salt"] + ":2468").encode()).hexdigest())
        check("pin salt length 32", len(u["pin_salt"]) == 32)
        eq("user lang stored", u["lang"], "ko")
        check("user created_at/last_login_at", bool(u["created_at"]) and bool(u["last_login_at"]))

        # 쿠키로 me
        st, d, _ = c.get("/api/auth/me")
        eq("me authed", (st, d["authenticated"], d["user"]["nickname"]), (200, True, "학습자1"))

        # 같은 닉네임 재로그인: PIN 맞으면 created false, 틀리면 401
        st, d, _ = c.post("/api/auth/login", {"nickname": "학습자1", "pin": "0000"}, ip="10.6.2.1")
        eq("wrong pin 401", st, 401)
        eq("wrong pin error", d["error"], "invalid_credentials")
        st, d, _ = c.post("/api/auth/login", {"nickname": "학습자1", "pin": "2468"}, ip="10.6.2.2")
        eq("re-login 200", st, 200)
        eq("re-login created false", d["created"], False)
        # 대소문자 구분 없는 닉네임
        st, d, _ = c.post("/api/auth/login", {"nickname": "LearnerX", "pin": "1357", "lang": "en"}, ip="10.6.2.3")
        eq("mixed signup", (st, d["created"]), (200, True))
        st, d, _ = c.post("/api/auth/login", {"nickname": "learnerx", "pin": "1357"}, ip="10.6.2.4")
        eq("case-insensitive login", (st, d["created"], d["user"]["nickname"]), (200, False, "LearnerX"))
        eq("users count", row_count(db, "sp_users"), 2)

        # 로그아웃 → 쿠키 삭제 → me false
        st, d, rh = c.post("/api/auth/logout", {})
        eq("logout 200", (st, d["authenticated"]), (200, False))
        check("logout clears cookie", "Max-Age=0" in rh.get("Set-Cookie", ""))
        st, d, _ = c.get("/api/auth/me")
        eq("me after logout false", d["authenticated"], False)

        # 다시 로그인해서 진척 sync
        st, d, _ = c.post("/api/auth/login", {"nickname": "학습자1", "pin": "2468"}, ip="10.6.2.5")
        eq("login for sync", st, 200)
        eq("fresh progress empty", c.get("/api/progress?lang=ko")[1]["summary"]["studied"], 0)

        batch = [
            {"questionId": "ko-001", "correct": False, "mode": "speed"},  # wrong
            {"questionId": "ko-002", "correct": True, "mode": "speed"},
            {"questionId": "ko-003", "correct": True, "mode": "speed"},
            {"questionId": "ko-004", "correct": True, "mode": "speed"},
            {"questionId": "ko-004", "correct": True, "mode": "speed"},  # same question twice? batch allows; count 2
        ]
        st, d, _ = c.post("/api/progress/sync", {"lang": "ko", "answers": batch})
        eq("sync 200", st, 200)
        eq("sync synced", d["synced"], 5)
        s = d["summary"]
        eq("summary studied", s["studied"], 4)
        eq("summary mastered (ko-004 two corrects)", s["mastered"], 1)
        eq("summary correct", s["correct"], 4)
        eq("summary wrong", s["wrong"], 1)
        eq("summary totalAttempts", s["totalAttempts"], 5)
        eq("summary accuracy", s["accuracy"], 80)
        eq("summary xp", s["xp"], 4 * 10 + 1 * 15)
        eq("summary level", s["level"], 1)
        eq("summary xpInto", s["xpInto"], 55)
        eq("summary todayAnswered", s["todayAnswered"], 5)
        eq("summary dailyGoal", s["dailyGoal"], 10)
        eq("summary streakDays", s["streakDays"], 1)
        eq("summary studyDays", s["studyDays"], 1)
        eq("summary totalQuestions", s["totalQuestions"], 115)
        qs = {q["questionId"]: q for q in d["questions"]}
        eq("ko-001 wrongCount", qs["ko-001"]["wrongCount"], 1)
        eq("ko-001 mastered false", qs["ko-001"]["mastered"], False)
        eq("ko-002 correctCount", qs["ko-002"]["correctCount"], 1)
        eq("ko-002 mastered false", qs["ko-002"]["mastered"], False)
        eq("ko-004 attempts", qs["ko-004"]["attempts"], 2)
        eq("ko-004 mastered true", qs["ko-004"]["mastered"], True)
        eq("sync modes count", len(d["modes"]), 1)
        eq("sync mode speed", (d["modes"][0]["mode"], d["modes"][0]["answers"], d["modes"][0]["correct"], d["modes"][0]["sessions"]), ("speed", 5, 4, 1))
        eq("sync mode accuracy", d["modes"][0]["accuracy"], 80)

        # 다른 언어는 분리
        st, d_en, _ = c.get("/api/progress?lang=en")
        eq("progress en empty", d_en["summary"]["studied"], 0)
        eq("progress en totalQuestions", d_en["summary"]["totalQuestions"], 115)
        st, d_kl, _ = c.get("/api/progress?lang=ko-learn")
        eq("progress ko-learn empty", d_kl["summary"]["studied"], 0)
        eq("progress ko-learn totalQuestions", d_kl["summary"]["totalQuestions"], 60)

        # 리뷰에서 맞히면 즉시 마스터 → 오답 목록에서 제거
        st, d, _ = c.post("/api/progress/sync", {"lang": "ko", "answers": [{"questionId": "ko-001", "correct": True, "mode": "review"}]})
        qs = {q["questionId"]: q for q in d["questions"]}
        eq("ko-001 review correct mastered", qs["ko-001"]["mastered"], True)
        eq("mastered after review", d["summary"]["mastered"], 2)
        eq("mode review stats", [m for m in d["modes"] if m["mode"] == "review"][0]["sessions"], 1)

        # 마스터된 문제도 다시 틀리면 마스터 해제
        st, d, _ = c.post("/api/progress/sync", {"lang": "ko", "answers": [{"questionId": "ko-001", "correct": False, "mode": "speed"}]})
        qs = {q["questionId"]: q for q in d["questions"]}
        eq("ko-001 mastered dropped on wrong", qs["ko-001"]["mastered"], False)
        eq("mastered after wrong", d["summary"]["mastered"], 1)

        # 2번 맞히고 오답 1번이면 (2-1>=1) 마스터
        st, d, _ = c.post("/api/progress/sync", {"lang": "ko", "answers": [
            {"questionId": "ko-010", "correct": True, "mode": "speed"},
            {"questionId": "ko-010", "correct": False, "mode": "speed"},
            {"questionId": "ko-010", "correct": True, "mode": "speed"},
        ]})
        qs = {q["questionId"]: q for q in d["questions"]}
        eq("ko-010 mastered 2 correct 1 wrong", qs["ko-010"]["mastered"], True)

        # 연속 학습일 streak 계산 (어제/그제 날짜를 DB에 직접 넣어 검증)
        from datetime import datetime, timedelta
        today = LS.kst_day_key()
        yday = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        dby = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=2)).strftime("%Y-%m-%d")
        conn = sqlite3.connect(str(db))
        uid = conn.execute("SELECT id FROM sp_users WHERE nickname = '학습자1'").fetchone()[0]
        conn.execute("INSERT OR REPLACE INTO sp_study_days (user_id, day, answers) VALUES (?, ?, ?)", (uid, yday, 3))
        conn.execute("INSERT OR REPLACE INTO sp_study_days (user_id, day, answers) VALUES (?, ?, ?)", (uid, dby, 2))
        conn.commit(); conn.close()
        st, d, _ = c.get("/api/progress?lang=ko")
        eq("streak 3 days", d["summary"]["streakDays"], 3)
        eq("studyDays 3", d["summary"]["studyDays"], 3)
        eq("todayAnswered unchanged", d["summary"]["todayAnswered"], 5 + 1 + 1 + 3)

        # sync 검증
        for body, field in [
            ({"lang": "fr", "answers": []}, "lang"),
            ({"lang": "ko"}, "answers"),
            ({"lang": "ko", "answers": "x"}, "answers"),
            ({"lang": "ko", "answers": [{"questionId": "ko-999", "correct": True, "mode": "speed"}]}, "answers"),
            ({"lang": "ko", "answers": [{"questionId": "en-001", "correct": True, "mode": "speed"}]}, "answers"),
            ({"lang": "ko", "answers": [{"questionId": "ko-001", "correct": "yes", "mode": "speed"}]}, "answers"),
            ({"lang": "ko", "answers": [{"questionId": "ko-001", "correct": True, "mode": "ranked"}]}, "answers"),
            ({"lang": "ko", "answers": [{"questionId": "ko-001", "correct": True, "mode": "speed"}] * 201}, "answers"),
        ]:
            st, d, _ = c.post("/api/progress/sync", body)
            eq(f"sync invalid {field} {str(body)[:40]}", st, 400)
        st, d, _ = c.post("/api/progress/sync", {"lang": "ko-learn", "answers": [{"questionId": "kl-050", "correct": True, "mode": "review"}]})
        eq("ko-learn sync valid kl-050", (st, d["lang"], d["summary"]["studied"], d["summary"]["mastered"]), (200, "ko-learn", 1, 1))
        st, d, _ = c.post("/api/progress/sync", {"lang": "en", "answers": [{"questionId": "kl-001", "correct": True, "mode": "speed"}]})
        eq("en sync rejects kl id", st, 400)

        # 테이블에 PIN 평문이 없는지 (전체 users)
        for u2 in query(db, "SELECT pin_hash, pin_salt FROM sp_users"):
            check("no plaintext pin in any row", "1357" not in u2["pin_hash"] and "2468" not in u2["pin_hash"])
    finally:
        httpd.shutdown()


def test_login_rate_limit():
    httpd, base, db = start(env={"LOGIN_MAX_FAILS": "3", "LOGIN_FAIL_WINDOW_SEC": "900"})
    try:
        c = Client(base, "10.7.0.1")
        ip = "10.7.1.1"
        eq("create user", c.post("/api/auth/login", {"nickname": "ratelimit", "pin": "1111"}, ip=ip)[0], 200)
        for i in range(3):
            st, d, _ = c.post("/api/auth/login", {"nickname": "ratelimit", "pin": "9999"}, ip=ip)
            eq(f"fail {i + 1} 401", st, 401)
        st, d, _ = c.post("/api/auth/login", {"nickname": "ratelimit", "pin": "1111"}, ip=ip)
        eq("4th attempt locked 429", st, 429)
        eq("locked error", d["error"], "too_many_attempts")
        st, d, _ = c.post("/api/auth/login", {"nickname": "ratelimit", "pin": "1111"}, ip="10.7.1.2")
        eq("other ip still can login", st, 200)
        eq("fail events recorded", row_count(db, "sp_rate_events", "action = 'login_fail'"), 3)
        # 성공 로그인은 fail 로그를 쌓지 않는다
        eq("no extra fail events", row_count(db, "sp_rate_events", "action = 'login_fail' AND client_key = (SELECT client_key FROM sp_rate_events WHERE action = 'login_fail' LIMIT 1)"), 3)
    finally:
        httpd.shutdown()


def test_session_tamper():
    httpd, base, db = start()
    try:
        c = Client(base, "10.8.0.1")
        st, d, rh = c.post("/api/auth/login", {"nickname": "tamper", "pin": "5555"})
        eq("tamper signup", st, 200)
        cookie = c.cookie
        # 서명 변조
        c2 = Client(base, "10.8.0.1")
        c2.cookie = cookie[:-2] + ("AA" if not cookie.endswith("AA") else "BB")
        st, d, _ = c2.get("/api/auth/me")
        eq("tampered cookie rejected", d["authenticated"], False)
        st, d, _ = c2.get("/api/progress?lang=ko")
        eq("tampered cookie progress 401", st, 401)
        # 다른 비밀키로 서명한 토큰
        tok = LS.make_session_token(1, "other-secret")
        c3 = Client(base, "10.8.0.1"); c3.cookie = "sp_session=" + tok
        eq("wrong secret rejected", c3.get("/api/auth/me")[1]["authenticated"], False)
        # 만료된 토큰
        tok_exp = LS.make_session_token(1, LS.DEFAULT_SESSION_SECRET, now_ts=1000)
        c4 = Client(base, "10.8.0.1"); c4.cookie = "sp_session=" + tok_exp
        eq("expired token rejected", c4.get("/api/auth/me")[1]["authenticated"], False)
    finally:
        httpd.shutdown()


ADMIN_PW = "spell-api-test-admin-pw"


def test_admin_auth():
    httpd, base, db = start(env={"SPELL_ADMIN_PASSWORD": ADMIN_PW, "ADMIN_FAIL_DELAY_MS": "0"})
    try:
        c = Client(base, "10.9.1.1")
        st, d, _ = c.get("/api/admin/stats")
        eq("admin stats unauth 401", st, 401)
        eq("admin stats unauth error", d["error"], "unauthorized")
        st, d, _ = c.get("/api/admin/me")
        eq("admin me unauth 200", st, 200)
        eq("admin me authenticated false", d["authenticated"], False)
        st, d, _ = c.get("/api/admin/users")
        eq("admin users unauth 401", st, 401)
        st, d, _ = c.get("/api/admin/suggestions")
        eq("admin suggestions unauth 401", st, 401)
        st, d, _ = c.post("/api/admin/suggestions/1/status", {"status": "done"})
        eq("admin suggestion status unauth 401", st, 401)

        # 틀린 비밀번호 → 401 + 실패 이벤트 기록
        st, d, _ = c.post("/api/admin/login", {"password": "wrong-password-1"})
        eq("admin login wrong 401", st, 401)
        eq("admin login wrong error", d["error"], "invalid_credentials")
        eq("admin fail event recorded", row_count(db, "sp_rate_events", "action = 'admin_login_fail'"), 1)
        st, d, _ = c.post("/api/admin/login", {})
        eq("admin login empty 401", st, 401)

        # 올바른 비밀번호 → 쿠키
        st, d, rh = c.post("/api/admin/login", {"password": ADMIN_PW}, ip="10.9.1.2")
        eq("admin login ok 200", st, 200)
        eq("admin login authenticated", d["authenticated"], True)
        eq("admin login expiresIn", d["expiresIn"], LS.ADMIN_SESSION_TTL)
        sc = rh.get("Set-Cookie") or ""
        check("admin cookie name", sc.startswith("spell_admin="), sc[:30])
        for attr in ("HttpOnly", "SameSite=Strict", "Path=/", f"Max-Age={LS.ADMIN_SESSION_TTL}"):
            check(f"admin cookie {attr}", attr in sc, sc)
        check("admin cookie no Secure on http", "Secure" not in sc, sc)
        st, d, rh2 = Client(base, "10.9.1.3").post("/api/admin/login", {"password": ADMIN_PW}, ip="10.9.1.4", headers={"X-Forwarded-Proto": "https"})
        eq("admin login https 200", st, 200)
        check("admin cookie Secure on https", "Secure" in (rh2.get("Set-Cookie") or ""), rh2.get("Set-Cookie") or "")

        # 세션으로 보호 API 접근
        st, d, _ = c.get("/api/admin/me")
        eq("admin me authenticated", d["authenticated"], True)
        check("admin me expiresAt", isinstance(d.get("expiresAt"), str) and d["expiresAt"].endswith("Z"), str(d.get("expiresAt")))
        st, d, _ = c.get("/api/admin/stats")
        eq("admin stats authed 200", st, 200)
        eq("admin stats ok", d["ok"], True)

        # 변조 쿠키 · 다른 비밀번호로 서명한 토큰 거부
        c2 = Client(base, "10.9.1.2")
        c2.cookie = c.cookie[:-2] + ("AA" if not c.cookie.endswith("AA") else "BB")
        eq("admin tampered cookie rejected", c2.get("/api/admin/stats")[0], 401)
        c3 = Client(base, "10.9.1.2")
        c3.cookie = "spell_admin=" + LS.create_admin_token("another-password-123")
        eq("admin token other password rejected", c3.get("/api/admin/stats")[0], 401)
        tok = LS.create_admin_token(ADMIN_PW)
        check("admin token verify", bool(LS.verify_admin_token(ADMIN_PW, tok)))
        check("admin token tamper fails", LS.verify_admin_token(ADMIN_PW, tok[:-2] + "aa") is None)
        check("admin token expired fails", LS.verify_admin_token(ADMIN_PW, tok, now_ms=(int(__import__('time').time()) + LS.ADMIN_SESSION_TTL + 5) * 1000) is None)

        # logout → 쿠키 삭제
        st, d, rh = c.post("/api/admin/logout", {})
        eq("admin logout 200", (st, d["authenticated"]), (200, False))
        check("admin logout clears cookie", "Max-Age=0" in (rh.get("Set-Cookie") or ""), rh.get("Set-Cookie") or "")
        eq("admin me after logout", c.get("/api/admin/me")[1]["authenticated"], False)

        # 엔드포인트 오류 처리
        c4 = Client(base, "10.9.1.5")
        c4.post("/api/admin/login", {"password": ADMIN_PW})
        eq("admin unknown route 404", c4.get("/api/admin/nope")[0], 404)
        eq("admin stats post 405", c4.post("/api/admin/stats", {})[0], 405)
        eq("admin suggestions bad status 405", c4.get("/api/admin/suggestions/1/status")[0], 405)
    finally:
        httpd.shutdown()

    # 비밀번호 미설정(또는 8자 미만) → 503
    for env in ({}, {"SPELL_ADMIN_PASSWORD": "short"}):
        httpd, base, db = start(env=env)
        try:
            c = Client(base, "10.9.2.1")
            st, d, _ = c.post("/api/admin/login", {"password": "whatever-long-pw"})
            eq(f"admin login unconfigured 503 {str(env)[:20]}", st, 503)
            eq("admin unconfigured error", d["error"], "admin_not_configured")
            eq("admin stats unconfigured 503", c.get("/api/admin/stats")[0], 503)
            eq("admin me unconfigured 503", c.get("/api/admin/me")[0], 503)
        finally:
            httpd.shutdown()


def test_admin_rate_limit():
    httpd, base, db = start(env={"SPELL_ADMIN_PASSWORD": ADMIN_PW, "ADMIN_MAX_FAILS": "3", "ADMIN_FAIL_WINDOW_SEC": "900", "ADMIN_FAIL_DELAY_MS": "0"})
    try:
        c = Client(base, "10.9.3.1")
        ip = "10.9.3.9"
        for i in range(3):
            st, d, _ = c.post("/api/admin/login", {"password": f"wrong-pass-{i}"}, ip=ip)
            eq(f"admin fail {i + 1} 401", st, 401)
        st, d, _ = c.post("/api/admin/login", {"password": ADMIN_PW}, ip=ip)
        eq("admin 4th attempt locked 429", st, 429)
        eq("admin locked error", d["error"], "too_many_attempts")
        st, d, _ = c.post("/api/admin/login", {"password": ADMIN_PW}, ip="10.9.3.10")
        eq("admin other ip can login", st, 200)
        eq("admin fail events count", row_count(db, "sp_rate_events", "action = 'admin_login_fail'"), 3)
        eq("admin fail events hashed key", row_count(db, "sp_rate_events", "action = 'admin_login_fail' AND length(client_key) = 32"), 3)
        check("admin ip not stored raw", row_count(db, "sp_rate_events", "client_key LIKE '%10.9.3.9%'") == 0)
    finally:
        httpd.shutdown()

    # 실패 지연 (ADMIN_FAIL_DELAY_MS) — 짧게 측정
    import time as _time
    httpd, base, db = start(env={"SPELL_ADMIN_PASSWORD": ADMIN_PW, "ADMIN_FAIL_DELAY_MS": "250"})
    try:
        c = Client(base, "10.9.3.2")
        t0 = _time.time()
        st, d, _ = c.post("/api/admin/login", {"password": "wrong-pass-delay"})
        elapsed = _time.time() - t0
        eq("admin delayed fail still 401", st, 401)
        check("admin fail delay >= 0.2s", elapsed >= 0.2, f"{elapsed:.3f}s")
    finally:
        httpd.shutdown()


def test_admin_stats_and_manage():
    httpd, base, db = start(env={"SPELL_ADMIN_PASSWORD": ADMIN_PW, "ADMIN_FAIL_DELAY_MS": "0"})
    try:
        # 정적 페이지 /admin
        c = Client(base, "10.9.4.0")
        st, body, rh = c.get("/admin")
        eq("admin page /admin 200", st, 200)
        html = body.decode("utf-8") if isinstance(body, bytes) else str(body)
        check("admin page noindex meta", 'name="robots" content="noindex, nofollow"' in html)
        check("admin page no adsense loader", "adsbygoogle" not in html and "pagead2.googlesyndication.com" not in html)
        check("admin page no ad slots", "data-spell-ad" not in html and "data-ad-slot" not in html)
        check("admin page scripts", "/admin.js" in html and "/admin.css" in html)
        check("admin page login form", 'id="login-form"' in html and 'id="admin-password"' in html)
        st2, body2, _ = c.get("/admin.html")
        eq("admin.html 200", st2, 200)
        check("admin.html same", (body2.decode("utf-8") if isinstance(body2, bytes) else "") == html)
        for path in ("/", "/en/", "/ko-learn/"):
            st, _, _ = c.get(path)
            eq(f"existing page still 200 {path}", st, 200)

        # 데이터 준비: 사용자 2명 · 언어 3개 · 모드 3개 · 제보 2 · 랭킹 1
        u1 = Client(base, "10.9.4.1")
        st, d, _ = u1.post("/api/auth/login", {"nickname": "통계학습자1", "pin": "1234", "lang": "ko"})
        eq("admin setup user1", st, 200)
        st, d, _ = u1.post("/api/progress/sync", {"lang": "ko", "answers": [
            {"questionId": "ko-001", "correct": False, "mode": "speed"},
            {"questionId": "ko-001", "correct": False, "mode": "speed"},
            {"questionId": "ko-002", "correct": True, "mode": "speed"},
            {"questionId": "ko-003", "correct": True, "mode": "speed"},
            {"questionId": "ko-004", "correct": True, "mode": "review"},
        ]})
        eq("admin setup sync ko", st, 200)
        st, d, _ = u1.post("/api/progress/sync", {"lang": "ko-learn", "answers": [
            {"questionId": "kl-001", "correct": True, "mode": "speed"},
        ]})
        eq("admin setup sync ko-learn", st, 200)
        u2 = Client(base, "10.9.4.2")
        st, d, _ = u2.post("/api/auth/login", {"nickname": "통계학습자2", "pin": "5678", "lang": "en"})
        eq("admin setup user2", st, 200)
        st, d, _ = u2.post("/api/progress/sync", {"lang": "en", "answers": [
            {"questionId": "en-001", "correct": False, "mode": "survival"},
            {"questionId": "en-002", "correct": True, "mode": "survival"},
            {"questionId": "en-003", "correct": True, "mode": "survival"},
        ]})
        eq("admin setup sync en", st, 200)
        sug_ids = []
        for i, kind in enumerate(("typo", "idea")):
            st, d, _ = Client(base, f"10.9.4.3{i}").post("/api/suggestions", {"lang": "ko", "kind": kind, "body": f"관리자 테스트 제보 내용입니다 {i + 1}번째"})
            eq(f"admin setup suggestion {i}", st, 201)
            sug_ids.append(d["id"])
        st, d, _ = Client(base, "10.9.4.5").post("/api/scores", {"mode": "speed", "lang": "ko", "score": 800, "correct": 4, "streak": 2, "nickname": "통계학습자1"})
        eq("admin setup score", st, 201)

        # 일별 집계 테이블에 기록 확인
        eq("sp_daily_stats rows", row_count(db, "sp_daily_stats"), 4)
        eq("sp_daily_stats ko speed", query(db, "SELECT answers, correct FROM sp_daily_stats WHERE day = ? AND lang = 'ko' AND mode = 'speed'", (LS.kst_day_key(),))[0]["answers"], 4)

        # 관리자 로그인
        adm = Client(base, "10.9.4.9")
        st, d, _ = adm.post("/api/admin/login", {"password": ADMIN_PW})
        eq("admin login for stats", st, 200)

        st, d, _ = adm.get("/api/admin/stats")
        eq("stats 200", st, 200)
        s = d["summary"]
        eq("stats users", s["users"], 2)
        eq("stats usersToday", s["usersToday"], 2)
        eq("stats users7d", s["users7d"], 2)
        eq("stats answersToday", s["answersToday"], 9)
        eq("stats answers7d", s["answers7d"], 9)
        eq("stats answersTotal", s["answersTotal"], 9)
        eq("stats correctTotal", s["correctTotal"], 6)
        eq("stats accuracy", s["accuracy"], 67)
        eq("stats openSuggestions", s["openSuggestions"], 2)
        eq("stats suggestionsTotal", s["suggestionsTotal"], 2)
        eq("stats bank", s["bank"], {"ko": 115, "en": 115, "ko-learn": 60, "total": 290})
        eq("stats scoresTotal", s["scoresTotal"], 1)
        eq("stats scoresToday", s["scoresToday"], 1)
        eq("stats generatedAt", isinstance(d["generatedAt"], str), True)

        eq("stats daily len 14", len(d["daily"]), 14)
        eq("stats days field", d["days"], 14)
        last = d["daily"][-1]
        eq("stats daily last day today", last["day"], LS.kst_day_key())
        eq("stats daily today answers", last["answers"], 9)
        eq("stats daily today correct", last["correct"], 6)
        eq("stats daily today accuracy", last["accuracy"], 67)
        eq("stats daily today newUsers", last["newUsers"], 2)
        eq("stats daily today scores", last["scores"], 1)
        eq("stats daily yesterday empty accuracy", d["daily"][-2]["accuracy"], None)
        eq("stats daily yesterday answers", d["daily"][-2]["answers"], 0)
        eq("stats daily dates ascending", [x["day"] for x in d["daily"]], sorted(x["day"] for x in d["daily"]))

        langs = {x["lang"]: x for x in d["languages"]}
        eq("stats languages keys", list(langs.keys()), ["ko", "en", "ko-learn"])
        eq("stats lang ko", (langs["ko"]["answers"], langs["ko"]["correct"], langs["ko"]["accuracy"]), (5, 3, 60))
        eq("stats lang en", (langs["en"]["answers"], langs["en"]["correct"], langs["en"]["accuracy"]), (3, 2, 67))
        eq("stats lang ko-learn", (langs["ko-learn"]["answers"], langs["ko-learn"]["correct"], langs["ko-learn"]["accuracy"]), (1, 1, 100))
        eq("stats lang ko share", langs["ko"]["share"], 56)
        eq("stats lang en share", langs["en"]["share"], 33)
        eq("stats lang ko users", langs["ko"]["users"], 1)
        eq("stats lang en users", langs["en"]["users"], 1)
        eq("stats lang ko scores", (langs["ko"]["scores"], langs["ko"]["avgScore"], langs["ko"]["maxScore"]), (1, 800, 800))
        eq("stats lang ko bankCount", langs["ko"]["bankCount"], 115)
        eq("stats lang ko-learn bankCount", langs["ko-learn"]["bankCount"], 60)
        eq("stats lang ko periodAnswers", langs["ko"]["periodAnswers"], 5)

        modes = {x["mode"]: x for x in d["playModes"]}
        eq("stats mode speed", (modes["speed"]["answers"], modes["speed"]["correct"]), (5, 3))
        eq("stats mode survival", (modes["survival"]["answers"], modes["survival"]["correct"]), (3, 2))
        eq("stats mode review", (modes["review"]["answers"], modes["review"]["correct"]), (1, 1))

        wtop = d["wrongTop"]
        check("stats wrongTop non-empty", len(wtop) >= 1)
        eq("stats wrongTop top qid", wtop[0]["questionId"], "ko-001")
        eq("stats wrongTop top", (wtop[0]["lang"], wtop[0]["attempts"], wtop[0]["wrong"], wtop[0]["correct"], wtop[0]["accuracy"], wtop[0]["learners"]), ("ko", 2, 2, 0, 0, 1))
        eq("stats wrongTop second", (wtop[1]["questionId"], wtop[1]["wrong"]), ("en-001", 1))
        check("stats wrongTop no mastered q", all(w["questionId"] not in ("ko-002", "ko-004") for w in wtop))
        stuck = d["stuck"]
        check("stats stuck has ko-001", any(x["questionId"] == "ko-001" and x["mastered"] == 0 for x in stuck))
        check("stats stuck excludes en-001 single attempt", all(x["questionId"] != "en-001" for x in stuck))

        st, d30, _ = adm.get("/api/admin/stats?days=30")
        eq("stats days 30 len", (d30["days"], len(d30["daily"])), (30, 30))
        eq("stats days 30 same total", d30["summary"]["answersTotal"], 9)
        st, d999, _ = adm.get("/api/admin/stats?days=999")
        eq("stats days invalid falls back 14", len(d999["daily"]), 14)

        # 민감 정보(PIN 해시·솔트) 미노출
        pins = query(db, "SELECT pin_hash, pin_salt FROM sp_users")
        blob = json.dumps(d, ensure_ascii=False) + json.dumps(d30, ensure_ascii=False)
        check("stats has no pin fields", "pin_hash" not in blob and "pin_salt" not in blob)
        check("stats has no pin values", all(p["pin_hash"] not in blob and p["pin_salt"] not in blob for p in pins))

        # 회원 관리
        st, du, _ = adm.get("/api/admin/users")
        eq("users 200", st, 200)
        eq("users total", du["total"], 2)
        eq("users len", len(du["users"]), 2)
        umap = {u["nickname"]: u for u in du["users"]}
        u1j = umap["통계학습자1"]
        eq("users u1 answers", u1j["answers"], 6)
        eq("users u1 correct", u1j["correct"], 4)
        eq("users u1 accuracy", u1j["accuracy"], 67)
        eq("users u1 mastered", u1j["mastered"], 1)
        eq("users u1 streakDays", u1j["streakDays"], 1)
        eq("users u1 studyDays", u1j["studyDays"], 1)
        eq("users u1 lang", u1j["lang"], "ko")
        check("users u1 lastActiveAt", isinstance(u1j["lastActiveAt"], str))
        check("users keys safe", all(k not in u1j for k in ("pin_hash", "pin_salt", "pinHash", "pinSalt")))
        ublob = json.dumps(du, ensure_ascii=False)
        check("users no pin fields", "pin_hash" not in ublob and "pin_salt" not in ublob and "pinHash" not in ublob)
        check("users no pin values", all(p["pin_hash"] not in ublob and p["pin_salt"] not in ublob for p in pins))
        eq("users u2 answers", umap["통계학습자2"]["answers"], 3)
        eq("users u2 accuracy", umap["통계학습자2"]["accuracy"], 67)
        st, dq, _ = adm.get("/api/admin/users?q=" + urllib.parse.quote("학습자2"))
        eq("users query filtered", (dq["total"], len(dq["users"]), dq["users"][0]["nickname"]), (1, 1, "통계학습자2"))
        st, dq0, _ = adm.get("/api/admin/users?q=" + urllib.parse.quote("없는닉네임"))
        eq("users query none", (dq0["total"], len(dq0["users"])), (0, 0))
        st, dl, _ = adm.get("/api/admin/users?limit=1")
        eq("users limit 1", len(dl["users"]), 1)
        st, dq3, _ = adm.get("/api/admin/users?q=" + urllib.parse.quote("%"))
        eq("users like escape literal %", (dq3["total"], len(dq3["users"])), (0, 0))

        # 제보함
        st, ds, _ = adm.get("/api/admin/suggestions")
        eq("suggestions 200", st, 200)
        eq("suggestions len", len(ds["suggestions"]), 2)
        eq("suggestions counts new", (ds["counts"]["new"], ds["counts"]["all"]), (2, 2))
        eq("suggestions newest first", ds["suggestions"][0]["id"], max(sug_ids))
        eq("suggestion statusLabel", ds["suggestions"][0]["statusLabel"], "대기")
        st, du_, _ = adm.post(f"/api/admin/suggestions/{sug_ids[0]}/status", {"status": "done"})
        eq("suggestion status done 200", (st, du_["status"], du_["label"]), (200, "done", "처리 완료"))
        st, du_, _ = adm.post(f"/api/admin/suggestions/{sug_ids[1]}/status", {"status": "rejected"})
        eq("suggestion status rejected 200", (st, du_["status"], du_["label"]), (200, "rejected", "보류"))
        st, ds2, _ = adm.get("/api/admin/suggestions")
        eq("suggestions counts after update", (ds2["counts"]["new"], ds2["counts"]["done"], ds2["counts"]["rejected"], ds2["counts"]["all"]), (0, 1, 1, 2))
        st, ds3, _ = adm.get("/api/admin/suggestions?status=done")
        eq("suggestions filter done", (len(ds3["suggestions"]), ds3["suggestions"][0]["id"]), (1, sug_ids[0]))
        st, ds4, _ = adm.get("/api/admin/suggestions?status=bogus")
        eq("suggestions invalid status => all", len(ds4["suggestions"]), 2)
        eq("suggestion db status done", query(db, "SELECT status FROM sp_suggestions WHERE id = ?", (sug_ids[0],))[0]["status"], "done")
        st, de, _ = adm.post(f"/api/admin/suggestions/{sug_ids[0]}/status", {"status": "bogus"})
        eq("suggestion invalid status 400", (st, de["error"]), (400, "validation"))
        st, de, _ = adm.post("/api/admin/suggestions/999999/status", {"status": "done"})
        eq("suggestion missing 404", (st, de["error"]), (404, "not_found"))
        st, de, _ = adm.post(f"/api/admin/suggestions/{sug_ids[0]}/status", {})
        eq("suggestion missing status 400", st, 400)
        # 제보 상태 변경 후 stats openSuggestions 반영
        st, da, _ = adm.get("/api/admin/stats")
        eq("stats openSuggestions after", da["summary"]["openSuggestions"], 0)
    finally:
        httpd.shutdown()


if __name__ == "__main__":
    httpd, base, db = start()
    try:
        test_basic(httpd, base, db)
        test_scores_and_leaderboard(httpd, base, db)
    finally:
        httpd.shutdown()
    test_rates_and_suggestions()
    test_auth_and_progress()
    test_login_rate_limit()
    test_session_tamper()
    test_admin_auth()
    test_admin_rate_limit()
    test_admin_stats_and_manage()
    print(f"\n[test_api] {passes} passed, {len(fails)} failed")
    if fails:
        print("FAILED:", fails[:30])
        sys.exit(1)
