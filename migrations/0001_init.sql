-- ✏️ 맞춤법 맞추기 / Spelling Quiz / Learn Korean (spell.1yeol.com) — Cloudflare D1 schema
-- 계정의 D1 무료 한도(10개) 때문에 새 DB 대신 공용 kw-analyzer-db(8a6e999e-562d-4610-a96b-cf30a855a3e4) 안에
-- sp_ 접두어 전용 테이블로 분리 저장한다. 기존 kw_·wf_·tr_·sj_·med_ 테이블과 충돌 없음.
-- 적용: wrangler d1 execute kw-analyzer-db --remote --file=migrations/0001_init.sql

-- ── 1. 랭킹 점수 (speed·survival 만 등재, review 는 로컬 복습 전용) ──
-- lang: ko(한국어 맞춤법) | en(English Spelling Quiz) | ko-learn(Learn Korean for foreigners)
CREATE TABLE IF NOT EXISTS sp_scores (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mode TEXT NOT NULL CHECK (mode IN ('speed', 'survival')),
  lang TEXT NOT NULL DEFAULT 'ko' CHECK (lang IN ('ko', 'en', 'ko-learn')),
  nickname TEXT,
  score INTEGER NOT NULL CHECK (score >= 0),
  correct INTEGER NOT NULL CHECK (correct >= 0),
  streak INTEGER NOT NULL DEFAULT 0 CHECK (streak >= 0),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sp_idx_scores_rank ON sp_scores (lang, mode, score DESC, created_at ASC, id ASC);
CREATE INDEX IF NOT EXISTS sp_idx_scores_lb ON sp_scores (lang, mode, created_at, score DESC) WHERE nickname IS NOT NULL;

-- ── 2. 요청 남용 방지 (IP 원문 아닌 SHA-256 해시만 저장) ──
CREATE TABLE IF NOT EXISTS sp_rate_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  client_key TEXT NOT NULL,
  action TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sp_idx_rate_events ON sp_rate_events (client_key, action, created_at);

-- ── 3. 문제 제보하기 (링크·연락처·비속어 차단, 길이 10~500자) ──
CREATE TABLE IF NOT EXISTS sp_suggestions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lang TEXT NOT NULL CHECK (lang IN ('ko', 'en', 'ko-learn')),
  kind TEXT NOT NULL CHECK (kind IN ('question', 'typo', 'idea')),
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'reviewed', 'done', 'rejected'))
);
CREATE INDEX IF NOT EXISTS sp_idx_suggestions_created ON sp_suggestions (created_at DESC);

-- ── 4. 간편 로그인 (닉네임 + 4자리 PIN · 이메일/OAuth 없음) ──
-- PIN 은 원문을 저장하지 않고 임의 salt + SHA-256 해시(pin_salt:pin)로만 보관한다.
CREATE TABLE IF NOT EXISTS sp_users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nickname TEXT NOT NULL COLLATE NOCASE UNIQUE,
  pin_hash TEXT NOT NULL,
  pin_salt TEXT NOT NULL,
  lang TEXT NOT NULL DEFAULT 'ko' CHECK (lang IN ('ko', 'en', 'ko-learn')),
  created_at TEXT NOT NULL,
  last_login_at TEXT NOT NULL
);

-- ── 5. 문제별 학습 진척 (로그인 사용자) ──
-- mastered: 1 = 두 번 이상 맞히고 (정답 - 오답) >= 1 · 틀리면 0으로 해제
CREATE TABLE IF NOT EXISTS sp_progress (
  user_id INTEGER NOT NULL,
  question_id TEXT NOT NULL,
  lang TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  correct_count INTEGER NOT NULL DEFAULT 0,
  wrong_count INTEGER NOT NULL DEFAULT 0,
  mastered INTEGER NOT NULL DEFAULT 0,
  last_seen_at TEXT NOT NULL,
  PRIMARY KEY (user_id, question_id)
);
CREATE INDEX IF NOT EXISTS sp_idx_progress_user_lang ON sp_progress (user_id, lang, last_seen_at DESC);

-- ── 6. 모드별 진척 (speed | survival | review) ──
CREATE TABLE IF NOT EXISTS sp_mode_stats (
  user_id INTEGER NOT NULL,
  lang TEXT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('speed', 'survival', 'review')),
  answers INTEGER NOT NULL DEFAULT 0,
  correct INTEGER NOT NULL DEFAULT 0,
  sessions INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (user_id, lang, mode)
);

-- ── 7. 날짜별 답안 수 (연속 학습일 streak · 오늘의 목표 · 학습 일수) ──
CREATE TABLE IF NOT EXISTS sp_study_days (
  user_id INTEGER NOT NULL,
  day TEXT NOT NULL,              -- KST YYYY-MM-DD
  answers INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, day)
);
