# ✏️ spell.1yeol.com — 맞춤법 맞추기 / Spelling Quiz / Learn Korean

헷갈리는 맞춤법을 1분 만에 푸는 무료 **맞춤법 웹게임**이자, **영어 철자 퀴즈**와 외국인용 **Learn Korean(한국어 학습)**까지 한 코드베이스로 제공하는 Cloudflare Pages 프로젝트입니다. 서버비 0원 구조(정적 Pages + Pages Functions + 기존 공용 D1 `kw-analyzer-db` 의 `sp_` 테이블)입니다.

| 페이지 | 경로 | 내용 |
|---|---|---|
| 🇰🇷 한국어 | `/` | 맞춤법 115문항 (국립국어원 한글 맞춤법·표준어 규정 기준) · 헷갈리는 맞춤법 115선 해설 사전 |
| 🇬🇧 English | `/en/` | English Spelling Quiz 115문항 (혼동 어휘 58 + 자주 틀리는 철자 57) · Study Guide |
| 🌏 Learn Korean | `/ko-learn/` | 외국인용 한국어 60문항 (영어 UI · 로마자 표기 · 영어 뜻/번역 · 쉬운 영어 팁) · Korean Spelling & Phrase Guide |

상단 **`한국어 | English | Learn Korean`** 전환 · 브라우저 언어 자동 감지(`/` 진입 시 영어 브라우저 → `/en/`) · `localStorage.spell_lang` 저장.

---

## 기능

### 게임 모드 (3개 언어 공통)
- **스피드 10문제** — 문제당 10초, 정답 100점 + 남은 시간 보너스(최대 100점) = 한 판 최고 **2,000점**.
- **서바이벌 무한** — 틀리면(또는 시간 초과) 종료. n번째 연속 정답 점수 `100 + 10 × min(n, 10)`. 은행을 다 맞히면 완주.
- **오답노트 복습** — 틀린 문제만 모아 다시 풀기(타이머 없음, 랭킹 미등재). 복습에서 맞히면 즉시 마스터.
- **간격 복습(오답 우선 출제)** — 스피드/서바이벌은 틀린 문제(`wrongCount > 0 && !mastered`)를 최대 3개 먼저 섞어 출제하고, 나머지는 안 본 문제 → 본 문제 순으로 채웁니다. 홈·모드 카드·대시보드에 `복습 대기 N개` 배지 표시.
- **등급** — 스피드/복습: 정답률 100% 달인 · 90% 고수 · 70% 제법 · 50% 연습 · 그 아래 기초. 서바이벌: 25/15/8/4문제 기준.

### 학습 UX (듀오링고·퀴즐렛 벤치마킹, 비용 0원)
- **오늘의 목표(10문제) 진행 바 · 연속 학습일(🔥 Streak) · XP/레벨** — 로그인 시 D1 `sp_progress`/`sp_study_days` 기준, 비로그인 시 `localStorage` 기준. XP = 정답 1회당 10 + 마스터 1개당 15, 레벨 = 1 + ⌊XP/100⌋.
- **무료 Web Speech API 발음 듣기(🔊)** — `Learn Korean`·`한국어`는 `ko-KR`, `English`는 `en-US`. 문제 보기, 정답 문장(피드백), 해설 사전 항목에서 브라우저 음성 합성으로 읽어 줍니다. `speechSynthesis` 미지원 환경에서는 `body.no-tts`로 버튼을 안전하게 숨김.
- **마스터 규칙** — 오답이면 해제. 복습에서 맞히면 즉시 마스터, 그 외에는 `정답 ≥ 2 && (정답 − 오답) ≥ 1` 이면 마스터.
- **내 학습 대시보드** — 마스터 수, 정답률, 연속 학습일, 학습 일수, 총 푼 수, 모드별 진척, **틀린 문제만 다시 풀기**, **배운 단어장 목록**.

### 간편 로그인 · 내 기록 (`닉네임 + 4자리 PIN`, 이메일·OAuth 없음)
- 헤더 `내 기록 · 로그인` 버튼 → 닉네임+PIN. 처음 보는 닉네임은 자동 가입, 기존 닉네임은 PIN 검증(실패 401).
- PIN은 원문 저장 금지 — 임의 16바이트 salt + SHA-256(`salt:pin`)만 `sp_users`에 저장.
- 세션은 **HMAC-SHA256 서명 HttpOnly 쿠키** `sp_session` (30일, SameSite=Lax, HTTPS에서 Secure). `SP_SESSION_SECRET`은 Pages secret, 없으면 개발용 폴백.
- 로그인 실패 레이트리밋: 15분 내 10회(`LOGIN_MAX_FAILS`) → 429. 미로그인 상태에서도 게임·랭킹·로컬 오답노트 100% 동작.
- 퀴즈 종료(또는 중도 종료) 시 `POST /api/progress/sync` 로 답안 일괄 저장 → 새로고침·다른 기기에서도 유지.

### 랭킹 · 공유
- **실시간 TOP 10** — `sp_scores` 에서 `mode`(speed|survival) × `lang`(ko|en|ko-learn) × 기간(전체|오늘 KST) 별로 분리 집계. 동점은 같은 순위.
- 등록 검증: 닉네임 2~12자(한글/영문/숫자/공백/`_`/`-`), 비속어·링크(`http`, `.com` 등)·전화번호·이메일 차단, 점수 범위 + 정답 수/콤보 일관성(매크로 기본 차단), 허니팟 필드, 시간당 IP 해시 60회 제한. `correct ≥ 1` 인 기록만 랭킹 등재.
- **결과 PNG 카드** (`<canvas>` 1080×1350 → `spell-result-<lang>-<score>.png`) · **링크 복사**(`navigator.clipboard` + fallback).

### SEO · 수익화
- 세 페이지 모두 정적 HTML에 **해설 사전 전체(115/115/60)** 를 렌더링 → `"되 돼 차이"`, `"며칠 몇일"`, `"어떡해 어떻게"`, `"receive vs recieve"`, `"Korean spelling quiz"`, `"Learn Korean quiz"`, `"Korean vocabulary test for beginners"` 등 롱테일 검색 유입.
- `title`·`meta description`·canonical·`hreflang`(ko/en/x-default)·OG/Twitter 카드·`og-image.png`(1200×630)·`sitemap.xml`(`/`, `/en/`, `/ko-learn/`, `/privacy`)·`robots.txt`·`ads.txt`·`404.html`·`_headers`·`privacy.html`.
- JSON-LD: `WebApplication` + `Quiz`(numberOfQuestions) + `FAQPage`.
- **애드센스 3슬롯 활성화 완료**(`data-spell-ad="top|mid|bottom"`, `ADSENSE_ENABLED=true`, 2026-12-26):
  - `top` = 홈 상단(헤더 아래) `spell_상단_디스플레이` **2917016641** · `mid` = 결과 화면 `spell_중간_인아티클` **8907709921**(in-article) · `bottom` = 해설 사전 아래 `spell_하단_디스플레이` **7935565724**.
  - **퀴즈 선택 버튼 사이·근처에는 광고 0개** — `body[data-screen="game"] .ad-wrap { display:none !important }`, 게임 중에는 사전/하단 광고 영역도 숨김.
  - `mid` 인아티클은 결과 화면이 열릴 때 DOM에 붙여 `push({})`한다(app.js `setupAds`/`revealMidAd`). `data-ad-status="unfilled"` 인 광고 자리는 CSS로 접는다.
  - 슬롯 변경 절차: 애드센스에서 새 슬롯 발급 → `functions/api/[[path]].js`·`local_server.py`의 `ADSENSE_SLOTS`와 `public/app.js`의 `ADSENSE` 상수, `tools/index.template.html`의 `<ins data-ad-slot>` 수정 → `python3 tools/build.py`.
- 자연 연결: 푸터에 `hub.1yeol.com`·`text.1yeol.com`·`play.1yeol.com` 및 언어 간 상호 링크.

### 문제 제보하기
- 모든 페이지 하단 폼 → `POST /api/suggestions` → D1 `sp_suggestions`(lang, kind: question|typo|idea, body, status). 길이 10~500자, 링크·전화번호·이메일·비속어 차단, 허니팟, IP 해시당 시간 10회 제한.

### 관리자 페이지 (`/admin` · `/admin.html` · 비밀번호 보호)
- **주소**: `https://spell.1yeol.com/admin` — `<meta name="robots" content="noindex, nofollow">` + `_headers`의 `X-Robots-Tag: noindex, nofollow`, **광고 슬롯 0개**(`adsbygoogle` 로더 없음), `robots.txt`에서 `/admin`·`/admin.html` Disallow, `sitemap.xml` 무변경.
- **인증**: `env.SPELL_ADMIN_PASSWORD`(Pages secret, 8자 이상)와 타이밍 세이프 비교(`SHA-256` 다이제스트 + 상수시간 비교) → HMAC-SHA256 서명 토큰을 **`spell_admin` 쿠키**(`HttpOnly; SameSite=Strict; Path=/; Max-Age=43200`, HTTPS에서 `Secure`)에 담는다. 비밀번호 불일치 401 + IP 해시 기준 실패 레이트리밋(`ADMIN_MAX_FAILS` 10회 / `ADMIN_FAIL_WINDOW_SEC` 900초 → 429) + 실패 시 지연(`ADMIN_FAIL_DELAY_MS` 400ms). 미설정·8자 미만이면 503 `admin_not_configured`.
- **화면 탭**:
  1. **📊 통계 개요** — KPI 카드(가입 회원, 오늘·최근 7일·누적 풀이 수, 전체 정답률, 미처리 제보, 문제 은행 총계 KO 115 · EN 115 · Learn Korean 60, 랭킹 등록, 최근 N일 풀이) · 기간 전환(최근 14일/30일) · 일별 풀이 수 막대+정답률 선 SVG 차트 · 일별 신규 가입·랭킹 등록 SVG 차트 · 일별 표 · 언어별(ko / en / ko-learn) 카드·표 (누적 풀이·정답률·비중·학습자·가입자·랭킹 등록·평균 점수) · 게임 모드별(speed·survival·review) · **오답 TOP 10** · **정체 문제**(2회 이상 시도 · 정답률 60% 미만 · 미마스터) · CSV 내보내기 3종.
  2. **👥 회원 관리** — 닉네임 검색·목록(닉네임·언어·가입일·풀이 수·정답률·마스터·연속 스트릭·최근 활동) + CSV. **`pin_hash`·`pin_salt` 컬럼은 SELECT 자체를 하지 않고 응답·화면에도 표시하지 않는다.**
  3. **📮 제보함** — 상태 필터(전체/대기/검토 중/처리 완료/보류) + 카드별 상태 변경(`new`→`done`/`rejected`/`reviewed`) + CSV.
- **CSV 내보내기**: 브라우저에서 로컬 생성(`Blob` + `URL.createObjectURL`, UTF-8 BOM → Excel 한글 호환). 파일명 `spell-daily-stats-YYYYMMDD.csv` · `spell-language-stats-*` · `spell-wrong-top10-*` · `spell-users-*` · `spell-suggestions-*`.
- **일별 정답률 데이터**: 기존 `sp_study_days`에는 날짜별 답안 수만 있어 정답률을 낼 수 없으므로 `migrations/0002_daily_stats.sql`의 `sp_daily_stats(day, lang, mode, answers, correct)`를 추가하고 `POST /api/progress/sync`에서 함께 누적한다(2026-12-31 이후 기록부터).


---

## 폴더 구조

```
work/spell-1yeol/
├─ wrangler.toml                 # Pages + 공용 D1 kw-analyzer-db 바인딩(DB)
├─ migrations/0001_init.sql      # sp_ 테이블 7개 (scores·rate_events·suggestions·users·progress·mode_stats·study_days)
├─ migrations/0002_daily_stats.sql  # sp_daily_stats (일별 × 언어 × 모드 답안·정답 집계)
├─ local_server.py               # 로컬 서버: 같은 /api 계약(SQLite) + public/ 정적 서빙
├─ functions/api/[[path]].js     # Cloudflare Pages Functions API (D1 · Web Crypto · /api/admin/* 포함)
├─ public/admin.html · admin.css · admin.js  # 관리자 페이지 (/admin · noindex · 광고 0)
├─ data/questions_{ko,en,ko_learn}.json   # 빌드 산출 문제 은행 (115 / 115 / 60)
├─ tools/
│  ├─ source_ko.py · source_en.py · source_kolearn.py   # 문제 원본(단일 원본)
│  ├─ i18n_src.py                # ko / en / ko-learn UI 문자열
│  ├─ index.template.html        # 3개 페이지 공통 템플릿
│  ├─ build.py                   # 문제 JSON·questions.*.js·i18n.js·정적 HTML·sitemap 빌드
│  └─ make_og.py                 # og-image.png 생성
├─ public/                       # Pages 출력 (index.html, en/, ko-learn/, style.css, app.js, i18n.js, questions.*.js, 정적 파일)
├─ tests/
│  ├─ test_core.py               # 문제 은행 무결성 · 정적/SEO · 계약 패리티
│  ├─ test_api.py                # HTTP API 계약 (점수·랭킹·인증·진척·제보·레이트리밋)
│  └─ test_ui.py                 # Playwright 실제 Chromium 종단 테스트 + 스크린샷
├─ screenshots/                  # ui-*.png (테스트 산출)
└─ README.md
```

---

## 문제 은행

- **ko 115문항** — `tools/source_ko.py`. 1:1로 정답이 하나뿐인 문항만(복수 표준어·문맥상 둘 다 가능한 문항 제외). `되/돼`, `안/않`, `웬/왠`, `던지/든지`, `어떡해/어떻게`, `바래/바라`, `금세/금새`, `설렘/설레임`, `며칠/몇일`, `결제/결재`, `맞히다/맞추다`, `가르치다/가리키다`, `늘이다/늘리다`, `오랜만/오랫만`, `치르다/치루다`, `로서/로써`, `일절/일체`, `지양/지향`, `-이/-히` 부사, 표준어 표기(떡볶이·찌개·납작·헷갈리다 등), 띄어쓰기(할 수·수밖에·더 이상) 포함.
- **en 115문항** — `tools/source_en.py`. 흔히 혼동하는 58쌍(affect/effect, their/there, its/it's, complement/compliment, stationery/stationary 등) + 자주 틀리는 철자 57개(definitely, separate, receive, necessary, accommodate 등).
- **ko-learn 60문항** — `tools/source_kolearn.py`. 영어 UI. 인사·존댓말(안녕하세요, 감사합니다, 주세요…), 동사 어미(먹어요, 있어요, 했어요, 앉으세요…), ㅂ/르/ㅡ 불규칙(매워요, 더워요, 배고파요, 목말라요…), 조사·띄어쓰기(는/은, 을/를, 할 수, 세 개, 첫 번째), 기초 어휘(떡볶이, 닭갈비). 모든 문항에 `romanization`(국어의 로마자 표기법) · `romanizationFull` · `meaning` · `translation` · 영어 `tip`/`explain` 포함.
- 각 문항: `id` · `key`(사전 앵커) · `title` · `category` · `sentence`(빈칸 `___`) · `options`(2개) · `answer`(0|1, 앞/뒤 절반에 번갈아 배치) · `tip`(1줄) · `explain`(해설).
- **수정 절차**: `tools/source_*.py` 수정 → `python3 tools/build.py` → `python3 tests/test_core.py` (중복 id/key/title/문장/보기쌍, 정답 위치 균형, 정답 단어 빈칸 밖 노출, 로마자/뜻 누락을 자동 검증).

---

## API 계약 (`/api/*`)

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | `{ok, db, runtime}` |
| GET | `/api/config` | 사이트·애드센스(비활성)·언어·문제 수·모드·랭킹/닉네임 규칙·레이트리밋 |
| GET | `/api/leaderboard?mode=speed|survival&lang=ko|en|ko-learn&period=all|today` (mode 생략 시 speed) | TOP 10 + count/topScore/tenthScore |
| POST | `/api/scores` | `{mode, lang, score, correct, streak, nickname?, website?}` → 201; 검증 실패 400, 레이트 429 |
| POST | `/api/suggestions` | `{lang, kind, body, website?}` → 201; 길이/링크/연락처/비속어 400, 레이트 429 |
| POST | `/api/auth/login` | `{nickname, pin, lang?, website?}` → 200 `{authenticated, created, user}` + `Set-Cookie: sp_session`; PIN 불일치 401, 잠금 429 |
| POST | `/api/auth/logout` | 쿠키 삭제 (`Max-Age=0`) → 200 `{authenticated:false}` |
| GET | `/api/auth/me` | 로그인 시 `{authenticated:true, user}`, 미로그인도 **200** `{authenticated:false, user:null}` (콘솔 401 방지) |
| GET | `/api/progress?lang=` | 로그인 필요(401). `{user, lang, summary, questions[], modes[]}` |
| POST | `/api/progress/sync` | 로그인 필요. `{lang, answers:[{questionId, correct, mode}]}` (≤200) → 누적 저장 후 최신 progress 반환 + `synced` (sp_daily_stats에도 누적) |
| POST | `/api/admin/login` | `{password}` → 200 `{authenticated, expiresIn}` + `Set-Cookie: spell_admin=…; HttpOnly; SameSite=Strict; Max-Age=43200`(+HTTPS `Secure`). 불일치 401, 10회/15분 초과 429, 미설정 503 |
| POST | `/api/admin/logout` | 관리자 쿠키 삭제(`Max-Age=0`) |
| GET | `/api/admin/me` | `{authenticated, expiresAt}` (미로그인도 200) |
| GET | `/api/admin/stats?days=14|30` | 관리자 세션 필요(401). `{summary, daily[], languages[], playModes[], wrongTop[], stuck[]}` |
| GET | `/api/admin/users?q=&limit=` | 관리자 세션 필요. 회원 목록(집계 포함, **PIN 해시·솔트 미포함**) |
| GET | `/api/admin/suggestions?status=all|new|reviewed|done|rejected` | 제보 목록 + 상태별 counts |
| POST | `/api/admin/suggestions/:id/status` | `{status}` → 제보 상태 변경(대기/검토 중/처리 완료/보류) |

- 점수 검증(스피드): `0 ≤ correct ≤ 10`, `0 ≤ streak ≤ correct`(정답>0이면 streak≥1), `correct×100 ≤ score ≤ correct×200`, `correct=0`이면 `score=0`.
- 점수 검증(서바이벌): `0 ≤ correct ≤ 문제수`, `streak == correct`, `correct×100 ≤ score ≤ max(정답 수)` (`5c²+105c` for c≤10, `200c−450` for c>10).
- 레이트리밋 기본값: 점수 60/h, 제보 10/h, 진행 동기화 240/h, 로그인 실패 10회/15분, 관리자 로그인 실패 10회/15분 + 실패 지연 400ms (IP는 `SHA-256(ip|tag)[:32]` 해시만 `sp_rate_events`에 저장).

### D1 테이블 (`migrations/0001_init.sql`)
- `sp_scores` (id, mode, lang, nickname, score, correct, streak, created_at) — 랭킹
- `sp_rate_events` (client_key, action, created_at) — 남용 방지
- `sp_suggestions` (lang, kind, body, created_at, status) — 문제 제보
- `sp_users` (nickname UNIQUE NOCASE, pin_hash, pin_salt, lang, created_at, last_login_at) — 간편 로그인
- `sp_progress` (user_id, question_id, lang, attempts, correct_count, wrong_count, mastered, last_seen_at) PK(user_id, question_id)
- `sp_mode_stats` (user_id, lang, mode, answers, correct, sessions, updated_at)
- `sp_study_days` (user_id, day KST, answers) — streak·오늘의 목표·학습 일수
- `sp_daily_stats` (day KST, lang, mode, answers, correct) PK(day, lang, mode) — 관리자 일별 풀이·정답률 집계(0002)

---

## 로컬 실행 · 테스트

```bash
cd work/spell-1yeol
python3 tools/build.py              # 문제 JSON·JS·i18n·HTML·sitemap 재생성
python3 tools/make_og.py            # og-image.png 재생성 (필요 시)

python3 local_server.py --port 8787 --db local.db --reset
# → http://127.0.0.1:8787/  ·  /en/  ·  /ko-learn/  ·  /admin  ·  /api/health
# 관리자 로컬 확인: SPELL_ADMIN_PASSWORD='8자이상-로컬테스트용' python3 local_server.py --port 8787

python3 tests/test_core.py
python3 tests/test_api.py
LD_LIBRARY_PATH=/workspace/.libs/usr/lib/x86_64-linux-gnu python3 tests/test_ui.py
```

최종 결과: `test_core` **6,612 passed / 0 failed** · `test_api` **441 passed / 0 failed** · `test_ui` **294 passed / 0 failed**.

관리자 스크린샷(로컬 테스트 데이터): `attachments/2026-12-31/spell-admin-local-login.png` · `spell-admin-local-desktop.png` · `spell-admin-local-mobile.png` · 라이브: `spell-admin-login.png` · `spell-admin-desktop.png` · `spell-admin-mobile.png`

스크린샷:
- 대표: `attachments/2026-12-26/spell-preview-desktop.png` · `attachments/2026-12-26/spell-preview-mobile.png`
- 상세: `work/spell-1yeol/screenshots/ui-*.png` (홈·게임·결과·EN·ko-learn·대시보드)
- 결과 PNG 산출: `tests/_out/result-ko.png` · `result-en.png` (1080×1350)

---

## 배포 체크리스트 (이 단계에서는 미실행 — 로컬 제작·검증까지 완료)

1. GitHub `stst12345` 새 저장소(예: `spell-1yeol`)에 이 폴더를 푸시.
2. Cloudflare Pages 프로젝트 생성: Git 연결, build command 없음, output `public`, `compatibility_date 2026-12-01`.
3. D1 마이그레이션: `wrangler d1 execute kw-analyzer-db --remote --file=migrations/0001_init.sql` (또는 Cloudflare 대시보드 D1 콘솔에서 실행).
4. Pages secret: `SP_SESSION_SECRET` (임의의 긴 랜덤 문자열), **`SPELL_ADMIN_PASSWORD`** (관리자 `/admin` 비밀번호, 8자 이상) 등록. `[vars]`의 `ADMIN_MAX_FAILS`·`ADMIN_FAIL_WINDOW_SEC`·`ADMIN_FAIL_DELAY_MS`는 선택.
5. D1 마이그레이션: `0001_init.sql`에 이어 `migrations/0002_daily_stats.sql` 적용(`wrangler d1 execute kw-analyzer-db --remote --file=migrations/0002_daily_stats.sql`).
5. 커스텀 도메인 `spell.1yeol.com` 연결 + DNS CNAME `spell` → `spell-1yeol.pages.dev`.
6. 라이브 확인: `/api/health` `{db:"ok"}` · `/api/config` · `/`·`/en/`·`/ko-learn/` 200·SSL · sitemap 제출 · 서치콘솔 색인 요청.
7. 애드센스 슬롯 3개 발급 후 `ADSENSE_ENABLED=true` + 슬롯 ID 반영 완료(2026-12-26).
8. 홍보 후속(이 작업 범위 밖): `hub.1yeol.com` 사이트 목록에 `spell.1yeol.com` 카드 추가, 소개 글 초안, Threads 링크 필요 시 반영.

## 보안·개인정보 메모
- 수집: 닉네임, PIN salted SHA-256 해시, 선택 언어, 문제별 진척, 랭킹 점수, 제보 내용, IP SHA-256 해시. 이름·이메일·전화번호·결제정보 없음. `privacy.html`에 한/영 고지.
- 세션 토큰 payload는 `{uid, exp}` 뿐이며 HMAC 서명 검증·만료 확인·비밀값 불일치 시 거부.
- 비로그인 기록은 브라우저 `localStorage`에만 저장(서버 전송 없음). 로그인 기록은 서버(`sp_progress`) 기준으로 동작.
- PIN 연속 실패 잠금(429)·제보/점수/동기화 레이트리밋·허니팟 필드 적용.
- 관리자: 비밀번호는 Pages secret(`SPELL_ADMIN_PASSWORD`)으로만 두고 코드·저장소에 하드코딩하지 않는다. 세션은 HMAC 서명 쿠키(HttpOnly·SameSite=Strict·HTTPS Secure, 12시간), 비밀번호 비교는 SHA-256 다이제스트 상수시간 비교, 로그인 실패 레이트리밋+지연. 회원 조회는 `pin_hash`·`pin_salt`를 SELECT하지 않는다.
