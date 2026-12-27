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
    print(f"\n[test_api] {passes} passed, {len(fails)} failed")
    if fails:
        print("FAILED:", fails[:30])
        sys.exit(1)
