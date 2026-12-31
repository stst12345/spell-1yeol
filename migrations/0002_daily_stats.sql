-- ✏️ spell.1yeol.com — 일별 풀이 집계 (관리자 통계 대시보드용)
-- 기존 sp_study_days 는 날짜별 '답안 수'만 있어 날짜별 '정답 수/정답률'을 낼 수 없으므로
-- (날짜 × 언어 × 모드) 단위로 답안 수와 정답 수를 함께 누적한다.
-- 기록 시점: POST /api/progress/sync (로그인 사용자) · 2026-12-31 이후 데이터부터 누적.
-- 적용: wrangler d1 execute kw-analyzer-db --remote --file=migrations/0002_daily_stats.sql

CREATE TABLE IF NOT EXISTS sp_daily_stats (
  day TEXT NOT NULL,                -- KST YYYY-MM-DD
  lang TEXT NOT NULL CHECK (lang IN ('ko', 'en', 'ko-learn')),
  mode TEXT NOT NULL CHECK (mode IN ('speed', 'survival', 'review')),
  answers INTEGER NOT NULL DEFAULT 0 CHECK (answers >= 0),
  correct INTEGER NOT NULL DEFAULT 0 CHECK (correct >= 0),
  PRIMARY KEY (day, lang, mode)
);
CREATE INDEX IF NOT EXISTS sp_idx_daily_stats_day ON sp_daily_stats (day);
