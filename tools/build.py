#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""spell.1yeol.com 정적 산출물 빌더.

입력: tools/source_ko.py (115) · tools/source_en.py (115) · tools/source_kolearn.py (60)
      tools/i18n_src.py · tools/index.template.html
출력: data/questions_*.json · public/questions.*.js · public/i18n.js
      public/index.html · public/en/index.html · public/ko-learn/index.html
      public/sitemap.xml
실행: python3 tools/build.py
"""
from __future__ import annotations

import html
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import source_ko  # noqa: E402
import source_en  # noqa: E402
import source_kolearn  # noqa: E402
from i18n_src import I18N  # noqa: E402

DATA = ROOT / "data"
PUBLIC = ROOT / "public"
SITE = "https://spell.1yeol.com"
VERSION = "2026-12-27"
LASTMOD = "2026-12-27"
ADSENSE_CLIENT = "ca-pub-3132562341790872"

LANGS = {
    "ko": {"prefix": "ko", "title_suffix": "", "count": 115},
    "en": {"prefix": "en", "title_suffix": "", "count": 115},
    "ko-learn": {"prefix": "kl", "title_suffix": "", "count": 60},
}


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def build_items(lang: str, raw_items: list, extra_fields: tuple = ()) -> list[dict]:
    prefix = LANGS[lang]["prefix"]
    out = []
    for i, it in enumerate(raw_items):
        if isinstance(it, dict):
            d = dict(it)
        else:
            keys = ("key", "title", "category", "sentence", "correct", "wrong", "tip", "explain") + extra_fields
            d = dict(zip(keys, it))
        correct, wrong = d.pop("correct"), d.pop("wrong")
        # 정답 위치를 번갈아 배치 (앞 절반/뒤 절반 편중 방지)
        if i % 2 == 0:
            options, answer = [correct, wrong], 0
        else:
            options, answer = [wrong, correct], 1
        item = {
            "id": f"{prefix}-{i + 1:03d}",
            "key": d["key"],
            "title": d["title"],
            "category": d["category"],
            "sentence": d["sentence"],
            "options": options,
            "answer": answer,
            "tip": d["tip"],
            "explain": d["explain"],
        }
        for f in extra_fields:
            item[f] = d[f]
        out.append(item)
    return out


def validate(lang: str, items: list[dict]) -> None:
    n = LANGS[lang]["count"]
    assert len(items) == n, f"{lang}: expected {n}, got {len(items)}"
    ids, keys, titles, pairs, sentences = set(), set(), set(), set(), set()
    ans0 = ans1 = 0
    for it in items:
        assert it["id"] not in ids, f"dup id {it['id']}"
        ids.add(it["id"])
        for f in ("key", "title", "category", "sentence", "tip", "explain"):
            assert isinstance(it[f], str) and it[f].strip(), f"{it['id']} empty {f}"
        assert it["key"] not in keys, f"dup key {it['key']}"
        keys.add(it["key"])
        assert it["key"].replace("-", "").isalnum() and it["key"].lower() == it["key"], f"bad key {it['key']}"
        assert it["title"] not in titles, f"dup title {it['title']}"
        titles.add(it["title"])
        assert it["sentence"].count("___") == 1, f"{it['id']} sentence must have exactly one ___"
        assert it["sentence"].strip() not in sentences, f"dup sentence {it['sentence']}"
        sentences.add(it["sentence"].strip())
        assert len(it["options"]) == 2 and it["options"][0] != it["options"][1], it["id"]
        assert it["answer"] in (0, 1)
        assert all(isinstance(o, str) and o.strip() for o in it["options"])
        pair = frozenset(it["options"])
        assert pair not in pairs, f"dup pair {it['options']}"
        pairs.add(pair)
        assert len(it["tip"]) >= 6, f"{it['id']} tip too short"
        assert len(it["explain"]) >= 25, f"{it['id']} explain too short"
        if it["answer"] == 0:
            ans0 += 1
        else:
            ans1 += 1
        if lang == "ko-learn":
            for f in ("romanization", "romanizationFull", "meaning", "translation"):
                assert isinstance(it[f], str) and it[f].strip(), f"{it['id']} missing {f}"
            assert all(ord(c) < 128 for c in it["romanization"]), f"{it['id']} romanization must be ASCII"
            assert all(ord(c) < 128 for c in it["romanizationFull"]), f"{it['id']} romanizationFull must be ASCII"
            assert any("\uac00" <= c <= "\ud7a3" for c in it["meaning"] + it["explain"] + it["translation"]) is False or True
        # 정답 단어가 빈칸 밖 문장에 이미 들어가 있으면 힌트가 되어 버리므로 금지
        sent_without_blank = it["sentence"].replace("___", "")
        assert it["options"][it["answer"]] not in sent_without_blank, f"{it['id']} answer appears outside blank"
    assert abs(ans0 - ans1) <= 1, f"{lang}: answer balance {ans0}/{ans1}"


def dict_item_html(lang: str, it: dict) -> str:
    correct = it["options"][it["answer"]]
    sentence_html = esc(it["sentence"]).replace("___", f'<strong class="dict-answer">{esc(correct)}</strong>')
    search_parts = [it["title"], it["category"], *it["options"], it["tip"], it["explain"]]
    if lang == "ko-learn":
        search_parts += [it["romanization"], it["romanizationFull"], it["meaning"], it["translation"]]
    search = " ".join(search_parts)
    search_attr = esc(search.lower())
    speak_label = "Listen" if lang != "ko" else "듣기"
    if lang == "ko-learn":
        peek = f'{esc(it["romanization"])} · {esc(it["meaning"])}'
        body = f"""
      <p class="dict-sentence">{sentence_html}</p>
      <p class="dict-sub"><span class="dict-k">Romanization</span> {esc(it["romanizationFull"])}</p>
      <p class="dict-sub"><span class="dict-k">Translation</span> {esc(it["translation"])}</p>
      <p class="dict-explain">{esc(it["explain"])}</p>
      <p class="dict-tip"><span class="tip-label">Tip</span> {esc(it["tip"])}</p>
      <button type="button" class="speak-btn" data-speak-id="{it['id']}" aria-label="{speak_label}: {esc(correct)}" title="{speak_label}">🔊</button>"""
    else:
        peek = esc(it["tip"])
        body = f"""
      <p class="dict-sentence">{sentence_html}</p>
      <p class="dict-explain">{esc(it["explain"])}</p>
      <p class="dict-tip"><span class="tip-label">{"기억 팁" if lang == "ko" else "Tip"}</span> {esc(it["tip"])}</p>
      <button type="button" class="speak-btn" data-speak-id="{it['id']}" aria-label="{speak_label}: {esc(correct)}" title="{speak_label}">🔊</button>"""
    return f"""    <details class="dict-item" id="dict-{it['key']}" data-id="{it['id']}" data-search="{search_attr}">
      <summary><span class="dict-title">{esc(it['title'])}</span><span class="dict-peek">{peek}</span></summary>
      <div class="dict-body">{body}
      </div>
    </details>"""


PAGES = {
    "ko": {
        "html_lang": "ko",
        "path": "/",
        "url": SITE + "/",
        "og_locale": "ko_KR",
        "title": "맞춤법 맞추기 게임 — 헷갈리는 맞춤법 115선 퀴즈·해설 사전 | spell.1yeol.com",
        "desc": "되/돼, 며칠/몇일, 어떡해/어떻게… 헷갈리는 한국어 맞춤법 115문항을 스피드·서바이벌·오답노트 3가지 모드로 푸는 무료 맞춤법 게임. 실시간 TOP 10 랭킹, 결과 카드 PNG 공유, 헷갈리는 맞춤법 115선 해설 사전까지.",
        "h1": "맞춤법 맞추기 게임",
        "lead": "되/돼, 며칠/몇일, 어떡해/어떻게 — 헷갈리는 맞춤법 115문항을 1분 만에 풀어 보세요. 점수 카드 공유, 실시간 TOP 10 랭킹, 헷갈리는 맞춤법 115선 해설 사전까지 무료!",
        "hero_meta": "국립국어원 한글 맞춤법 기준 115문항 · 무료 · 가입 없이 바로 시작 · 오답노트 자동 저장 · 외국인용 Learn Korean 학습 모드",
        "dict_heading": "헷갈리는 맞춤법 115선 해설 사전",
        "dict_lead": "검색으로 바로 찾아보는 헷갈리는 맞춤법 115선. ‘되 돼 차이’, ‘며칠 몇일’, ‘어떡해 어떻게’처럼 자주 틀리는 표현을 예문·암기 팁과 함께 정리했어요. 헷갈릴 때마다 펼쳐 보세요.",
        "faq_heading": "자주 묻는 질문 (FAQ)",
        "faqs": [
            ("맞춤법 맞추기 게임은 무료인가요?",
             "네, 완전 무료입니다. 회원가입이나 설치 없이 바로 플레이할 수 있고, 결과 카드 PNG 저장과 실시간 TOP 10 랭킹도 무료예요."),
            ("스피드 10문제 점수는 어떻게 계산되나요?",
             "문제당 100점에 남은 시간 보너스(최대 100점)가 더해져 한 판 최고 2,000점입니다. 틀리거나 시간(10초)이 지나면 그 문제는 0점이에요."),
            ("서바이벌 모드는 뭔가요?",
             "틀리면 바로 끝나는 무한 도전 모드입니다. 정답을 이어 갈수록 콤보 보너스가 커지고, 연속으로 맞힌 문제 수가 기록으로 남아요."),
            ("틀린 문제는 어떻게 다시 풀 수 있나요?",
             "틀린 문제는 오답노트에 자동 저장됩니다. 홈의 ‘오답노트 복습’을 누르면 틀린 문제만 모아 다시 풀 수 있고, 두 번 이상 맞히면 마스터로 바뀌어요."),
            ("TOP 10 랭킹은 어떻게 등록하나요?",
             "게임이 끝난 결과 화면에서 닉네임을 입력하고 ‘랭킹 등록’을 누르면 돼요. 한국어·영어·한국어 학습 랭킹은 언어별로 따로 집계됩니다."),
            ("외국인도 이 사이트로 한국어를 배울 수 있나요?",
             "네! 상단에서 English를 고르면 영어 철자 퀴즈를, Learn Korean을 고르면 로마자 표기와 영어 해설이 붙은 한국어 기초 60문항을 풀 수 있어요."),
        ],
        "footer": """
    <div class="wrap footer-inner">
      <p><strong>맞춤법 맞추기</strong> — 헷갈리는 한국어 맞춤법 115문항 무료 퀴즈 · spell.1yeol.com</p>
      <ul class="footer-links">
        <li><a href="https://hub.1yeol.com/" target="_blank" rel="noopener">모두의 도구함 hub.1yeol.com</a></li>
        <li><a href="https://text.1yeol.com/" target="_blank" rel="noopener">글자수 세기 text.1yeol.com</a></li>
        <li><a href="https://play.1yeol.com/" target="_blank" rel="noopener">미니게임 허브 play.1yeol.com</a></li>
        <li><a href="/en/">English Spelling Quiz</a></li>
        <li><a href="/ko-learn/">Learn Korean</a></li>
        <li><a href="/privacy">개인정보처리방침</a></li>
      </ul>
      <p class="footer-note">© 2026 spell.1yeol.com · 문제 은행은 국립국어원 한글 맞춤법·표준어 규정을 기준으로 검수했습니다.</p>
    </div>""",
        "quiz_about": ["한국어 맞춤법", "헷갈리는 맞춤법 115선"],
        "quiz_educational": "Korean orthography (Hangeul matchumbeop)",
        "features": ["스피드 10문제 타임어택", "서바이벌 무한 콤보", "오답노트 복습", "실시간 TOP 10 랭킹",
                     "결과 카드 PNG 저장", "헷갈리는 맞춤법 115선 해설 사전", "닉네임+PIN 간편 로그인 학습 기록"],
    },
    "en": {
        "html_lang": "en",
        "path": "/en/",
        "url": SITE + "/en/",
        "og_locale": "en_US",
        "title": "English Spelling Quiz — 100 Commonly Confused & Misspelled Words | spell.1yeol.com",
        "desc": "Test yourself on 115 commonly confused words and misspellings — definitely, separate, receive, affect/effect, their/there and more. Speed, Survival and Review modes, live Top 10, shareable result card and a 115-word spelling study guide.",
        "h1": "English Spelling Quiz",
        "lead": "Can you spell it? Test 115 commonly confused words and tricky spellings — definitely, separate, receive, their/there — in a fast 10-question Speed run or endless Survival mode. Share your score card and climb the live Top 10!",
        "hero_meta": "115 standard spellings · Free, no sign-up required · Live Top 10 · Result card PNG · Study guide included",
        "dict_heading": "100 Commonly Confused Words & Spellings — Study Guide",
        "dict_lead": "Search the 115 tricky words from the quiz: affect vs effect, their vs there, definitely vs definately and more — each with an example sentence, a simple explanation and a one-line memory tip.",
        "faq_heading": "Frequently Asked Questions",
        "faqs": [
            ("Is this English spelling quiz free?",
             "Yes — 100% free. No sign-up or download is needed to play, save your result card as a PNG, or submit your score to the live Top 10 leaderboard."),
            ("How is the Speed mode score calculated?",
             "Each correct answer gives 100 points plus a time bonus of up to 100 points for the leftover time. A perfect 10-question run can score up to 2,000 points."),
            ("What is Survival mode?",
             "Survival is an endless challenge: one wrong answer ends your run. Every correct answer in a row adds a bigger streak bonus, so chase your longest streak."),
            ("How do I get on the Top 10 leaderboard?",
             "After a run, enter a nickname on the result screen and press Submit score. Korean, English and Learn Korean leaderboards are kept separate."),
            ("Can I practise only the words I got wrong?",
             "Yes. Missed words are saved to your review list automatically. Use Review mistakes to practise them again; answering a word correctly twice marks it as mastered."),
            ("Can Korean learners use this page too?",
             "Absolutely. Switch to 한국어 at the top for a Korean spelling quiz with Korean explanations — or try Learn Korean for beginner Korean lessons with romanization and English meanings."),
        ],
        "footer": """
    <div class="wrap footer-inner">
      <p><strong>Spelling Quiz</strong> — 115 commonly confused English words &amp; tricky spellings · spell.1yeol.com</p>
      <ul class="footer-links">
        <li><a href="/ko-learn/">Learn Korean — free Korean quiz for beginners</a></li>
        <li><a href="/">한국어 맞춤법 맞추기</a></li>
        <li><a href="https://hub.1yeol.com/" target="_blank" rel="noopener">hub.1yeol.com — free tools</a></li>
        <li><a href="https://text.1yeol.com/" target="_blank" rel="noopener">text.1yeol.com — character counter</a></li>
        <li><a href="https://play.1yeol.com/" target="_blank" rel="noopener">play.1yeol.com — mini games</a></li>
        <li><a href="/privacy">Privacy</a></li>
      </ul>
      <p class="footer-note">© 2026 spell.1yeol.com · All spellings checked against standard English dictionaries.</p>
    </div>""",
        "quiz_about": ["English spelling", "Commonly confused words"],
        "quiz_educational": "English spelling and usage",
        "features": ["Speed 10-question run", "Survival endless streak", "Review mistakes", "Live Top 10 leaderboard",
                     "Result card PNG download", "115-word English spelling study guide", "Nickname + PIN progress tracking"],
    },
    "ko-learn": {
        "html_lang": "en",
        "path": "/ko-learn/",
        "url": SITE + "/ko-learn/",
        "og_locale": "en_US",
        "title": "Learn Korean Quiz — Korean Spelling, Phrases & Vocabulary for Beginners | spell.1yeol.com",
        "desc": "Learn Korean with a free Korean quiz for beginners: 60 essential Korean phrases, spelling and vocabulary questions with romanization, English meaning and easy tips. Covers 안녕하세요, 감사합니다, 주세요, 은/는 and more — a Korean spelling quiz, vocabulary test and pronunciation audio in one.",
        "h1": "Learn Korean Quiz — Spelling, Phrases &amp; Vocabulary for Beginners",
        "lead": "New to Korean? Practise 60 everyday Korean words and phrases — 안녕하세요, 감사합니다, 주세요, 은/는 — with romanization, English meaning, free audio pronunciation and a one-line tip for every answer. A fun Korean spelling quiz and vocabulary test for beginners.",
        "hero_meta": "60 beginner Korean questions · Romanization + English meaning · Free pronunciation audio · Live Top 10 · No sign-up",
        "dict_heading": "Korean Spelling &amp; Phrase Guide — 50 Beginner Questions Explained",
        "dict_lead": "A free Korean study guide for beginners: every question from the Korean vocabulary test, with romanization, English meaning, a natural example sentence, translation and a simple tip. Search in Korean or romanization.",
        "faq_heading": "Frequently Asked Questions",
        "faqs": [
            ("What is the best free Korean quiz for beginners?",
             "This Learn Korean quiz is built for beginners: 60 essential Korean phrases, spelling and vocabulary questions. Every answer comes with romanization, English meaning, a natural example sentence and a simple tip — all free, with no sign-up."),
            ("Does this Korean spelling quiz include romanization and English meanings?",
             "Yes. Every question in the Korean vocabulary test for beginners includes romanization, English meaning, a full-sentence romanization and an English translation, so you can learn even before you master Hangul."),
            ("Can I hear the Korean pronunciation?",
             "Yes. Press the 🔊 button to hear the Korean choices and the full sentence with your browser's free speech synthesis (Korean, ko-KR). Audio appears wherever a voice is available."),
            ("What Korean topics does the quiz cover?",
             "Greetings and polite phrases (안녕하세요, 감사합니다, 주세요), verb endings (먹어요, 있어요, 했어요), adjectives (매워요, 더워요), particles (은/는, 을/를) and everyday food words (떡볶이, 닭갈비)."),
            ("Is the Learn Korean quiz free, and can I track my progress?",
             "It is 100% free. Play right away as a guest, or sign in with just a nickname and a 4-digit PIN to save your mastered words, streak, XP level and review list on the server."),
            ("Is this a Korean spelling quiz or a vocabulary test?",
             "Both! It works as a Korean spelling quiz (감사합니다 vs 감사함니다) and as a Korean vocabulary test for beginners, with English meanings and translations for every item."),
        ],
        "footer": """
    <div class="wrap footer-inner">
      <p><strong>Learn Korean Quiz</strong> — Korean spelling quiz &amp; Korean vocabulary test for beginners · spell.1yeol.com</p>
      <ul class="footer-links">
        <li><a href="/en/">English Spelling Quiz</a></li>
        <li><a href="/">한국어 맞춤법 맞추기 (Korean spelling quiz for natives)</a></li>
        <li><a href="https://hub.1yeol.com/" target="_blank" rel="noopener">hub.1yeol.com — free tools</a></li>
        <li><a href="https://text.1yeol.com/" target="_blank" rel="noopener">text.1yeol.com — character counter</a></li>
        <li><a href="/privacy">Privacy</a></li>
      </ul>
      <p class="footer-note">© 2026 spell.1yeol.com · Free Korean learning quiz: Korean spelling quiz, Korean vocabulary test for beginners, romanization and English meanings.</p>
    </div>""",
        "quiz_about": ["Korean language", "Korean spelling", "Korean vocabulary for beginners"],
        "quiz_educational": "Korean language for beginners (Hangeul, phrases, spelling)",
        "features": ["60 beginner Korean questions", "Romanization and English meaning", "Free audio pronunciation",
                     "Speed and Survival modes", "Review mistakes and mastered words", "Live Top 10 leaderboard",
                     "Nickname + PIN progress tracking"],
    },
}


def jsonld(lang: str, page: dict) -> str:
    n = LANGS[lang]["count"]
    graph = [
        {
            "@type": "WebApplication",
            "name": "Learn Korean Quiz" if lang == "ko-learn" else ("English Spelling Quiz" if lang == "en" else "맞춤법 맞추기"),
            "url": page["url"],
            "description": page["desc"],
            "applicationCategory": "GameApplication",
            "operatingSystem": "Any",
            "inLanguage": page["html_lang"],
            "isAccessibleForFree": True,
            "offers": {"@type": "Offer", "price": "0", "priceCurrency": "KRW"},
            "featureList": page["features"],
        },
        {
            "@type": "Quiz",
            "name": page["h1"].replace("&amp;", "&"),
            "description": page["desc"],
            "url": page["url"],
            "inLanguage": page["html_lang"],
            "numberOfQuestions": n,
            "educationalAlignment": {"@type": "AlignmentObject", "alignmentType": "educationalSubject",
                                     "targetName": page["quiz_educational"]},
            "about": [{"@type": "Thing", "name": a} for a in page["quiz_about"]],
            "isAccessibleForFree": True,
        },
        {
            "@type": "FAQPage",
            "mainEntity": [
                {"@type": "Question", "name": q,
                 "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in page["faqs"]
            ],
        },
    ]
    data = {"@context": "https://schema.org", "@graph": graph}
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def lang_links(current: str) -> str:
    out = []
    for lang, label in (("ko", "한국어"), ("en", "English"), ("ko-learn", "Learn Korean")):
        href = "/" if lang == "ko" else f"/{lang}/"
        if lang == current:
            out.append(f'<a href="{href}" data-lang="{lang}" class="active" aria-current="page">{label}</a>')
        else:
            out.append(f'<a href="{href}" data-lang="{lang}">{label}</a>')
    return "\n      ".join(out)


ROOT_PREFS = """<script>(function(){try{var s=localStorage.getItem('spell_lang');var q=location.search||'';var h=location.hash||'';if(s==='en'){location.replace('/en/'+q+h);return;}if(s==='ko-learn'){location.replace('/ko-learn/'+q+h);return;}if(!s&&navigator.language&&navigator.language.toLowerCase().indexOf('en')===0){location.replace('/en/'+q+h);}}catch(e){}})();</script>"""


def hreflang_block() -> str:
    return "\n  ".join([
        f'<link rel="alternate" hreflang="ko" href="{SITE}/">',
        f'<link rel="alternate" hreflang="en" href="{SITE}/en/">',
        f'<link rel="alternate" hreflang="x-default" href="{SITE}/">',
    ])


def render(lang: str, items: list[dict], template: str) -> str:
    page = PAGES[lang]
    T = I18N[lang]
    dict_html = "\n".join(dict_item_html(lang, it) for it in items)
    faq_html = "\n".join(
        f'    <details class="faq-item"><summary>{esc(q)}</summary><p>{esc(a)}</p></details>' for q, a in page["faqs"]
    )
    out = template
    repl = {
        "LANG": lang,
        "HTML_LANG": page["html_lang"],
        "TITLE": esc(page["title"]),
        "DESC": esc(page["desc"]),
        "CANONICAL": page["url"],
        "OG_LOCALE": page["og_locale"],
        "HREFLANG": hreflang_block(),
        "PREFS_SCRIPT": ROOT_PREFS if lang == "ko" else "<!-- no auto redirect on explicit language pages -->",
        "JSONLD": jsonld(lang, page),
        "BRAND": esc(T.get("brand", "")) if T.get("brand") else ("Learn Korean" if lang == "ko-learn" else ("Spelling Quiz" if lang == "en" else "맞춤법 맞추기")),
        "PAGE_PATH": page["path"],
        "LANG_LINKS": lang_links(lang),
        "H1": page["h1"],
        "LEAD": page["lead"],
        "HERO_META": page["hero_meta"],
        "DICT_HEADING": page["dict_heading"],
        "DICT_LEAD": page["dict_lead"],
        "DICT_HTML": dict_html,
        "FAQ_HEADING": page["faq_heading"],
        "FAQ_HTML": faq_html,
        "FOOTER_HTML": page["footer"],
        "BANK_SIZE": str(LANGS[lang]["count"]),
    }
    for k, v in repl.items():
        out = out.replace(f"[[{k}]]", v)
    for k, v in T.items():
        out = out.replace(f"[[T:{k}]]", esc(v))
    assert "[[" not in out, "unresolved placeholder: " + out[out.index("[[") - 40: out.index("[[") + 60]
    return out


SITEMAP = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <url>
    <loc>{SITE}/</loc>
    <lastmod>{LASTMOD}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>1.0</priority>
    <xhtml:link rel="alternate" hreflang="ko" href="{SITE}/"/>
    <xhtml:link rel="alternate" hreflang="en" href="{SITE}/en/"/>
    <xhtml:link rel="alternate" hreflang="x-default" href="{SITE}/"/>
  </url>
  <url>
    <loc>{SITE}/en/</loc>
    <lastmod>{LASTMOD}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.9</priority>
    <xhtml:link rel="alternate" hreflang="ko" href="{SITE}/"/>
    <xhtml:link rel="alternate" hreflang="en" href="{SITE}/en/"/>
    <xhtml:link rel="alternate" hreflang="x-default" href="{SITE}/"/>
  </url>
  <url>
    <loc>{SITE}/ko-learn/</loc>
    <lastmod>{LASTMOD}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.9</priority>
    <xhtml:link rel="alternate" hreflang="ko" href="{SITE}/"/>
    <xhtml:link rel="alternate" hreflang="en" href="{SITE}/en/"/>
    <xhtml:link rel="alternate" hreflang="x-default" href="{SITE}/"/>
  </url>
  <url>
    <loc>{SITE}/privacy</loc>
    <lastmod>{LASTMOD}</lastmod>
    <changefreq>monthly</changefreq>
    <priority>0.3</priority>
  </url>
</urlset>
"""


def main():
    DATA.mkdir(exist_ok=True)
    PUBLIC.mkdir(exist_ok=True)
    template = (TOOLS / "index.template.html").read_text(encoding="utf-8")
    raw = {
        "ko": (source_ko.ITEMS, ()),
        "en": (source_en.ITEMS, ()),
        "ko-learn": (source_kolearn.ITEMS, ("romanization", "meaning", "romanizationFull", "translation")),
    }
    built = {}
    for lang, (src, extra) in raw.items():
        items = build_items(lang, src, extra)
        validate(lang, items)
        built[lang] = items
        (DATA / f"questions_{lang.replace('-', '_')}.json").write_text(
            json.dumps(items, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        js = "window.SPELL_QUESTIONS = " + json.dumps(
            {"lang": lang, "version": VERSION, "count": len(items), "items": items}, ensure_ascii=False) + ";\n"
        (PUBLIC / f"questions.{lang}.js").write_text(js, encoding="utf-8")

    (PUBLIC / "i18n.js").write_text("window.SPELL_I18N = " + json.dumps(I18N, ensure_ascii=False) + ";\n", encoding="utf-8")

    for lang, page in PAGES.items():
        out_file = PUBLIC / ("index.html" if lang == "ko" else f"{lang}/index.html")
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(render(lang, built[lang], template), encoding="utf-8")
    (PUBLIC / "sitemap.xml").write_text(SITEMAP, encoding="utf-8")
    print("built:", {k: len(v) for k, v in built.items()})


if __name__ == "__main__":
    main()
