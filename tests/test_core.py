#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""spell.1yeol.com — 문제 은행 무결성 · 정적 산출물 · 계약 패리티 테스트.

실행: python3 tests/test_core.py
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PUBLIC = ROOT / "public"

passes = 0
fails: list[str] = []


def check(name, ok, detail=""):
    global passes
    if ok:
        passes += 1
    else:
        fails.append(name)
        print(f"  FAIL {name}" + (f" — {detail}" if detail else ""))


def eq(name, got, want):
    check(name, got == want, f"got={got!r} want={want!r}")


def load(lang):
    path = DATA / ("questions_" + lang.replace("-", "_") + ".json")
    return json.loads(path.read_text(encoding="utf-8"))


KO = load("ko")
EN = load("en")
KL = load("ko-learn")


def test_bank(lang, items, count, extra=()):
    check(f"{lang} count == {count}", len(items) == count, str(len(items)))
    ids, keys, titles, pairs, sents = set(), set(), set(), set(), set()
    a0 = a1 = 0
    for it in items:
        prefix = "kl" if lang == "ko-learn" else lang
        check(f"{lang} id format {it.get('id')}", re.fullmatch(rf"{prefix}-\d{{3}}", it["id"]) is not None)
        check(f"{lang} id unique {it['id']}", it["id"] not in ids); ids.add(it["id"])
        for f in ("key", "title", "category", "sentence", "tip", "explain"):
            check(f"{lang} {it['id']} {f} non-empty", isinstance(it.get(f), str) and len(it[f].strip()) > 0)
        check(f"{lang} {it['id']} key unique", it["key"] not in keys); keys.add(it["key"])
        check(f"{lang} {it['id']} key ascii", it["key"].isascii() and it["key"].replace("-", "").isalnum())
        check(f"{lang} {it['id']} title unique", it["title"] not in titles); titles.add(it["title"])
        check(f"{lang} {it['id']} sentence one blank", it["sentence"].count("___") == 1)
        check(f"{lang} {it['id']} sentence unique", it["sentence"] not in sents); sents.add(it["sentence"])
        opts = it["options"]
        check(f"{lang} {it['id']} two distinct options", isinstance(opts, list) and len(opts) == 2 and opts[0] != opts[1] and all(isinstance(o, str) and o.strip() for o in opts))
        check(f"{lang} {it['id']} answer index", it["answer"] in (0, 1))
        pair = frozenset(opts)
        check(f"{lang} {it['id']} pair unique", pair not in pairs); pairs.add(pair)
        check(f"{lang} {it['id']} tip length", len(it["tip"]) >= 6)
        check(f"{lang} {it['id']} explain length", len(it["explain"]) >= 25)
        correct = opts[it["answer"]]
        check(f"{lang} {it['id']} answer not leaked outside blank", correct not in it["sentence"].replace("___", ""))
        if it["answer"] == 0:
            a0 += 1
        else:
            a1 += 1
        for f in extra:
            check(f"{lang} {it['id']} {f} non-empty", isinstance(it.get(f), str) and it[f].strip() != "")
        if lang == "ko-learn":
            check(f"{lang} {it['id']} romanization ascii", all(ord(c) < 128 for c in it["romanization"]))
            check(f"{lang} {it['id']} romanizationFull ascii", all(ord(c) < 128 for c in it["romanizationFull"]))
            check(f"{lang} {it['id']} meaning english-ish", any("a" <= c.lower() <= "z" for c in it["meaning"]))
            check(f"{lang} {it['id']} translation english-ish", any("a" <= c.lower() <= "z" for c in it["translation"]))
    check(f"{lang} answer balance {a0}/{a1}", abs(a0 - a1) <= 1 and a0 + a1 == count, f"{a0}/{a1}")


def test_banks():
    test_bank("ko", KO, 115)
    test_bank("en", EN, 115)
    test_bank("ko-learn", KL, 60, extra=("romanization", "meaning", "romanizationFull", "translation"))

    # 대표 문항 존재 확인
    ko_titles = " ".join(it["title"] for it in KO)
    for need in ["되 vs 돼", "안 vs 않", "웬 vs 왠", "어떡해 vs 어떻게", "며칠 vs 몇일", "결제 vs 결재", "맞혔다 vs 맞췄다",
                 "가르친다 vs 가리킨다", "늘였다 vs 늘렸다", "오랜만 vs 오랫만", "치렀다 vs 치뤘다",
                 "로서 vs 로써", "일절 vs 일체", "지양 vs 지향", "깨끗이 vs 깨끗히", "일찍이 vs 일찌기",
                 "곰곰이 vs 곰곰히", "반드시 vs 반듯이", "떡볶이 vs 떡복이", "찌개 vs 찌게", "돼지고기 vs 되지고기",
                 "깎는다 vs 깍는다", "헷갈린다 vs 핵갈린다", "개구쟁이 vs 개구장이", "멋쟁이 vs 멋장이", "짭짤 vs 짭잘",
                 "납작 vs 납짝", "설렘 vs 설레임", "금세 vs 금새", "우레 vs 우뢰", "희한 vs 희안", "무난 vs 문안",
                 "붙였다 vs 부쳤다"]:
        check(f"ko bank includes {need}", need in ko_titles)
    # 옵션 쌍 일부 확인
    def pair_of(title):
        for it in KO:
            if it["title"] == title:
                return it["options"][it["answer"]], it["options"][1 - it["answer"]]
        return None
    eq("ko 되/돼", pair_of("되 vs 돼"), ("돼", "되"))
    eq("ko 며칠/몇일", pair_of("며칠 vs 몇일"), ("며칠", "몇일"))
    eq("ko 어떡해/어떻게", pair_of("어떡해 vs 어떻게"), ("어떡해", "어떻게"))
    eq("ko 결제/결재", pair_of("결제 vs 결재"), ("결제", "결재"))

    en_titles = " ".join(it["title"] for it in EN)
    for need in ["definitely vs definately", "separate vs seperate", "receive vs recieve", "necessary vs neccessary",
                 "accommodate vs accomodate", "embarrass vs embarass", "occurrence vs occurence", "affect vs effect",
                 "their vs there", "lose vs loose", "its vs it's", "complement vs compliment",
                 "stationery vs stationary",
                 "principal vs principle", "than vs then", "whose vs who's", "you're vs your", "breath vs breathe"]:
        check(f"en bank includes {need}", need in en_titles)
    # 영어 오답(비표준 철자)이 정답으로 표시되지 않았는지 대표 확인
    def en_answer(title):
        for it in EN:
            if it["title"] == title:
                return it["options"][it["answer"]]
        return None
    eq("en definitely answer", en_answer("definitely vs definately"), "definitely")
    eq("en receive answer", en_answer("receive vs recieve"), "receive")
    eq("en affect answer", en_answer("affect vs effect"), "affect")
    eq("en its answer", en_answer("its vs it's"), "its")

    kl_titles = " ".join(it["title"] for it in KL)
    for need in ["안녕하세요", "감사합니다", "고맙습니다", "죄송합니다", "주세요", "먹어요", "있어요", "없어요",
                 "했어요", "앉으세요", "매워요", "배고파요", "not 은", "not 를", "할 수", "떡볶이", "닭갈비"]:
        check(f"ko-learn covers {need}", need in kl_titles)
    kl_by_key = {it["key"]: it for it in KL}
    check("ko-learn romanization annyeonghaseyo", kl_by_key["annyeonghaseyo"]["romanization"] == "annyeonghaseyo")
    check("ko-learn meaning annyeonghaseyo", "Hello" in kl_by_key["annyeonghaseyo"]["meaning"])
    check("ko-learn 감사합니다 answer", kl_by_key["gamsahamnida"]["options"][kl_by_key["gamsahamnida"]["answer"]] == "감사합니다")

    # JS 은행 파일과 JSON 일치
    for lang, items in (("ko", KO), ("en", EN), ("ko-learn", KL)):
        js = (PUBLIC / f"questions.{lang}.js").read_text(encoding="utf-8")
        check(f"questions.{lang}.js global", js.startswith("window.SPELL_QUESTIONS = "))
        body = js[len("window.SPELL_QUESTIONS = "):].rstrip().rstrip(";")
        obj = json.loads(body)
        eq(f"questions.{lang}.js count", obj["count"], len(items))
        eq(f"questions.{lang}.js items", obj["items"], items)


def ld_graph(html):
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert m, "no JSON-LD"
    return json.loads(m.group(1))["@graph"]


def test_pages():
    pages = {
        "ko": (PUBLIC / "index.html", 'lang="ko"', 115),
        "en": (PUBLIC / "en" / "index.html", 'lang="en"', 115),
        "ko-learn": (PUBLIC / "ko-learn" / "index.html", 'lang="en"', 60),
    }
    for lang, (path, lang_attr, n) in pages.items():
        check(f"{lang} page exists", path.exists())
        html = path.read_text(encoding="utf-8")
        check(f"{lang} html lang", lang_attr in html)
        check(f"{lang} canonical", f'<link rel="canonical" href="https://spell.1yeol.com/{"" if lang == "ko" else lang + "/"}"' in html)
        check(f"{lang} meta description", re.search(r'<meta name="description" content="[^"]{60,}"', html) is not None)
        check(f"{lang} og:title", re.search(r'<meta property="og:title" content="[^"]{10,}"', html) is not None)
        check(f"{lang} og:image", 'content="https://spell.1yeol.com/og-image.png"' in html)
        check(f"{lang} adsense meta", 'name="google-adsense-account" content="ca-pub-3132562341790872"' in html)
        for hl in ('hreflang="ko"', 'hreflang="en"', 'hreflang="x-default"'):
            check(f"{lang} hreflang {hl}", hl in html)
        check(f"{lang} adsense loader present", 'pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-3132562341790872' in html and html.count('pagead2.googlesyndication.com') == 1)
        eq(f"{lang} ad slots count", html.count("data-spell-ad=\""), 3)
        check(f"{lang} top/mid/bottom slots", all(f'data-spell-ad="{u}"' in html for u in ("top", "mid", "bottom")))
        eq(f"{lang} adsbygoogle ins count", html.count('class="adsbygoogle"'), 3)
        check(f"{lang} ad slot IDs filled", all(f'data-ad-slot="{sid}"' in html for sid in ("2917016641", "8907709921", "7935565724")) and 'data-ad-slot=""' not in html)
        check(f"{lang} mid in-article markup", 'data-ad-layout="in-article"' in html and 'data-ad-format="fluid"' in html)
        eq(f"{lang} dict items", html.count('<details class="dict-item"'), n)
        check(f"{lang} lang switch", 'data-lang="ko"' in html and 'data-lang="en"' in html and 'data-lang="ko-learn"' in html)
        check(f"{lang} app/i18n/questions scripts", "/app.js" in html and "/i18n.js" in html and f"/questions.{lang}.js" in html)
        graph = ld_graph(html)
        types = [g.get("@type") for g in graph]
        check(f"{lang} JSON-LD FAQPage", "FAQPage" in types)
        check(f"{lang} JSON-LD Quiz", "Quiz" in types)
        check(f"{lang} JSON-LD WebApplication", "WebApplication" in types)
        quiz = [g for g in graph if g.get("@type") == "Quiz"][0]
        eq(f"{lang} JSON-LD numberOfQuestions", quiz["numberOfQuestions"], n)
        faq = [g for g in graph if g.get("@type") == "FAQPage"][0]
        check(f"{lang} FAQ has >=5 questions", len(faq["mainEntity"]) >= 5)
        check(f"{lang} footer hub link", "https://hub.1yeol.com/" in html)
        check(f"{lang} footer text link", "https://text.1yeol.com/" in html)
        check(f"{lang} privacy link", 'href="/privacy"' in html or 'href="/privacy"' in html)
        check(f"{lang} auth button", 'id="auth-btn"' in html and 'id="auth-modal"' in html and 'id="dash-modal"' in html)
        check(f"{lang} suggest form", 'id="suggest-form"' in html)
        check(f"{lang} goal/streak/xp", all(x in html for x in ('id="goal-progress"', 'id="streak-value"', 'id="level-value"')))
        check(f"{lang} tts buttons", 'id="btn-speak-prompt"' in html and 'id="btn-speak-answer"' in html)
        check(f"{lang} review badge", 'id="home-review-pill"' in html and 'id="review-badge"' in html)

    ko_html = (PUBLIC / "index.html").read_text(encoding="utf-8")
    for term in ("되 돼 차이", "며칠 몇일", "어떡해 어떻게", "헷갈리는 맞춤법 115선"):
        check(f"ko SEO term {term}", term in ko_html)
    check("ko dict anchor doe", 'id="dict-doe-vs-dwae"' in ko_html)
    eq("ko dict count via data-id", len(re.findall(r'data-id="ko-\d{3}"', ko_html)), 115)

    en_html = (PUBLIC / "en" / "index.html").read_text(encoding="utf-8")
    for term in ("English Spelling Quiz", "Commonly Confused", "receive vs recieve", "definitely vs definately"):
        check(f"en content {term}", term in en_html)
    eq("en dict count via data-id", len(re.findall(r'data-id="en-\d{3}"', en_html)), 115)

    kl_html = (PUBLIC / "ko-learn" / "index.html").read_text(encoding="utf-8")
    low = kl_html.lower()
    for term in ("korean spelling quiz", "learn korean quiz", "korean vocabulary test for beginners"):
        check(f"ko-learn SEO keyword {term}", term in low)
    for term in ("romanization", "translation", "annyeonghaseyo", "gamsahamnida"):
        check(f"ko-learn content {term}", term in kl_html)
    eq("ko-learn dict count via data-id", len(re.findall(r'data-id="kl-\d{3}"', kl_html)), 60)
    check("ko-learn dict romanization shown", 'class="dict-sub"' in kl_html)

    # dict 검색 데이터(제목+보기+팁)가 들어 있다
    check("ko dict data-search has 되 돼", 'data-search="되 vs 돼' in ko_html)
    check("en dict data-search has receive", 'data-search="receive vs recieve' in en_html)


def test_static_assets():
    sm = (PUBLIC / "sitemap.xml").read_text(encoding="utf-8")
    root = ET.fromstring(sm)
    locs = [el.text for el in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    for path in ("https://spell.1yeol.com/", "https://spell.1yeol.com/en/", "https://spell.1yeol.com/ko-learn/", "https://spell.1yeol.com/privacy"):
        check(f"sitemap has {path}", path in locs)
    eq("sitemap url count", len(locs), 4)
    check("sitemap hreflang alternates", sm.count('hreflang="ko"') == 3 and sm.count('hreflang="en"') == 3)

    robots = (PUBLIC / "robots.txt").read_text(encoding="utf-8")
    check("robots sitemap", "Sitemap: https://spell.1yeol.com/sitemap.xml" in robots)
    check("robots disallow api", "Disallow: /api/" in robots)
    eq("ads.txt", (PUBLIC / "ads.txt").read_text(encoding="utf-8").strip(), "google.com, pub-3132562341790872, DIRECT, f08c47fec0942fa0")
    headers = (PUBLIC / "_headers").read_text(encoding="utf-8")
    check("_headers security", "X-Content-Type-Options: nosniff" in headers and "/api/*" in headers)
    privacy = (PUBLIC / "privacy.html").read_text(encoding="utf-8")
    for term in ("개인정보처리방침", "SHA-256", "Cloudflare", "AdSense", "Privacy Policy"):
        check(f"privacy has {term}", term in privacy)
    check("og-image exists", (PUBLIC / "og-image.png").exists())
    try:
        from PIL import Image
        img = Image.open(PUBLIC / "og-image.png")
        eq("og-image size", img.size, (1200, 630))
    except Exception as err:  # pragma: no cover
        check("og-image readable", False, str(err))
    check("favicon exists", (PUBLIC / "favicon.svg").exists())
    check("404 page exists", (PUBLIC / "404.html").exists())

    css = (PUBLIC / "style.css").read_text(encoding="utf-8")
    check("css hides ads during game", 'body[data-screen="game"] .ad-wrap { display: none !important; }' in css)
    check("css reserves ad heights", ".ad-top { min-height:" in css and ".ad-mid { min-height:" in css and ".ad-bottom { min-height:" in css)
    check("css hides tts when unsupported", "body.no-tts .speak-btn { display: none !important; }" in css)
    check("css keeps options away from ads (screen rules)", 'body:not([data-screen="home"]) #info-sections { display: none; }' in css)

    app = (PUBLIC / "app.js").read_text(encoding="utf-8")
    for term in ("speechSynthesis", "adsbygoogle", "sp_progress", "progress/sync", "auth/login", "auth/logout", "auth/me",
                 "suggestions", "ko-learn", "TTS_LANG", "computeMastered", "wrongIds", "drawResultCard", "todo"):
        if term == "todo":
            check("app.js has no TODO marker", "TODO" not in app)
            continue
        if term == "sp_progress":
            check("app.js references progress endpoints", "/api/progress" in app)
            continue
        check(f"app.js mentions {term}", term in app)
    check("app.js ADSENSE enabled with slots", "enabled: true" in app and "ca-pub-3132562341790872" in app and all(s in app for s in ("2917016641", "8907709921", "7935565724")))
    check("css ads-enabled rules", "body.ads-enabled .ad-wrap" in css and 'body.ads-enabled .ad-wrap:has(ins.adsbygoogle[data-ad-status="unfilled"]) { display: none; }' in css)

    i18n_js = (PUBLIC / "i18n.js").read_text(encoding="utf-8")
    obj = json.loads(i18n_js[len("window.SPELL_I18N = "):].rstrip().rstrip(";"))
    eq("i18n languages", sorted(obj.keys()), ["en", "ko", "ko-learn"])
    ko_keys = set(obj["ko"].keys())
    eq("i18n en key parity", set(obj["en"].keys()), ko_keys)
    eq("i18n ko-learn key parity", set(obj["ko-learn"].keys()), ko_keys)
    for k, v in obj["ko"].items():
        check(f"i18n {k} non-empty all langs", all(isinstance(obj[l][k], str) and obj[l][k].strip() for l in ("ko", "en", "ko-learn")))
    # 모든 [[T:key]] 자리표시자가 i18n 에 존재
    tpl = (ROOT / "tools" / "index.template.html").read_text(encoding="utf-8")
    for key in set(re.findall(r"\[\[T:(\w+)\]\]", tpl)):
        check(f"template i18n key {key}", key in ko_keys)


def test_backend_contracts():
    mig = (ROOT / "migrations" / "0001_init.sql").read_text(encoding="utf-8")
    for table in ("sp_scores", "sp_rate_events", "sp_suggestions", "sp_users", "sp_progress", "sp_mode_stats", "sp_study_days"):
        check(f"migration table {table}", f"CREATE TABLE IF NOT EXISTS {table}" in mig)
    check("migration lang includes ko-learn", "'ko-learn'" in mig)
    check("migration users pin hash/salt", "pin_hash TEXT NOT NULL" in mig and "pin_salt TEXT NOT NULL" in mig)
    check("migration users nickname unique", "nickname TEXT NOT NULL COLLATE NOCASE UNIQUE" in mig)
    check("migration progress pk", "PRIMARY KEY (user_id, question_id)" in mig)
    check("migration no pin plaintext column", "pin TEXT" not in mig)
    check("migration suggestions fields", "kind TEXT NOT NULL" in mig and "status TEXT NOT NULL DEFAULT 'new'" in mig)

    wr = (ROOT / "wrangler.toml").read_text(encoding="utf-8")
    check("wrangler shared db", "database_name = \"kw-analyzer-db\"" in wr and "8a6e999e-562d-4610-a96b-cf30a855a3e4" in wr)
    check("wrangler output public", 'pages_build_output_dir = "public"' in wr)

    js = (ROOT / "functions" / "api" / "[[path]].js").read_text(encoding="utf-8")
    for term in ("/api/health", "/api/config", "/api/leaderboard", "/api/scores", "/api/suggestions", "/api/auth/login",
                 "/api/auth/logout", "/api/auth/me", "/api/progress/sync", "/api/progress", "sp_users", "sp_progress",
                 "sp_study_days", "sp_mode_stats", "sp_suggestions", "sp_scores", "SP_SESSION_SECRET",
                 "crypto.subtle", "HMAC", "HttpOnly", "SameSite=Lax", "ko-learn", "too_many_attempts",
                 "invalid_credentials", "not_eligible", "rate_limited", "pin_hash", "pin_salt", "computeMastered",
                 "progressPayload", "leaderboardPayload"):
        check(f"functions JS mentions {term}", term in js)
    check("functions JS does not store plaintext pin", "pin_hash: pin" not in js)
    check("functions JS session cookie HttpOnly", "HttpOnly" in js)

    py = (ROOT / "local_server.py").read_text(encoding="utf-8")
    for term in ("SP_SESSION_SECRET", "hmac", "hashlib.sha256", "pin_hash", "sp_suggestions", "sp_progress", "sp_users",
                 "ko-learn", "spell-auth-v1", "compute_mastered", "session_cookie"):
        check(f"local_server mentions {term}", term in py)
    check("local_server no plaintext pin store", "pin TEXT" not in py)
    check("README exists", (ROOT / "README.md").exists())


def test_admin_contracts():
    admin_html = PUBLIC / "admin.html"
    check("admin.html exists", admin_html.exists())
    html = admin_html.read_text(encoding="utf-8")
    check("admin noindex meta", '<meta name="robots" content="noindex, nofollow">' in html)
    check("admin title", "관리자" in html)
    check("admin no adsense", "adsbygoogle" not in html and "googlesyndication" not in html and "googletag" not in html)
    check("admin no ad slots", "data-spell-ad" not in html and "data-ad-slot" not in html and "ca-pub-" not in html)
    check("admin assets", "/admin.js" in html and "/admin.css" in html and "/style.css" in html)
    for need in ('id="login-form"', 'id="admin-password"', 'id="tab-overview"', 'id="tab-users"', 'id="tab-suggestions"',
                 'id="daily-chart"', 'id="growth-chart"', 'id="kpi-cards"', 'id="wrong-tbody"', 'id="csv-daily"',
                 'id="csv-lang"', 'id="csv-wrong"', 'id="csv-users"', 'id="csv-suggestions"', 'id="period-toggle"'):
        check(f"admin.html has {need}", need in html)
    check("admin.html no index/follow robots", 'content="index' not in html)

    sm = (PUBLIC / "sitemap.xml").read_text(encoding="utf-8")
    check("sitemap still 4 urls unchanged", sm.count("<loc>") == 4 and "/admin" not in sm)
    robots = (PUBLIC / "robots.txt").read_text(encoding="utf-8")
    check("robots disallow /admin", "Disallow: /admin\n" in robots or "Disallow: /admin\r\n" in robots)
    check("robots disallow /admin.html", "Disallow: /admin.html" in robots)
    headers = (PUBLIC / "_headers").read_text(encoding="utf-8")
    check("_headers admin noindex", "\n/admin\n" in headers and "X-Robots-Tag: noindex, nofollow" in headers)
    check("_headers admin api noindex", "/api/admin/*" in headers)
    check("_headers admin html noindex block", "/admin.html\n  X-Robots-Tag: noindex, nofollow" in headers)

    admin_js = (PUBLIC / "admin.js").read_text(encoding="utf-8")
    for term in ("/api/admin/login", "/api/admin/me", "/api/admin/stats", "/api/admin/users", "/api/admin/suggestions",
                 "downloadCsv", "URL.createObjectURL", "text/csv", "spell-daily-stats", "spell-language-stats",
                 "spell-wrong-top10", "spell-users", "spell-suggestions", "<svg", "polyline", "정체", "set-suggest"):
        check(f"admin.js mentions {term}", term in admin_js)
    check("admin.js no adsense", "adsbygoogle" not in admin_js)
    check("admin.js no pin fields", "pin_hash" not in admin_js and "pinHash" not in admin_js)
    check("admin.js esc helper", "function esc(" in admin_js)
    admin_css = (PUBLIC / "admin.css").read_text(encoding="utf-8")
    check("admin.css responsive", "@media" in admin_css and ".stat-cards" in admin_css and ".daily-table" in admin_css)

    mig2 = ROOT / "migrations" / "0002_daily_stats.sql"
    check("migration 0002 exists", mig2.exists())
    if mig2.exists():
        m2 = mig2.read_text(encoding="utf-8")
        check("migration 0002 sp_daily_stats", "CREATE TABLE IF NOT EXISTS sp_daily_stats" in m2)
        check("migration 0002 lang check", "'ko-learn'" in m2 and "'review'" in m2)

    js = (ROOT / "functions" / "api" / "[[path]].js").read_text(encoding="utf-8")
    for term in ("SPELL_ADMIN_PASSWORD", "adminConfigured", "/api/admin/login", "/api/admin/logout", "/api/admin/me",
                 "/api/admin/stats", "/api/admin/users", "/api/admin/suggestions", "spell_admin", "admin_login_fail",
                 "spell-admin-session-v1", "SameSite=Strict", "constantTimeEqualBytes", "adminStats", "adminUsers",
                 "adminSuggestions", "sp_daily_stats", "too_many_attempts", "admin_not_configured"):
        check(f"functions JS admin mentions {term}", term in js)
    # 관리자 회원 조회는 PIN 해시/솔트 컬럼을 건드리지 않는다
    seg = js[js.index("async function adminUsers"):js.index("async function adminSuggestions")]
    check("adminUsers query has no pin columns", "pin_hash" not in seg and "pin_salt" not in seg)
    seg_stats = js[js.index("async function adminStats"):js.index("function likeEscape")]
    check("adminStats query has no pin columns", "pin_hash" not in seg_stats and "pin_salt" not in seg_stats)
    check("admin login has fail delay", "setTimeout(resolve, f.adminDelay)" in js)
    check("admin js sets noindex robots header on json", "'X-Robots-Tag': 'noindex, nofollow'" in js)

    py = (ROOT / "local_server.py").read_text(encoding="utf-8")
    for term in ("SPELL_ADMIN_PASSWORD", "admin_configured", "create_admin_token", "verify_admin_token", "admin_cookie",
                 "admin_login_fail", "admin_stats_payload", "admin_users_payload", "admin_suggestions_payload",
                 "sp_daily_stats", "SameSite=Strict", "ADMIN_COOKIE = \"spell_admin\""):
        check(f"local_server admin mentions {term}", term in py)
    check("local_server admin route /admin", '"/admin"' in py and '"/admin.html"' in py)
    seg_py = py[py.index("def admin_users_payload"):py.index("def admin_suggestions_payload")]
    check("local admin_users query has no pin columns", "pin_hash" not in seg_py and "pin_salt" not in seg_py)


if __name__ == "__main__":
    test_banks()
    test_pages()
    test_static_assets()
    test_backend_contracts()
    test_admin_contracts()
    print(f"\n[test_core] {passes} passed, {len(fails)} failed")
    if fails:
        print("FAILED:", fails[:20])
        sys.exit(1)
