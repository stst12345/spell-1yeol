#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""spell.1yeol.com — Playwright 실제 Chromium 종단 테스트 + 대표 스크린샷.

실행:
  LD_LIBRARY_PATH=/workspace/.libs/usr/lib/x86_64-linux-gnu python3 tests/test_ui.py

검증 범위:
  - KR/EN/Learn Korean 3개 페이지 로드 · 콘솔/pageerror 0건 · 가로 넘침 0
  - 스피드 10문제 풀이 → 결과(등급·점수·정답률) → canvas PNG 다운로드 → 랭킹 등록 → TOP 10 반영
  - 오답노트(복습 대기 배지 · 복습 모드에서 마스터) · localStorage 유지
  - 간편 로그인(닉네임+4자리 PIN) → 10문제 → 새로고침 후 내 기록 유지 → 틀린 문제 복습 → 로그아웃
  - Web Speech API 발음 듣기(ko-KR / en-US) · 미지원 시 숨김
  - 문제 제보 폼(성공/링크 차단) · 해설 사전 검색 · EN/ko-learn 랭킹 분리
  - 브라우저 언어 자동 감지 · KR|EN|Learn Korean 토글 · /en/ · /ko-learn/ 직접 로드
"""
from __future__ import annotations

import json
import pathlib
import re
import sqlite3
import sys
import tempfile
import threading
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import local_server as LS  # noqa: E402

SHOTS = ROOT / "screenshots"
OUT = ROOT / "tests" / "_out"
ATTACH = ROOT.parent.parent / "attachments" / "2026-12-26"
for d in (SHOTS, OUT, ATTACH):
    d.mkdir(parents=True, exist_ok=True)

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
    check(name, got == want, f"got={got!r} want={want!r}" if got != want else "")


def contains(name, text, sub):
    got = isinstance(text, str) and sub in text
    check(name, got, f"{sub!r} not in {str(text)[:100]!r}" if not got else "")


def fast_timing(feedback_ms=140):
    return f"window.SPELL_TIMING = {{ questionMs: 10000, feedbackMs: {feedback_ms}, tickMs: 50 }};"


TTS_STUB = """
window.__spoken = [];
(function(){
  try {
    var fake = {
      speak: function(u){ window.__spoken.push({ text: String(u.text || ''), lang: String(u.lang || ''), rate: u.rate }); },
      cancel: function(){}, getVoices: function(){ return []; }
    };
    Object.defineProperty(window, 'speechSynthesis', { configurable: true, get: function(){ return fake; } });
    window.SpeechSynthesisUtterance = function(text){ this.text = text; this.lang = ''; this.rate = 1; };
  } catch (e) {}
})();
"""

NO_TTS = """
try {
  Object.defineProperty(window, 'speechSynthesis', { configurable: true, get: function(){ return undefined; } });
} catch (e) {}
"""


def attach_errors(page, store):
    page.on("pageerror", lambda e: store.append("pageerror: " + str(e)))
    page.on(
        "console",
        lambda m: store.append("console: " + m.text)
        if (m.type == "error" and "Failed to load resource" not in m.text) else None,
    )


AD_URL_MARKERS = ("googlesyndication.com", "doubleclick.net", "googleadservices.com", "adservice.google.com")


def block_ads(context):
    def handler(route):
        if any(m in route.request.url for m in AD_URL_MARKERS):
            route.abort()
            return
        route.continue_()
    context.route("**/*", handler)


def new_ctx(browser, mobile=False, locale="ko-KR", tts=True, feedback_ms=140, timing=True, no_tts=False):
    if mobile:
        kw = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True, "device_scale_factor": 2, "locale": locale}
    else:
        kw = {"viewport": {"width": 1280, "height": 800}, "locale": locale}
    ctx = browser.new_context(accept_downloads=True, **kw)
    ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    block_ads(ctx)  # 로컬 테스트는 외부 광고 네트워크를 타지 않는다
    if timing:
        ctx.add_init_script(fast_timing(feedback_ms))
    if no_tts:
        ctx.add_init_script(NO_TTS)
    elif tts:
        ctx.add_init_script(TTS_STUB)
    return ctx


def overflow_x(page):
    return page.evaluate("document.documentElement.scrollWidth - window.innerWidth")


def state_info(page):
    return page.evaluate("""() => {
      const s = window.__SPELL_STATE__;
      const q = s.questions[s.index] || null;
      return { authed: s.authed, user: s.user, summary: s.summary, modes: s.modes, mode: s.mode, index: s.index,
               results: s.results.length, locked: s.locked, score: s.score, correct: s.correct, streak: s.streak,
               bestStreak: s.bestStreak, lastResult: s.lastResult, question: q ? { id: q.id, answer: q.answer, options: q.options } : null,
               pending: s.pending.length, screen: s.screen };
    }""")


def answer(page, correct, wait=True):
    info = state_info(page)
    q = info["question"]
    idx = q["answer"] if correct else 1 - q["answer"]
    before = info["results"]
    page.locator("#options .option-btn").nth(idx).click()
    if wait:
        page.wait_for_function(
            "(n) => { const s = window.__SPELL_STATE__; return !document.getElementById('result-screen').hidden || (s.results.length > n && s.locked === false); }",
            arg=before, timeout=8000,
        )
    return q


def play_ten(page, wrong_positions=()):
    wrong_positions = set(wrong_positions)
    for i in range(10):
        answer(page, correct=(i not in wrong_positions))
    page.wait_for_selector("#result-screen:not([hidden])", timeout=8000)


def api_get(base, path):
    with urllib.request.urlopen(base + path, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def db_query(db, sql, params=()):
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def test_js_module_syntax(browser, base):
    ctx = browser.new_context()
    page = ctx.new_page()
    errs = []
    attach_errors(page, errs)
    page.goto(base + "/privacy", wait_until="load")
    src = (ROOT / "functions" / "api" / "[[path]].js").read_text(encoding="utf-8")
    src = src.replace("export async function onRequest", "async function onRequest")
    page.add_script_tag(content=src)
    eq("functions JS parses (onRequest defined)", page.evaluate("typeof onRequest"), "function")
    eq("functions JS parse errors 0", errs, [])
    ctx.close()


def test_kr_desktop(browser, base, db):
    ctx = new_ctx(browser)
    page = ctx.new_page()
    errs = []
    attach_errors(page, errs)
    page.goto(base + "/", wait_until="networkidle")
    eq("kr url", page.url.rstrip("/"), base.rstrip("/"))
    eq("kr html lang", page.evaluate("document.documentElement.lang"), "ko")
    contains("kr title", page.title(), "맞춤법 맞추기")
    contains("kr h1", page.inner_text("h1"), "맞춤법 맞추기")
    eq("kr dict count DOM", page.locator(".dict-item").count(), 115)
    eq("kr dict count label", page.inner_text("#dict-count"), "전체 115개 · 115개 표시")
    eq("kr home errors", errs, [])
    eq("kr home overflow", overflow_x(page), 0)
    check("kr top ad reserved visible on home", page.locator('.ad-wrap[data-spell-ad="top"]').is_visible())
    check("kr mid ad hidden on home", not page.locator('.ad-wrap[data-spell-ad="mid"]').is_visible())
    check("kr bottom ad reserved visible on home", page.locator('.ad-wrap[data-spell-ad="bottom"]').is_visible())
    check("kr top ad slot 2917016641", page.locator('.ad-wrap[data-spell-ad="top"] ins.adsbygoogle[data-ad-slot="2917016641"]').count() == 1)
    check("kr bottom ad slot 7935565724", page.locator('.ad-wrap[data-spell-ad="bottom"] ins.adsbygoogle[data-ad-slot="7935565724"]').count() == 1)
    check("kr mid ad ins parked before result", page.locator('.ad-wrap[data-spell-ad="mid"] ins.adsbygoogle').count() == 0)
    check("kr ads-enabled body class", page.evaluate("document.body.classList.contains('ads-enabled')") is True)
    check("kr review mode disabled when no mistakes", page.get_attribute("#mode-review", "aria-disabled") == "true")
    check("kr review badge hidden when none", not page.locator("#review-badge").is_visible())
    # JSON-LD
    ld = json.loads(page.inner_text('script[type="application/ld+json"]'))
    types = [g.get("@type") for g in ld["@graph"]]
    check("kr JSON-LD types", "FAQPage" in types and "Quiz" in types and "WebApplication" in types)
    eq("kr hreflang count", page.locator('link[rel="alternate"][hreflang]').count(), 3)
    page.screenshot(path=str(SHOTS / "ui-01-home-ko.png"))

    # 해설 사전 검색 · 펼치기 · TTS
    page.fill("#dict-search", "되 돼")
    page.wait_for_timeout(80)
    check("dict search 되 돼 finds doe-vs-dwae", page.locator("#dict-doe-vs-dwae").is_visible())
    check("dict search filters out others", not page.locator("#dict-myeochil-vs-myeochil-wrong").is_visible())
    contains("dict count filtered", page.inner_text("#dict-count"), "전체 115개")
    page.click("#dict-doe-vs-dwae summary")
    check("dict details opens", page.locator("#dict-doe-vs-dwae").get_attribute("open") is not None)
    contains("dict explain visible", page.inner_text("#dict-doe-vs-dwae"), "되어")
    page.locator("#dict-doe-vs-dwae .speak-btn").click()
    spoken = page.evaluate("window.__spoken")
    check("dict TTS ko-KR called", len(spoken) == 1 and spoken[-1]["lang"] == "ko-KR" and "돼" in spoken[-1]["text"], str(spoken[-1:]))
    page.click("#dict-clear")
    eq("dict clear restores", page.inner_text("#dict-count"), "전체 115개 · 115개 표시")

    # 문제 제보
    page.fill("#suggest-body", "여기 www.spam-link.com 를 참고하시면 정말 좋아요")
    page.click("#suggest-submit")
    page.wait_for_function("() => document.getElementById('suggest-msg').textContent.length > 0")
    contains("suggest link blocked", page.inner_text("#suggest-msg"), "링크는 넣을 수 없어요")
    page.fill("#suggest-body", "‘납작’ 말고 다른 헷갈리는 표현 문제를 더 넣어 주세요!")
    page.click("#suggest-submit")
    page.wait_for_function("() => document.getElementById('suggest-msg').classList.contains('ok')")
    contains("suggest success", page.inner_text("#suggest-msg"), "제보 감사합니다")
    eq("suggest DB row", len(db_query(db, "SELECT id FROM sp_suggestions WHERE lang = 'ko'")), 1)
    eq("suggest happy path errors", errs, [])

    # 스피드 시작 — 퀴즈 중 광고 0개
    page.click("#mode-speed")
    page.wait_for_selector("#game-screen:not([hidden])")
    eq("kr screen game", page.evaluate("document.body.dataset.screen"), "game")
    eq("kr ads visible during game", page.locator(".ad-wrap:visible").count(), 0)
    check("kr home hidden during game", not page.locator("#home-screen").is_visible())
    check("kr question card first", page.locator(".option-btn").count() == 2)
    contains("kr sentence has blank", page.inner_text("#q-sentence"), "?")
    page.screenshot(path=str(SHOTS / "ui-03-game-ko.png"))
    # 첫 문제: 보기 TTS → 정답(일부러 오답) → 정답 문장 TTS → 오답노트
    page.click("#btn-speak-prompt")
    spoken = page.evaluate("window.__spoken")
    check("prompt TTS ko-KR", spoken and spoken[-1]["lang"] == "ko-KR" and "?" not in spoken[-1]["text"], str(spoken[-1:]))
    q0 = state_info(page)["question"]
    page.locator("#options .option-btn").nth(1 - q0["answer"]).click()
    contains("feedback wrong title", page.inner_text("#feedback-title"), "아쉬워요")
    check("feedback shows correct sentence", q0["options"][q0["answer"]] in page.inner_text("#feedback-answer"))
    page.click("#btn-speak-answer")
    spoken = page.evaluate("window.__spoken")
    check("answer TTS ko-KR full sentence", spoken[-1]["lang"] == "ko-KR" and q0["options"][q0["answer"]] in spoken[-1]["text"], str(spoken[-1:]))
    page.wait_for_function("() => window.__SPELL_STATE__.results.length >= 1 && window.__SPELL_STATE__.locked === false", timeout=5000)
    # 두 번째 문제도 오답, 나머지 8개 정답
    answer(page, correct=False)
    for _ in range(8):
        answer(page, correct=True)
    page.wait_for_selector("#result-screen:not([hidden])", timeout=8000)
    st = state_info(page)
    lr = st["lastResult"]
    eq("kr speed correct 8", lr["correct"], 8)
    eq("kr speed total 10", lr["total"], 10)
    eq("kr speed accuracy 80", lr["accuracy"], 80)
    eq("kr best streak 8", lr["bestStreak"], 8)
    check("kr speed score in range", 800 <= lr["score"] <= 1600, str(lr["score"]))
    eq("kr grade good", page.inner_text("#grade-name"), "제법 알아요")
    eq("kr result correct text", page.inner_text("#result-correct"), "8 / 10")
    eq("kr result accuracy text", page.inner_text("#result-accuracy"), "80%")
    eq("kr result streak text", page.inner_text("#result-streak"), "8")
    eq("kr result score text", page.inner_text("#result-score"), str(lr["score"]))
    check("kr result mid ad visible only", page.locator(".ad-wrap:visible").count() == 1 and page.locator('.ad-wrap[data-spell-ad="mid"]').is_visible())
    check("kr result mid in-article slot 8907709921", page.locator('.ad-wrap[data-spell-ad="mid"] ins.adsbygoogle[data-ad-slot="8907709921"][data-ad-layout="in-article"]').count() == 1)
    check("kr ads still hidden in result for top/bottom", not page.locator('.ad-wrap[data-spell-ad="top"]').is_visible() and not page.locator('.ad-wrap[data-spell-ad="bottom"]').is_visible())
    check("kr register box visible", page.locator("#register-box").is_visible())
    # canvas metrics
    cm = page.evaluate("""() => { const c = document.getElementById('result-canvas'); const d = c.getContext('2d').getImageData(0,0,c.width,c.height).data; let n=0; for (let i=0;i<d.length;i+=4000) if (d[i]||d[i+1]||d[i+2]) n++; return {w:c.width,h:c.height,n}; }""")
    eq("canvas size", (cm["w"], cm["h"]), (1080, 1350))
    check("canvas painted", cm["n"] > 100, str(cm))
    page.screenshot(path=str(SHOTS / "ui-04-result-ko.png"))

    # 결과 PNG 다운로드
    with page.expect_download(timeout=10000) as dl:
        page.click("#btn-png")
    download = dl.value
    fname = download.suggested_filename
    check("png filename", re.fullmatch(r"spell-result-ko-\d+\.png", fname) is not None, fname)
    png_path = OUT / "result-ko.png"
    download.save_as(str(png_path))
    check("png file size", png_path.stat().st_size > 15000, str(png_path.stat().st_size))
    try:
        from PIL import Image
        im = Image.open(png_path)
        eq("png dimensions", im.size, (1080, 1350))
    except Exception as err:  # pragma: no cover
        check("png readable", False, str(err))

    # 링크 복사
    page.click("#btn-copy")
    page.wait_for_function("() => document.getElementById('copy-msg').textContent.length > 0")
    contains("copy message", page.inner_text("#copy-msg"), "복사했어요")
    clip = page.evaluate("navigator.clipboard.readText()")
    contains("clipboard has url", clip, "https://spell.1yeol.com/")
    contains("clipboard has score/correct", clip, "8/10")

    # 랭킹 등록
    page.fill("#register-nickname", "맞춤법테스터")
    page.click("#btn-register")
    page.wait_for_function("() => document.getElementById('register-msg').classList.contains('ok')")
    reg_text = page.inner_text("#register-msg")
    check("register success msg", any(t in reg_text for t in ("등록 완료", "TOP 10 진입", "등록했어요")), reg_text)
    page.wait_for_function("() => document.querySelectorAll('#lb-list-result li').length >= 1")
    contains("result leaderboard has nickname", page.inner_text("#lb-list-result"), "맞춤법테스터")
    lb = api_get(base, "/api/leaderboard?mode=speed&lang=ko&period=all")
    check("API ko leaderboard has tester", any(e["nickname"] == "맞춤법테스터" and e["score"] == lr["score"] for e in lb["entries"]), str(lb["entries"]))
    eq("DB score row ko", len(db_query(db, "SELECT id FROM sp_scores WHERE nickname = '맞춤법테스터' AND lang = 'ko' AND mode = 'speed'")), 1)
    eq("kr result flow errors", errs, [])

    # 새로고침 → 로컬 오답노트·오늘 목표 유지
    page.reload(wait_until="networkidle")
    page.wait_for_selector("#review-badge:not([hidden])", timeout=5000)
    eq("kr reload goal 10/10", page.inner_text("#goal-count"), "10 / 10문제")
    check("kr reload goal done shown", page.locator("#goal-done").is_visible())
    eq("kr reload streak", page.inner_text("#streak-value"), "🔥 1")
    eq("kr reload review badge", page.inner_text("#review-badge"), "복습 대기 2개")
    eq("kr home review pill", page.inner_text("#home-review-pill"), "복습 대기 2개")
    check("kr review card enabled", page.get_attribute("#mode-review", "aria-disabled") is None)
    contains("kr home best speed", page.inner_text("#best-speed"), "최고")
    page.wait_for_function("() => document.querySelectorAll('#lb-list li').length >= 1")
    contains("kr home leaderboard nickname", page.inner_text("#lb-list"), "맞춤법테스터")
    eq("kr reload errors", errs, [])

    # 오답노트 복습 → 맞히면 마스터되어 오답 목록에서 사라짐
    page.click("#mode-review")
    page.wait_for_selector("#game-screen:not([hidden])")
    eq("kr review has 2 questions", page.evaluate("window.__SPELL_STATE__.questions.length"), 2)
    check("review mode hides timer", not page.locator("#timer-track").is_visible() and not page.locator("#game-timer-label").is_visible())
    answer(page, correct=True)
    answer(page, correct=True)
    page.wait_for_selector("#result-screen:not([hidden])", timeout=8000)
    eq("kr review result title", page.inner_text("#result-mode"), "오답노트 복습 완료")
    check("kr review register hidden", not page.locator("#register-box").is_visible())
    contains("kr review note", page.inner_text("#register-note"), "복습 모드는 랭킹에 등록되지 않아요")
    eq("kr review mastered count", page.evaluate("window.__SPELL_STATE__.summary.mastered"), 2)
    eq("kr review correct value", page.inner_text("#result-correct"), "2 / 2")
    eq("kr review accuracy", page.inner_text("#result-accuracy"), "100%")
    page.click("#btn-home")
    page.wait_for_selector("#home-screen:not([hidden])")
    check("kr review badge gone", not page.locator("#review-badge").is_visible())
    check("kr review card disabled again", page.get_attribute("#mode-review", "aria-disabled") == "true")
    contains("kr goal after review", page.inner_text("#goal-count"), "/ 10문제")
    page.screenshot(path=str(ATTACH / "spell-preview-desktop.png"))
    page.screenshot(path=str(SHOTS / "ui-02-home-after-ko.png"))
    eq("kr end errors", errs, [])
    ctx.close()
    return lr


def test_kr_mobile(browser, base, db):
    ctx = new_ctx(browser, mobile=True)
    page = ctx.new_page()
    errs = []
    attach_errors(page, errs)
    page.goto(base + "/", wait_until="networkidle")
    eq("mobile overflow home", overflow_x(page), 0)
    eq("mobile dict items", page.locator(".dict-item").count(), 115)
    check("mobile lang switch visible", page.locator(".lang-switch").is_visible())
    page.click("#mode-speed")
    page.wait_for_selector("#game-screen:not([hidden])")
    eq("mobile overflow game", overflow_x(page), 0)
    eq("mobile ads in game", page.locator(".ad-wrap:visible").count(), 0)
    page.screenshot(path=str(SHOTS / "ui-05-game-mobile.png"))
    play_ten(page, wrong_positions=())
    page.wait_for_selector("#result-screen:not([hidden])", timeout=8000)
    eq("mobile overflow result", overflow_x(page), 0)
    eq("mobile master grade 10/10", page.inner_text("#grade-name"), "맞춤법 달인")
    eq("mobile result correct", page.inner_text("#result-correct"), "10 / 10")
    check("mobile register box", page.locator("#register-box").is_visible())
    page.screenshot(path=str(SHOTS / "ui-06-result-mobile.png"))
    page.click("#btn-home")
    page.wait_for_selector("#home-screen:not([hidden])")
    page.reload(wait_until="networkidle")
    page.wait_for_function("() => document.getElementById('goal-count').textContent.indexOf('10 / 10') === 0")
    eq("mobile reload goal", page.inner_text("#goal-count"), "10 / 10문제")
    eq("mobile reload streak", page.inner_text("#streak-value"), "🔥 1")
    eq("mobile overflow home after", overflow_x(page), 0)
    eq("mobile errors", errs, [])
    page.evaluate("window.scrollTo(0, 0)")
    page.screenshot(path=str(ATTACH / "spell-preview-mobile.png"))
    ctx.close()


def test_en(browser, base, db):
    ctx = new_ctx(browser, locale="ko-KR", feedback_ms=450)
    page = ctx.new_page()
    errs = []
    attach_errors(page, errs)
    page.goto(base + "/en/", wait_until="networkidle")  # 브라우저 로케일 ko-KR 로도 /en/ 직접 로드 유지
    check("en direct load stays /en/", page.url.rstrip("/").endswith("/en"))
    eq("en html lang", page.evaluate("document.documentElement.lang"), "en")
    contains("en title", page.title(), "English Spelling Quiz")
    contains("en h1", page.inner_text("h1"), "English Spelling Quiz")
    eq("en dict count", page.locator(".dict-item").count(), 115)
    contains("en goal label", page.inner_text("#goal-count"), "/ 10 questions")
    contains("en modes heading", page.inner_text(".home-head h2"), "Choose a mode")
    check("en ad wraps 3", page.locator(".ad-wrap").count() == 3)
    check("en adsense loader 1", page.locator("script[src*='adsbygoogle.js']").count() == 1)
    eq("en home errors", errs, [])
    eq("en home overflow", overflow_x(page), 0)
    page.screenshot(path=str(SHOTS / "ui-09-home-en.png"))

    page.fill("#dict-search", "receive")
    page.wait_for_timeout(80)
    check("en dict search receive", page.locator("#dict-receive-vs-recieve").is_visible())
    page.click("#dict-receive-vs-recieve summary")
    contains("en dict explain", page.inner_text("#dict-receive-vs-recieve"), "i before e")
    page.locator("#dict-receive-vs-recieve .speak-btn").click()
    spoken = page.evaluate("window.__spoken")
    check("en dict TTS en-US", spoken and spoken[-1]["lang"] == "en-US" and "receive" in spoken[-1]["text"], str(spoken[-1:]))
    page.click("#dict-clear")

    page.click("#mode-speed")
    page.wait_for_selector("#game-screen:not([hidden])")
    eq("en screen game", page.evaluate("document.body.dataset.screen"), "game")
    page.click("#btn-speak-prompt")
    sp = page.evaluate("window.__spoken")
    check("en prompt TTS en-US", sp and sp[-1]["lang"] == "en-US", str(sp[-1:]))
    q0 = state_info(page)["question"]
    page.locator("#options .option-btn").nth(1 - q0["answer"]).click()
    page.click("#btn-speak-answer")
    sp = page.evaluate("window.__spoken")
    check("en answer TTS en-US", sp[-1]["lang"] == "en-US" and q0["options"][q0["answer"]] in sp[-1]["text"], str(sp[-1:]))
    page.wait_for_function("() => window.__SPELL_STATE__.results.length >= 1 && window.__SPELL_STATE__.locked === false", timeout=5000)
    answer(page, correct=False)
    # 2개 오답(0,1) 후 8개 정답 → 8/10 good
    for _ in range(8):
        answer(page, correct=True)
    page.wait_for_selector("#result-screen:not([hidden])", timeout=10000)
    st = state_info(page)
    lr = st["lastResult"]
    eq("en result correct 8", lr["correct"], 8)
    eq("en grade", page.inner_text("#grade-name"), "Sharp Speller")
    contains("en result mode", page.inner_text("#result-mode"), "Speed run result")
    eq("en result score unit", page.inner_text("#result-score-unit"), "pts")
    with page.expect_download(timeout=10000) as dl:
        page.click("#btn-png")
    d = dl.value
    check("en png filename", re.fullmatch(r"spell-result-en-\d+\.png", d.suggested_filename) is not None, d.suggested_filename)
    d.save_as(str(OUT / "result-en.png"))
    check("en png saved", (OUT / "result-en.png").stat().st_size > 15000)
    page.fill("#register-nickname", "WordWizard")
    page.click("#btn-register")
    page.wait_for_function("() => document.getElementById('register-msg').classList.contains('ok')")
    page.wait_for_function("() => document.querySelectorAll('#lb-list-result li').length >= 1")
    contains("en result lb", page.inner_text("#lb-list-result"), "WordWizard")
    lb_en = api_get(base, "/api/leaderboard?mode=speed&lang=en&period=all")
    check("API en lb has WordWizard", any(e["nickname"] == "WordWizard" for e in lb_en["entries"]))
    lb_ko = api_get(base, "/api/leaderboard?mode=speed&lang=ko&period=all")
    check("ko lb does not contain en player", all(e["nickname"] != "WordWizard" for e in lb_ko["entries"]))
    check("en lb does not contain ko player", all(e["nickname"] != "맞춤법테스터" for e in lb_en["entries"]))
    eq("en errors", errs, [])
    page.screenshot(path=str(SHOTS / "ui-10-result-en.png"))
    ctx.close()


def test_kolearn(browser, base, db):
    ctx = new_ctx(browser, mobile=True, locale="en-US", feedback_ms=600)
    page = ctx.new_page()
    errs = []
    attach_errors(page, errs)
    page.goto(base + "/ko-learn/", wait_until="networkidle")
    check("ko-learn direct url", page.url.rstrip("/").endswith("/ko-learn"))
    eq("ko-learn html lang", page.evaluate("document.documentElement.lang"), "en")
    contains("ko-learn title", page.title(), "Learn Korean Quiz")
    contains("ko-learn h1", page.inner_text("h1"), "Learn Korean Quiz")
    eq("ko-learn dict count", page.locator(".dict-item").count(), 60)
    contains("ko-learn goal label", page.inner_text("#goal-count"), "/ 10 questions")
    eq("ko-learn home overflow", overflow_x(page), 0)
    eq("ko-learn home errors", errs, [])
    ld = json.loads(page.inner_text('script[type="application/ld+json"]'))
    faq = [g for g in ld["@graph"] if g.get("@type") == "FAQPage"][0]
    join_faq = " ".join(q["name"] + " " + q["acceptedAnswer"]["text"] for q in faq["mainEntity"]).lower()
    contains("ko-learn FAQ keyword", join_faq, "korean spelling quiz")
    contains("ko-learn FAQ keyword 2", join_faq, "korean vocabulary test for beginners")
    page.screenshot(path=str(SHOTS / "ui-11-home-kolearn.png"))

    # 사전: 로마자·영어 뜻·한국어 TTS
    page.fill("#dict-search", "annyeong")
    page.wait_for_timeout(80)
    check("ko-learn dict search annyeong", page.locator("#dict-annyeonghaseyo").is_visible())
    page.click("#dict-annyeonghaseyo summary")
    body = page.inner_text("#dict-annyeonghaseyo")
    contains("ko-learn dict romanization", body, "annyeonghaseyo")
    contains("ko-learn dict meaning", body, "Hello (polite)")
    contains("ko-learn dict translation", body, "Nice to meet you")
    page.locator("#dict-annyeonghaseyo .speak-btn").click()
    sp = page.evaluate("window.__spoken")
    check("ko-learn dict TTS ko-KR", sp and sp[-1]["lang"] == "ko-KR" and "안녕하세요" in sp[-1]["text"], str(sp[-1:]))
    page.click("#dict-clear")

    page.click("#mode-speed")
    page.wait_for_selector("#game-screen:not([hidden])")
    eq("ko-learn game overflow", overflow_x(page), 0)
    q0 = state_info(page)["question"]
    check("ko-learn translation shown before answer", len(page.inner_text("#q-sub").strip()) > 0)
    page.click("#btn-speak-prompt")
    sp = page.evaluate("window.__spoken")
    check("ko-learn prompt TTS ko-KR Korean options", sp[-1]["lang"] == "ko-KR" and any(o in sp[-1]["text"] for o in q0["options"]), str(sp[-1:]))
    page.locator("#options .option-btn").nth(1 - q0["answer"]).click()
    check("ko-learn feedback romanization visible", page.locator("#feedback-rom").is_visible())
    fr = page.inner_text("#feedback-rom")
    contains("ko-learn feedback romanization label", fr, "Romanization")
    contains("ko-learn feedback meaning label", fr, "Meaning")
    contains("ko-learn feedback translation label", fr, "Translation")
    page.click("#btn-speak-answer")
    sp = page.evaluate("window.__spoken")
    check("ko-learn answer TTS ko-KR", sp[-1]["lang"] == "ko-KR" and q0["options"][q0["answer"]] in sp[-1]["text"], str(sp[-1:]))
    page.screenshot(path=str(SHOTS / "ui-12-feedback-kolearn.png"))
    page.wait_for_function("() => window.__SPELL_STATE__.results.length >= 1 && window.__SPELL_STATE__.locked === false", timeout=6000)
    answer(page, correct=False)
    for _ in range(8):
        answer(page, correct=True)
    page.wait_for_selector("#result-screen:not([hidden])", timeout=10000)
    st = state_info(page)
    lr = st["lastResult"]
    eq("ko-learn correct 8", lr["correct"], 8)
    eq("ko-learn grade", page.inner_text("#grade-name"), "Good Job")
    eq("ko-learn result correct", page.inner_text("#result-correct"), "8 / 10")
    page.fill("#register-nickname", "HanLearner")
    page.click("#btn-register")
    page.wait_for_function("() => document.getElementById('register-msg').classList.contains('ok')")
    page.wait_for_function("() => document.querySelectorAll('#lb-list-result li').length >= 1")
    contains("ko-learn result lb", page.inner_text("#lb-list-result"), "HanLearner")
    lb_kl = api_get(base, "/api/leaderboard?mode=speed&lang=ko-learn&period=all")
    check("API ko-learn lb has HanLearner", any(e["nickname"] == "HanLearner" for e in lb_kl["entries"]))
    lb_ko = api_get(base, "/api/leaderboard?mode=speed&lang=ko&period=all")
    lb_en = api_get(base, "/api/leaderboard?mode=speed&lang=en&period=all")
    check("ko-learn lb separate from ko/en", all(e["nickname"] != "HanLearner" for e in lb_ko["entries"] + lb_en["entries"]))
    eq("ko-learn result overflow", overflow_x(page), 0)
    page.screenshot(path=str(SHOTS / "ui-13-result-kolearn.png"))
    # 새로고침 후 로컬 복습 대기 배지
    page.reload(wait_until="networkidle")
    page.wait_for_selector("#review-badge:not([hidden])", timeout=5000)
    eq("ko-learn review badge", page.inner_text("#review-badge"), "2 to review")
    contains("ko-learn goal after reload", page.inner_text("#goal-count"), "10 / 10 questions")
    eq("ko-learn errors", errs, [])
    ctx.close()


def test_lang_detect_and_toggle(browser, base):
    # 1) 영어 브라우저 · 저장값 없음 → / 로 진입 시 /en/ 자동 이동
    ctx = browser.new_context(viewport={"width": 1000, "height": 700}, locale="en-US")
    page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    page.wait_for_url("**/en/", timeout=5000)
    check("auto detect en → /en/", page.url.endswith("/en/"))
    eq("auto detect en html lang", page.evaluate("document.documentElement.lang"), "en")
    ctx.close()
    # 2) 영어 브라우저지만 저장값 ko → 한국어 유지
    ctx = browser.new_context(viewport={"width": 1000, "height": 700}, locale="en-US")
    ctx.add_init_script("try { localStorage.setItem('spell_lang', 'ko'); } catch (e) {}")
    page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    page.wait_for_timeout(300)
    check("stored ko overrides auto detect", not page.url.endswith("/en/") and page.url.rstrip("/") == base.rstrip("/"))
    eq("stored ko html lang", page.evaluate("document.documentElement.lang"), "ko")
    ctx.close()
    # 3) 한국어 브라우저는 / 유지 + 토글 클릭 시 저장·이동 + 재방문 자동 이동
    ctx = browser.new_context(viewport={"width": 1000, "height": 700}, locale="ko-KR")
    page = ctx.new_page()
    page.goto(base + "/", wait_until="networkidle")
    page.wait_for_timeout(200)
    eq("ko browser stays /", page.url.rstrip("/"), base.rstrip("/"))
    page.click('.lang-switch a[data-lang="en"]')
    page.wait_for_url("**/en/", timeout=5000)
    eq("toggle stores en", page.evaluate("localStorage.getItem('spell_lang')"), "en")
    page.click('.lang-switch a[data-lang="ko-learn"]')
    page.wait_for_url("**/ko-learn/", timeout=5000)
    eq("toggle stores ko-learn", page.evaluate("localStorage.getItem('spell_lang')"), "ko-learn")
    page.goto(base + "/", wait_until="networkidle")
    page.wait_for_url("**/ko-learn/", timeout=5000)
    check("revisit / with stored ko-learn → /ko-learn/", page.url.endswith("/ko-learn/"))
    page.click('.lang-switch a[data-lang="ko"]')
    page.wait_for_url(base + "/", timeout=5000)
    eq("toggle stores ko", page.evaluate("localStorage.getItem('spell_lang')"), "ko")
    ctx.close()


def test_login_progress(browser, base, db):
    ctx = new_ctx(browser, feedback_ms=140)
    page = ctx.new_page()
    errs = []
    attach_errors(page, errs)
    page.goto(base + "/", wait_until="networkidle")
    contains("auth button logged out", page.inner_text("#auth-btn"), "내 기록 · 로그인")
    check("auth modal hidden initially", not page.locator("#auth-modal").is_visible())
    page.click("#auth-btn")
    check("auth modal opens", page.locator("#auth-modal").is_visible())
    # 잘못된 PIN 형식
    page.fill("#auth-nickname", "학습자1")
    page.fill("#auth-pin", "12")
    page.click("#auth-submit")
    page.wait_for_function("() => document.getElementById('auth-msg').textContent.length > 0")
    contains("auth bad pin msg", page.inner_text("#auth-msg"), "PIN은 숫자 4자리")
    # 신규 자동 가입
    page.fill("#auth-pin", "2468")
    page.click("#auth-submit")
    page.wait_for_selector("#auth-modal", state="hidden", timeout=5000)
    page.wait_for_function("() => window.__SPELL_STATE__.authed === true")
    st = state_info(page)
    eq("signed up user", (st["authed"], st["user"]["nickname"]), (True, "학습자1"))
    contains("auth button logged in", page.inner_text("#auth-btn"), "학습자1")
    check("auth button logged-in style", "logged-in" in (page.get_attribute("#auth-btn", "class") or ""))
    users = db_query(db, "SELECT nickname, pin_hash, pin_salt FROM sp_users WHERE nickname = '학습자1'")
    eq("user row created", len(users), 1)
    check("PIN hashed not plaintext", users[0]["pin_hash"] != "2468" and "2468" not in users[0]["pin_hash"] and len(users[0]["pin_salt"]) == 32)
    eq("no local guest progress yet", st["summary"]["studied"], 0)
    eq("login home errors", errs, [])

    # 로그인 상태로 10문제(2개 오답) → 자동 동기화
    page.click("#mode-speed")
    page.wait_for_selector("#game-screen:not([hidden])")
    play_ten(page, wrong_positions=(0, 1))
    page.wait_for_selector("#result-screen:not([hidden])", timeout=8000)
    page.wait_for_function("() => { const s = window.__SPELL_STATE__; return s.summary.studied === 10 && s.pending.length === 0; }", timeout=8000)
    st = state_info(page)
    eq("server synced studied 10", st["summary"]["studied"], 10)
    eq("server synced accuracy 80", st["summary"]["accuracy"], 80)
    eq("server synced mastered 0", st["summary"]["mastered"], 0)
    eq("server synced xp 80", st["summary"]["xp"], 80)
    eq("server synced today 10", st["summary"]["todayAnswered"], 10)
    eq("server synced streak 1", st["summary"]["streakDays"], 1)
    eq("DB progress rows", len(db_query(db, "SELECT question_id FROM sp_progress WHERE lang = 'ko'")), 10)
    eq("DB study day answers", db_query(db, "SELECT answers FROM sp_study_days")[0]["answers"], 10)
    eq("DB mode stats sessions", db_query(db, "SELECT sessions, answers, correct FROM sp_mode_stats WHERE mode = 'speed'")[0]["sessions"], 1)
    check("guest localStorage not written while logged in", page.evaluate("localStorage.getItem('spell_progress_v1_ko')") is None)

    # 새로고침 후 내 기록 유지
    page.reload(wait_until="networkidle")
    page.wait_for_function("() => { const s = window.__SPELL_STATE__; return s.authed === true && s.summary.studied === 10; }", timeout=8000)
    contains("auth button after reload", page.inner_text("#auth-btn"), "학습자1")
    eq("reload goal 10/10", page.inner_text("#goal-count"), "10 / 10문제")
    eq("reload review badge 2", page.inner_text("#review-badge"), "복습 대기 2개")
    eq("reload streak", page.inner_text("#streak-value"), "🔥 1")
    contains("reload level xp", page.inner_text("#level-value"), "80 XP")
    page.click("#auth-btn")
    page.wait_for_selector("#dash-modal:not([hidden])")
    eq("dash nickname", page.inner_text("#dash-nickname"), "학습자1")
    contains("dash level", page.inner_text("#dash-level"), "Lv.1 · 80 XP")
    eq("dash today", page.inner_text("#dash-today"), "10 / 10문제")
    eq("dash streak", page.inner_text("#dash-streak"), "🔥 1")
    eq("dash mastered", page.inner_text("#dash-mastered"), "0 / 115")
    eq("dash accuracy", page.inner_text("#dash-accuracy"), "80%")
    eq("dash study days", page.inner_text("#dash-studydays"), "1")
    eq("dash total", page.inner_text("#dash-total"), "10")
    contains("dash xp text", page.inner_text("#dash-xp-text"), "80 XP")
    eq("dash wrong count", page.inner_text("#dash-wrong-count"), "2")
    eq("dash wrong list items", page.locator("#dash-wrong-list li").count(), 2)
    check("dash learned empty", page.locator("#dash-learned-empty").is_visible())
    eq("dash modes items", page.locator("#dash-modes li").count(), 1)
    contains("dash modes speed", page.inner_text("#dash-modes"), "스피드")
    contains("dash review button", page.inner_text("#dash-review-btn"), "틀린 문제만 다시 풀기 (2)")
    page.screenshot(path=str(SHOTS / "ui-14-dashboard.png"))

    # 대시보드에서 틀린 문제만 다시 풀기 → 2문제 정답 → 마스터
    page.click("#dash-review-btn")
    page.wait_for_selector("#game-screen:not([hidden])")
    check("dash modal closed after review click", not page.locator("#dash-modal").is_visible())
    eq("review started with 2", page.evaluate("window.__SPELL_STATE__.questions.length"), 2)
    answer(page, correct=True)
    answer(page, correct=True)
    page.wait_for_selector("#result-screen:not([hidden])", timeout=8000)
    page.wait_for_function("() => { const s = window.__SPELL_STATE__; return s.summary.mastered === 2 && s.pending.length === 0; }", timeout=8000)
    st = state_info(page)
    eq("mastered 2 after review", st["summary"]["mastered"], 2)
    eq("DB mastered rows", db_query(db, "SELECT COUNT(*) AS n FROM sp_progress WHERE mastered = 1")[0]["n"], 2)
    eq("DB review mode stats", db_query(db, "SELECT sessions FROM sp_mode_stats WHERE mode = 'review'")[0]["sessions"], 1)
    page.click("#btn-home")
    page.wait_for_selector("#home-screen:not([hidden])")
    check("home review badge hidden after mastering", not page.locator("#review-badge").is_visible())

    # 새로고침 후에도 마스터·학습 목록 유지
    page.reload(wait_until="networkidle")
    page.wait_for_function("() => { const s = window.__SPELL_STATE__; return s.authed === true && s.summary.mastered === 2; }", timeout=8000)
    page.click("#auth-btn")
    page.wait_for_selector("#dash-modal:not([hidden])")
    eq("dash mastered after review", page.inner_text("#dash-mastered"), "2 / 115")
    eq("dash wrong count 0", page.inner_text("#dash-wrong-count"), "0")
    eq("dash wrong list empty", page.locator("#dash-wrong-list li").count(), 0)
    check("dash wrong empty note", page.locator("#dash-wrong-empty").is_visible())
    eq("dash learned list 2", page.locator("#dash-learned-list li").count(), 2)
    eq("dash learned count", page.inner_text("#dash-learned-count"), "2")
    check("dash review btn hidden", not page.locator("#dash-review-btn").is_visible())
    eq("dash modes 2 types", page.locator("#dash-modes li").count(), 2)
    page.screenshot(path=str(SHOTS / "ui-15-dashboard-after-review.png"))

    # 로그아웃 → 새로고침 후에도 로그아웃 유지
    page.click("#btn-logout")
    page.wait_for_selector("#dash-modal", state="hidden", timeout=5000)
    page.wait_for_function("() => window.__SPELL_STATE__.authed === false")
    contains("auth button after logout", page.inner_text("#auth-btn"), "내 기록 · 로그인")
    page.reload(wait_until="networkidle")
    page.wait_for_timeout(400)
    st = state_info(page)
    eq("stays logged out after reload", st["authed"], False)
    eq("guest progress empty after logout", st["summary"]["studied"], 0)

    # 기존 닉네임 + 틀린 PIN → 오류, 맞는 PIN → 기록 유지
    page.click("#auth-btn")
    page.wait_for_selector("#auth-modal:not([hidden])")
    page.fill("#auth-nickname", "학습자1")
    page.fill("#auth-pin", "0000")
    page.click("#auth-submit")
    page.wait_for_function("() => document.getElementById('auth-msg').textContent.indexOf('맞지 않아요') >= 0")
    contains("wrong pin msg", page.inner_text("#auth-msg"), "닉네임 또는 PIN이 맞지 않아요")
    check("auth modal stays open on wrong pin", page.locator("#auth-modal").is_visible())
    page.fill("#auth-pin", "2468")
    page.click("#auth-submit")
    page.wait_for_selector("#auth-modal", state="hidden", timeout=5000)
    page.wait_for_function("() => { const s = window.__SPELL_STATE__; return s.authed === true && s.summary.mastered === 2; }", timeout=8000)
    eq("re-login restores mastered", state_info(page)["summary"]["mastered"], 2)
    eq("login flow non-network errors", errs, [])
    ctx.close()


def test_no_tts(browser, base):
    ctx = new_ctx(browser, tts=False, no_tts=True)
    page = ctx.new_page()
    errs = []
    attach_errors(page, errs)
    page.goto(base + "/", wait_until="networkidle")
    check("no-tts body class", page.evaluate("document.body.classList.contains('no-tts')"))
    check("no-tts dict speak hidden", not page.locator(".dict-item .speak-btn").first.is_visible())
    page.click("#mode-speed")
    page.wait_for_selector("#game-screen:not([hidden])")
    check("no-tts prompt speak hidden", not page.locator("#btn-speak-prompt").is_visible())
    eq("no-tts errors", errs, [])
    ctx.close()


ADMIN_PW = "spell-ui-test-admin-pw"
ATTACH_ADMIN = ROOT.parent.parent / "attachments" / "2026-12-31"
ATTACH_ADMIN.mkdir(parents=True, exist_ok=True)


def _post_json(url, body, cookie=None):
    data = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status, json.loads(r.read().decode("utf-8")), r.headers.get("Set-Cookie") or ""


def test_admin_ui(browser):
    db = pathlib.Path(tempfile.mkdtemp()) / "admin-ui.db"
    httpd, port = LS.create_server(0, db, env={"SPELL_ADMIN_PASSWORD": ADMIN_PW, "ADMIN_FAIL_DELAY_MS": "0"})
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        # 데이터 준비: 사용자 2명 · 진척(3언어·3모드) · 제보 2 · 랭킹 1
        _, _, sc1 = _post_json(base + "/api/auth/login", {"nickname": "통계학습자1", "pin": "1234", "lang": "ko"})
        cookie1 = sc1.split(";", 1)[0]
        _post_json(base + "/api/progress/sync", {"lang": "ko", "answers": [
            {"questionId": "ko-001", "correct": False, "mode": "speed"},
            {"questionId": "ko-001", "correct": False, "mode": "speed"},
            {"questionId": "ko-002", "correct": True, "mode": "speed"},
            {"questionId": "ko-003", "correct": True, "mode": "speed"},
            {"questionId": "ko-004", "correct": True, "mode": "review"},
        ]}, cookie1)
        _post_json(base + "/api/progress/sync", {"lang": "ko-learn", "answers": [{"questionId": "kl-001", "correct": True, "mode": "speed"}]}, cookie1)
        _, _, sc2 = _post_json(base + "/api/auth/login", {"nickname": "통계학습자2", "pin": "5678", "lang": "en"})
        cookie2 = sc2.split(";", 1)[0]
        _post_json(base + "/api/progress/sync", {"lang": "en", "answers": [
            {"questionId": "en-001", "correct": False, "mode": "survival"},
            {"questionId": "en-002", "correct": True, "mode": "survival"},
            {"questionId": "en-003", "correct": True, "mode": "survival"},
        ]}, cookie2)
        _post_json(base + "/api/suggestions", {"lang": "ko", "kind": "typo", "body": "관리자 UI 테스트 제보 내용입니다 하나"})
        _post_json(base + "/api/suggestions", {"lang": "en", "kind": "idea", "body": "Admin UI test suggestion body two"})
        _post_json(base + "/api/scores", {"mode": "speed", "lang": "ko", "score": 800, "correct": 4, "streak": 2, "nickname": "통계학습자1"})

        # 로그인 화면 스크린샷
        lctx = new_ctx(browser)
        lpage = lctx.new_page()
        lpage.goto(base + "/admin", wait_until="networkidle")
        check("admin login view visible", lpage.locator("#login-view").is_visible())
        check("admin app view hidden", not lpage.locator("#app-view").is_visible())
        check("admin no ads ins", lpage.locator("ins.adsbygoogle").count() == 0)
        check("admin no adsense script", lpage.locator("script[src*='googlesyndication']").count() == 0)
        eq("admin robots meta", lpage.get_attribute('meta[name="robots"]', "content"), "noindex, nofollow")
        lpage.screenshot(path=str(ATTACH_ADMIN / "spell-admin-local-login.png"))
        lctx.close()

        # 데스크톱
        ctx = new_ctx(browser)
        page = ctx.new_page()
        errs = []
        attach_errors(page, errs)
        page.goto(base + "/admin", wait_until="networkidle")
        contains("admin title", page.title(), "관리자")
        # 틀린 비밀번호
        page.fill("#admin-password", "wrong-password-1")
        page.click("#btn-login")
        page.wait_for_function("() => document.getElementById('login-error').textContent.length > 0", timeout=8000)
        contains("admin login wrong msg", page.inner_text("#login-error"), "비밀번호가 올바르지")
        check("admin still on login", page.locator("#login-view").is_visible())
        # 올바른 비밀번호
        page.fill("#admin-password", ADMIN_PW)
        page.click("#btn-login")
        page.wait_for_selector("#app-view:not([hidden])", timeout=8000)
        page.wait_for_selector("#kpi-cards .stat-card", timeout=8000)
        page.wait_for_selector("#daily-chart svg", timeout=8000)
        eq("admin kpi cards 8", page.locator("#kpi-cards .stat-card").count(), 8)
        kpi = page.inner_text("#kpi-cards")
        for term in ("가입 회원", "오늘 풀이 수", "누적 풀이 수", "전체 정답률", "미처리 제보", "문제 은행 총계"):
            contains(f"admin kpi has {term}", kpi, term)
        contains("admin kpi users value", kpi, "2")
        eq("admin daily svg 1", page.locator("#daily-chart svg").count(), 1)
        eq("admin growth svg 1", page.locator("#growth-chart svg").count(), 1)
        eq("admin daily rows 14", page.locator("#daily-tbody tr").count(), 14)
        eq("admin lang cards 3", page.locator("#lang-cards .lang-card").count(), 3)
        eq("admin lang rows 3", page.locator("#lang-tbody tr").count(), 3)
        eq("admin modes rows 3", page.locator("#modes-tbody tr").count(), 3)
        ok_wrong = page.locator("#wrong-tbody tr[data-qid]").count()
        check("admin wrong rows >= 1", ok_wrong >= 1, str(ok_wrong))
        contains("admin wrong top has ko-001", page.inner_text("#wrong-tbody"), "ko-001")
        contains("admin wrong top resolves title", page.inner_text("#wrong-tbody"), "되 vs 돼")
        check("admin stuck cards >= 1", page.locator("#stuck-list .admin-item").count() >= 1)
        contains("admin stuck has ko-001", page.inner_text("#stuck-list"), "되 vs 돼")
        eq("admin overview overflow", overflow_x(page), 0)
        # 기간 30일
        page.click("#period-toggle [data-days='30']")
        page.wait_for_function("() => document.querySelectorAll('#daily-tbody tr').length === 30", timeout=8000)
        eq("admin daily rows 30", page.locator("#daily-tbody tr").count(), 30)
        page.click("#period-toggle [data-days='14']")
        page.wait_for_function("() => document.querySelectorAll('#daily-tbody tr').length === 14", timeout=8000)
        # CSV 내보내기 (브라우저 로컬 생성)
        with page.expect_download(timeout=8000) as dl:
            page.click("#csv-daily")
        d = dl.value
        check("admin csv daily filename", d.suggested_filename.startswith("spell-daily-stats-"), d.suggested_filename)
        csv_text = pathlib.Path(d.path()).read_text(encoding="utf-8-sig")
        check("admin csv daily header", csv_text.splitlines()[0].startswith("날짜(KST),풀이수,정답수"), csv_text[:80])
        eq("admin csv daily lines", len(csv_text.splitlines()), 15)
        with page.expect_download(timeout=8000) as dlw:
            page.click("#csv-wrong")
        check("admin csv wrong filename", dlw.value.suggested_filename.startswith("spell-wrong-top10-"), dlw.value.suggested_filename)
        with page.expect_download(timeout=8000) as dll:
            page.click("#csv-lang")
        check("admin csv lang filename", dll.value.suggested_filename.startswith("spell-language-stats-"), dll.value.suggested_filename)
        page.screenshot(path=str(SHOTS / "ui-admin-desktop.png"), full_page=True)
        page.screenshot(path=str(ATTACH_ADMIN / "spell-admin-local-desktop.png"), full_page=True)

        # 회원 관리
        page.click("#admin-tabs [data-tab='users']")
        page.wait_for_selector("#users-tbody tr[data-uid]", timeout=8000)
        eq("admin users rows 2", page.locator("#users-tbody tr[data-uid]").count(), 2)
        ut = page.inner_text("#tab-users")
        contains("admin users has user1", ut, "통계학습자1")
        contains("admin users has user2", ut, "통계학습자2")
        check("admin users no pin text", "pin" not in ut.lower().replace("pin 해시", ""))
        eq("admin users overflow", overflow_x(page), 0)
        page.fill("#user-search", "학습자2")
        page.click("#user-search-form button[type='submit']")
        page.wait_for_function("() => document.querySelectorAll('#users-tbody tr[data-uid]').length === 1", timeout=8000)
        eq("admin users search 1", page.locator("#users-tbody tr[data-uid]").count(), 1)
        contains("admin users search result", page.inner_text("#users-tbody"), "통계학습자2")
        with page.expect_download(timeout=8000) as dlu:
            page.click("#csv-users")
        check("admin csv users filename", dlu.value.suggested_filename.startswith("spell-users-"), dlu.value.suggested_filename)

        # 제보함
        page.click("#admin-tabs [data-tab='suggestions']")
        page.wait_for_selector("#suggestions-list .admin-item", timeout=8000)
        eq("admin suggestions 2", page.locator("#suggestions-list .admin-item").count(), 2)
        first = page.locator("#suggestions-list .admin-item").first
        sid = first.get_attribute("data-suggestion")
        first.locator("[data-action='set-suggest'][data-status='done']").click()
        page.wait_for_function(
            "(id) => { const el = document.querySelector('[data-suggestion=\"' + id + '\"] .badge'); return el && el.textContent.indexOf('처리 완료') >= 0; }",
            arg=sid, timeout=8000,
        )
        page.click("#suggest-status [data-status='done']")
        page.wait_for_function("() => document.querySelectorAll('#suggestions-list .admin-item').length === 1", timeout=8000)
        eq("admin done filter 1", page.locator("#suggestions-list .admin-item").count(), 1)
        # 보류로 바꾸기
        page.locator("#suggestions-list .admin-item [data-action='set-suggest'][data-status='rejected']").first.click()
        page.wait_for_function("() => document.querySelectorAll('#suggestions-list .admin-item').length === 0", timeout=8000)
        eq("admin done filter empty after reject", page.locator("#suggestions-list .admin-item").count(), 0)
        page.click("#suggest-status [data-status='all']")
        page.wait_for_function("() => document.querySelectorAll('#suggestions-list .admin-item').length === 2", timeout=8000)
        st_rows = db_query(db, "SELECT id, status FROM sp_suggestions ORDER BY id")
        eq("admin suggestions db statuses", sorted(r["status"] for r in st_rows), ["new", "rejected"])
        with page.expect_download(timeout=8000) as dls:
            page.click("#csv-suggestions")
        check("admin csv suggestions filename", dls.value.suggested_filename.startswith("spell-suggestions-"), dls.value.suggested_filename)
        eq("admin suggestions overflow", overflow_x(page), 0)

        # 새로고침 → 세션 유지, 로그아웃 → 로그인 화면
        page.reload(wait_until="networkidle")
        page.wait_for_selector("#app-view:not([hidden])", timeout=8000)
        check("admin session persists after reload", page.locator("#app-view").is_visible())
        page.click("#btn-logout")
        page.wait_for_selector("#login-view:not([hidden])", timeout=5000)
        check("admin logout shows login", page.locator("#login-view").is_visible())
        eq("admin console errors", errs, [])
        ctx.close()

        # 모바일 390
        mctx = new_ctx(browser, mobile=True)
        mpage = mctx.new_page()
        merrs = []
        attach_errors(mpage, merrs)
        mpage.goto(base + "/admin", wait_until="networkidle")
        check("admin mobile login visible", mpage.locator("#login-view").is_visible())
        eq("admin mobile login overflow", overflow_x(mpage), 0)
        mpage.fill("#admin-password", ADMIN_PW)
        mpage.click("#btn-login")
        mpage.wait_for_selector("#kpi-cards .stat-card", timeout=8000)
        mpage.wait_for_selector("#daily-chart svg", timeout=8000)
        eq("admin mobile daily rows", mpage.locator("#daily-tbody tr").count(), 14)
        eq("admin mobile overflow", overflow_x(mpage), 0)
        mpage.screenshot(path=str(SHOTS / "ui-admin-mobile.png"), full_page=True)
        mpage.screenshot(path=str(ATTACH_ADMIN / "spell-admin-local-mobile.png"))
        eq("admin mobile console errors", merrs, [])
        mctx.close()
    finally:
        httpd.shutdown()


def main():
    db = pathlib.Path(tempfile.mkdtemp()) / "ui.db"
    httpd, port = LS.create_server(0, db)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            test_js_module_syntax(browser, base)
            test_kr_desktop(browser, base, db)
            test_kr_mobile(browser, base, db)
            test_en(browser, base, db)
            test_kolearn(browser, base, db)
            test_lang_detect_and_toggle(browser, base)
            test_login_progress(browser, base, db)
            test_no_tts(browser, base)
            test_admin_ui(browser)
            browser.close()
    finally:
        httpd.shutdown()
    print(f"\n[test_ui] {passes} passed, {len(fails)} failed")
    if fails:
        print("FAILED:", fails[:30])
        sys.exit(1)


if __name__ == "__main__":
    main()
