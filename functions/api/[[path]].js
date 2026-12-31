// ✏️ spell.1yeol.com — 맞춤법 맞추기 / Spelling Quiz / Learn Korean
// Cloudflare Pages Functions API (D1: 공용 kw-analyzer-db, sp_ 접두어 테이블)
// 라우트: /api/*  (functions/api/[[path]].js)
// 로컬 검증은 local_server.py(SQLite)의 동일 계약 구현으로 수행한다.

const SITE_URL = 'https://spell.1yeol.com';
const SITE_NAME = '맞춤법 맞추기 / Spelling Quiz';
const ADSENSE_CLIENT = 'ca-pub-3132562341790872';
const ADSENSE_ENABLED = true;
const ADSENSE_SLOTS = { top: '2917016641', mid: '8907709921', bottom: '7935565724' };

const LANGS = { ko: { prefix: 'ko', count: 115 }, en: { prefix: 'en', count: 115 }, 'ko-learn': { prefix: 'kl', count: 60 } };
const LANG_KEYS = Object.keys(LANGS);
const SCORE_MODES = ['speed', 'survival'];
const MODES_ALL = ['speed', 'survival', 'review'];
const LEADERBOARD_LIMIT = 10;
const DAILY_GOAL = 10;
const QUESTION_MS = 10000;

const RATE_LIMIT_DEFAULT = 60;
const SUGGEST_RATE_DEFAULT = 10;
const PROGRESS_RATE_DEFAULT = 240;
const LOGIN_MAX_FAILS_DEFAULT = 10;
const LOGIN_FAIL_WINDOW_DEFAULT = 900;

const NICKNAME_MIN = 2;
const NICKNAME_MAX = 12;
const PIN_RE = /^\d{4}$/;
const SESSION_COOKIE = 'sp_session';
const SESSION_TTL = 30 * 24 * 3600;
const DEFAULT_SESSION_SECRET = 'spell-dev-session-secret-change-me';

// 관리자 (/admin · /api/admin/*) — 비밀번호는 Pages secret env.SPELL_ADMIN_PASSWORD (8자 이상)
const ADMIN_COOKIE = 'spell_admin';
const ADMIN_SESSION_TTL = 12 * 3600;
const ADMIN_FAIL_MAX_DEFAULT = 10;
const ADMIN_FAIL_WINDOW_DEFAULT = 900;
const ADMIN_FAIL_DELAY_MS_DEFAULT = 400;
const ADMIN_STATUSES = ['new', 'reviewed', 'done', 'rejected'];
const ADMIN_STATUS_LABELS = { new: '대기', reviewed: '검토 중', done: '처리 완료', rejected: '보류' };
const LANG_LABELS = { ko: '한국어 맞춤법', en: 'English Spelling', 'ko-learn': 'Learn Korean' };

const NICKNAME_PROFANITY = [
  '시발', '씨발', '씨팔', '시팔', '개새끼', '새끼', '병신', '지랄', '좆', '좆같', '엿먹',
  '미친놈', '미친년', '개년', '개놈', '니미', '엠창', '창녀', '걸레', '똥개', '꺼져',
  '죽어라', 'ㅅㅂ', 'ㅂㅅ', 'ㅈㄴ', '야동', '섹스', '자위', '강간', '성폭행',
  'fuck', 'shit', 'bitch', 'asshole', 'bastard', 'cunt', 'dick', 'cock', 'pussy',
  'whore', 'slut', 'nigger', 'nigga', 'faggot', 'porn', 'penis', 'vagina', 'boobs', 'motherf',
];
const LINK_RE = /(https?:\/\/|www\.|\b[a-z0-9-]+\.(?:com|net|org|kr|io|co|me|ly|gl|app|dev|xyz|shop|site|link)\b|t\.me\/|bit\.ly|youtu\.be)/i;
const EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/;
const PHONE_RE = /(?<!\d)(?:\+?82[-\s.]?)?0?1[016789][-\s.]?\d{3,4}[-\s.]?\d{4}(?!\d)/;

const JSON_HEADERS = {
  'Content-Type': 'application/json; charset=utf-8',
  'Cache-Control': 'no-store',
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'X-Robots-Tag': 'noindex, nofollow',
};

// ───────────────────────────── 공통 헬퍼 ─────────────────────────────
const enc = new TextEncoder();

function json(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), { status, headers: Object.assign({}, JSON_HEADERS, extraHeaders) });
}
function jsonError(status, code, message, extra = {}) {
  return json(Object.assign({ ok: false, error: code, message }, extra), status);
}
function utcNow() { return new Date().toISOString(); }
function utcIsoBefore(seconds) { return new Date(Date.now() - seconds * 1000).toISOString(); }
function kstDayKey(date = new Date()) { return new Date(date.getTime() + 9 * 3600 * 1000).toISOString().slice(0, 10); }
function kstDayStartIso() {
  const shifted = new Date(Date.now() + 9 * 3600 * 1000);
  const day = shifted.toISOString().slice(0, 10);
  return new Date(day + 'T00:00:00+09:00').toISOString();
}
function shiftDay(day, delta) {
  const p = day.split('-').map(Number);
  const d = new Date(Date.UTC(p[0], p[1] - 1, p[2]));
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
}
function numEnv(env, key, fallback) {
  const n = Number(env && env[key]);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : fallback;
}
function intEnv(env, key, fallback) {
  const n = Number(env && env[key]);
  return Number.isFinite(n) && n >= 0 ? Math.floor(n) : fallback;
}
function flags(env) {
  return {
    score: numEnv(env, 'RATE_LIMIT_PER_HOUR', RATE_LIMIT_DEFAULT),
    suggest: numEnv(env, 'SUGGEST_RATE_PER_HOUR', SUGGEST_RATE_DEFAULT),
    progress: numEnv(env, 'PROGRESS_RATE_PER_HOUR', PROGRESS_RATE_DEFAULT),
    loginMax: numEnv(env, 'LOGIN_MAX_FAILS', LOGIN_MAX_FAILS_DEFAULT),
    loginWindow: numEnv(env, 'LOGIN_FAIL_WINDOW_SEC', LOGIN_FAIL_WINDOW_DEFAULT),
    adminMax: numEnv(env, 'ADMIN_MAX_FAILS', ADMIN_FAIL_MAX_DEFAULT),
    adminWindow: numEnv(env, 'ADMIN_FAIL_WINDOW_SEC', ADMIN_FAIL_WINDOW_DEFAULT),
    adminDelay: intEnv(env, 'ADMIN_FAIL_DELAY_MS', ADMIN_FAIL_DELAY_MS_DEFAULT),
  };
}

async function dbAll(env, sql, params = []) {
  const stmt = env.DB.prepare(sql);
  const bound = params.length ? stmt.bind(...params) : stmt;
  const result = await bound.all();
  return result.results || [];
}
async function dbFirst(env, sql, params = []) {
  const stmt = env.DB.prepare(sql);
  const bound = params.length ? stmt.bind(...params) : stmt;
  return await bound.first();
}
async function dbRun(env, sql, params = []) {
  const stmt = env.DB.prepare(sql);
  const bound = params.length ? stmt.bind(...params) : stmt;
  return await bound.run();
}

async function readBody(request) {
  try {
    const text = await request.text();
    if (!text) return { ok: true, data: {} };
    if (text.length > 20000) return { ok: false, response: jsonError(413, 'too_large', '요청이 너무 커요.') };
    const data = JSON.parse(text);
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      return { ok: false, response: jsonError(400, 'invalid_json', '요청 형식이 올바르지 않아요.') };
    }
    return { ok: true, data };
  } catch (err) {
    return { ok: false, response: jsonError(400, 'invalid_json', '요청 형식이 올바르지 않아요.') };
  }
}

// ───────────────────────────── 문자열·검증 ─────────────────────────────
function normalizeText(raw) {
  if (typeof raw !== 'string') return '';
  return raw.replace(/\s+/g, ' ').trim();
}
function containsProfanity(text) {
  const compact = String(text).toLowerCase().replace(/[\s_-]+/g, '');
  return NICKNAME_PROFANITY.some((w) => compact.indexOf(w) >= 0);
}
function isAllowedNicknameChar(ch) {
  const cp = ch.codePointAt(0);
  if (cp >= 0xAC00 && cp <= 0xD7A3) return true;
  if ((cp >= 0x3131 && cp <= 0x318E) || (cp >= 0x1100 && cp <= 0x11FF)) return true;
  if ((cp >= 65 && cp <= 90) || (cp >= 97 && cp <= 122) || (cp >= 48 && cp <= 57)) return true;
  return cp === 32 || cp === 95 || cp === 45;
}
function validateNickname(raw) {
  if (typeof raw !== 'string') return { code: 'err', reason: 'required', message: '닉네임을 입력해 주세요.' };
  const nick = normalizeText(raw);
  if (!nick) return { code: 'err', reason: 'required', message: '닉네임을 입력해 주세요.' };
  if (nick.length < NICKNAME_MIN || nick.length > NICKNAME_MAX) return { code: 'err', reason: 'length', message: '닉네임은 2~12자로 입력해 주세요.' };
  if (nick.indexOf('@') >= 0) return { code: 'err', reason: 'contact', message: '닉네임에 전화번호를 넣을 수 없어요.' };
  if (LINK_RE.test(nick) || nick.indexOf('/') >= 0 || nick.indexOf(':') >= 0 || nick.indexOf('.') >= 0) {
    return { code: 'err', reason: 'link', message: '닉네임에는 링크를 넣을 수 없어요.' };
  }
  const digits = nick.replace(/\D/g, '');
  if (PHONE_RE.test(nick) || digits.length >= 7 || nick.indexOf('@') >= 0) {
    return { code: 'err', reason: 'contact', message: '닉네임에 전화번호를 넣을 수 없어요.' };
  }
  for (const ch of Array.from(nick)) {
    if (!isAllowedNicknameChar(ch)) return { code: 'err', reason: 'chars', message: '닉네임에는 한글, 영문, 숫자, 공백, _, - 만 사용할 수 있어요.' };
  }
  if (containsProfanity(nick)) return { code: 'err', reason: 'profanity', message: '닉네임에 사용할 수 없는 단어가 들어 있어요.' };
  return { code: 'ok', data: { nickname: nick } };
}
function validatePin(raw) {
  if (typeof raw !== 'string' || !PIN_RE.test(raw)) return { code: 'err', reason: 'pin', message: 'PIN은 숫자 4자리로 입력해 주세요.' };
  return { code: 'ok', data: { pin: raw } };
}
function validateScorePayload(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return { code: 'err', field: 'body', message: '요청 형식이 올바르지 않아요.' };
  const mode = body.mode;
  if (!SCORE_MODES.includes(mode)) return { code: 'err', field: 'mode', message: '게임 모드가 올바르지 않아요.' };
  const lang = body.lang;
  if (!LANG_KEYS.includes(lang)) return { code: 'err', field: 'lang', message: '언어가 올바르지 않아요.' };
  const vals = {};
  for (const f of ['score', 'correct', 'streak']) {
    if (typeof body[f] !== 'number' || !Number.isInteger(body[f])) return { code: 'err', field: f, message: '점수 형식이 올바르지 않아요.' };
    vals[f] = body[f];
  }
  const { score, correct, streak } = vals;
  if (mode === 'speed') {
    if (!(correct >= 0 && correct <= 10)) return { code: 'err', field: 'correct', message: '정답 수 범위가 올바르지 않아요.' };
    if (!(streak >= 0 && streak <= correct)) return { code: 'err', field: 'streak', message: '콤보 범위가 올바르지 않아요.' };
    if (correct > 0 && streak < 1) return { code: 'err', field: 'streak', message: '콤보 범위가 올바르지 않아요.' };
    if (correct === 0) {
      if (score !== 0) return { code: 'err', field: 'score', message: '점수 범위가 올바르지 않아요.' };
    } else if (score < correct * 100 || score > correct * 200) {
      return { code: 'err', field: 'score', message: '점수 범위가 올바르지 않아요.' };
    }
  } else {
    const maxCorrect = LANGS[lang].count;
    if (!(correct >= 0 && correct <= maxCorrect)) return { code: 'err', field: 'correct', message: '정답 수 범위가 올바르지 않아요.' };
    if (streak !== correct) return { code: 'err', field: 'streak', message: '콤보 범위가 올바르지 않아요.' };
    if (correct === 0) {
      if (score !== 0) return { code: 'err', field: 'score', message: '점수 범위가 올바르지 않아요.' };
    } else {
      const mx = correct <= 10 ? (5 * correct * correct + 105 * correct) : (200 * correct - 450);
      if (score < correct * 100 || score > mx) return { code: 'err', field: 'score', message: '점수 범위가 올바르지 않아요.' };
    }
  }
  return { code: 'ok', data: { mode, lang, score, correct, streak } };
}
function validateSuggestion(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return { code: 'err', field: 'body', message: '요청 형식이 올바르지 않아요.' };
  if (!LANG_KEYS.includes(body.lang)) return { code: 'err', field: 'lang', message: '언어가 올바르지 않아요.' };
  if (!['question', 'typo', 'idea'].includes(body.kind)) return { code: 'err', field: 'kind', message: '제보 종류가 올바르지 않아요.' };
  if (typeof body.body !== 'string') return { code: 'err', field: 'body', reason: 'length', message: '10~500자로 입력해 주세요.' };
  let text = body.body.replace(/\r\n/g, '\n').replace(/\r/g, '\n').trim().replace(/\n{3,}/g, '\n\n');
  if (text.length < 10 || text.length > 500) return { code: 'err', field: 'body', reason: 'length', message: '10~500자로 입력해 주세요.' };
  if (EMAIL_RE.test(text) || PHONE_RE.test(text)) return { code: 'err', field: 'body', reason: 'contact', message: '전화번호나 이메일은 넣을 수 없어요.' };
  const digits = text.replace(/[\s\-().+]/g, '');
  if (/\d{8,}/.test(digits)) return { code: 'err', field: 'body', reason: 'contact', message: '전화번호나 이메일은 넣을 수 없어요.' };
  if (LINK_RE.test(text)) return { code: 'err', field: 'body', reason: 'link', message: '링크는 넣을 수 없어요.' };
  if (containsProfanity(text)) return { code: 'err', field: 'body', reason: 'profanity', message: '쓸 수 없는 단어가 들어 있어요.' };
  return { code: 'ok', data: { lang: body.lang, kind: body.kind, body: text } };
}
function validQuestionId(lang, qid) {
  const info = LANGS[lang];
  if (!info || typeof qid !== 'string') return false;
  const m = new RegExp('^' + info.prefix + '-(\\d{3})$').exec(qid);
  if (!m) return false;
  const n = Number(m[1]);
  return n >= 1 && n <= info.count;
}
function validateSync(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return { code: 'err', field: 'body', message: '요청 형식이 올바르지 않아요.' };
  const lang = body.lang;
  if (!LANG_KEYS.includes(lang)) return { code: 'err', field: 'lang', message: '언어가 올바르지 않아요.' };
  const answers = body.answers;
  if (!Array.isArray(answers)) return { code: 'err', field: 'answers', message: '답안 목록이 필요해요.' };
  if (answers.length > 200) return { code: 'err', field: 'answers', message: '한 번에 저장할 수 있는 답안이 너무 많아요.' };
  const cleaned = [];
  for (const a of answers) {
    if (!a || typeof a !== 'object' || Array.isArray(a)) return { code: 'err', field: 'answers', message: '답안 형식이 올바르지 않아요.' };
    if (!validQuestionId(lang, a.questionId)) return { code: 'err', field: 'answers', message: '문제 번호가 올바르지 않아요.' };
    if (typeof a.correct !== 'boolean') return { code: 'err', field: 'answers', message: '정답 여부 형식이 올바르지 않아요.' };
    if (!MODES_ALL.includes(a.mode)) return { code: 'err', field: 'answers', message: '게임 모드가 올바르지 않아요.' };
    cleaned.push({ questionId: a.questionId, correct: a.correct, mode: a.mode });
  }
  return { code: 'ok', data: { lang, answers: cleaned } };
}

// ───────────────────────────── 해시 · 세션 ─────────────────────────────
function bytesToHex(buf) {
  return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, '0')).join('');
}
async function sha256Hex(text) {
  const digest = await crypto.subtle.digest('SHA-256', enc.encode(text));
  return bytesToHex(digest);
}
function b64url(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let s = '';
  for (let i = 0; i < arr.length; i += 1) s += String.fromCharCode(arr[i]);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function b64urlDecode(str) {
  const pad = '='.repeat((4 - (str.length % 4)) % 4);
  const s = atob(str.replace(/-/g, '+').replace(/_/g, '/') + pad);
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i += 1) out[i] = s.charCodeAt(i);
  return out;
}
function timingSafeEqual(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}
async function hmacSign(text, secret) {
  const key = await crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const sig = await crypto.subtle.sign('HMAC', key, enc.encode(text));
  return b64url(new Uint8Array(sig));
}
function sessionSecret(env) {
  return (env && typeof env.SP_SESSION_SECRET === 'string' && env.SP_SESSION_SECRET) ? env.SP_SESSION_SECRET : DEFAULT_SESSION_SECRET;
}
async function makeSessionToken(userId, secret) {
  const now = Math.floor(Date.now() / 1000);
  const payload = JSON.stringify({ uid: userId, exp: now + SESSION_TTL });
  const p64 = b64url(enc.encode(payload));
  const sig = await hmacSign(p64, secret);
  return p64 + '.' + sig;
}
async function verifySessionToken(token, secret) {
  if (typeof token !== 'string' || token.split('.').length !== 2) return null;
  const parts = token.split('.');
  const expect = await hmacSign(parts[0], secret);
  if (!timingSafeEqual(expect, parts[1])) return null;
  try {
    const payload = JSON.parse(new TextDecoder().decode(b64urlDecode(parts[0])));
    if (!payload || !Number.isInteger(payload.uid) || !Number.isInteger(payload.exp)) return null;
    if (payload.exp <= Math.floor(Date.now() / 1000)) return null;
    return payload.uid;
  } catch (err) { return null; }
}
function sessionCookie(token, secure, clear = false) {
  if (clear) return `${SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0`;
  return `${SESSION_COOKIE}=${token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${SESSION_TTL}${secure ? '; Secure' : ''}`;
}
function parseCookies(header) {
  const out = {};
  if (!header) return out;
  header.split(';').forEach((part) => {
    const i = part.indexOf('=');
    if (i > 0) out[part.slice(0, i).trim()] = part.slice(i + 1).trim();
  });
  return out;
}
function publicUser(row) {
  return { id: row.id, nickname: row.nickname, lang: row.lang, createdAt: row.created_at, lastLoginAt: row.last_login_at };
}
async function currentUser(env, cookies) {
  const uid = await verifySessionToken((cookies || {})[SESSION_COOKIE], sessionSecret(env));
  if (uid === null) return null;
  return await dbFirst(env, 'SELECT * FROM sp_users WHERE id = ?', [uid]);
}
function clientKey(clientIp, tag) {
  return sha256Hex(`${clientIp || 'local'}|${tag}`);
}
async function recordRate(env, key, action, limit, windowSec, now) {
  const recent = await dbFirst(env,
    'SELECT COUNT(*) AS n FROM sp_rate_events WHERE client_key = ? AND action = ? AND created_at >= ?',
    [key, action, utcIsoBefore(windowSec)]);
  if (Number(recent ? recent.n : 0) >= limit) return false;
  await dbRun(env, 'DELETE FROM sp_rate_events WHERE created_at < ?', [utcIsoBefore(86400)]);
  await dbRun(env, 'INSERT INTO sp_rate_events (client_key, action, created_at) VALUES (?, ?, ?)', [key, action, now]);
  return true;
}

// ───────────────────────────── 진척 ─────────────────────────────
function computeMastered(correctCount, wrongCount, mode, correct) {
  if (!correct) return 0;
  if (mode === 'review') return 1;
  return (correctCount >= 2 && (correctCount - wrongCount) >= 1) ? 1 : 0;
}
function computeStreak(days, today) {
  if (!days || !days.size) return 0;
  let cur;
  if (days.has(today)) cur = today;
  else if (days.has(shiftDay(today, -1))) cur = shiftDay(today, -1);
  else return 0;
  let n = 0;
  while (days.has(cur)) { n += 1; cur = shiftDay(cur, -1); }
  return n;
}
function accuracyOf(correct, total) {
  return total ? Math.round(correct * 100 / total) : 0;
}
async function progressPayload(env, userRow, lang) {
  const uid = userRow.id;
  const rows = await dbAll(env,
    'SELECT question_id, lang, attempts, correct_count, wrong_count, mastered, last_seen_at FROM sp_progress WHERE user_id = ? AND lang = ? ORDER BY last_seen_at DESC, question_id ASC',
    [uid, lang]);
  const questions = [];
  let correct = 0, wrong = 0, mastered = 0;
  rows.forEach((r) => {
    questions.push({
      questionId: r.question_id, lang: r.lang, attempts: Number(r.attempts),
      correctCount: Number(r.correct_count), wrongCount: Number(r.wrong_count),
      mastered: !!r.mastered, lastSeenAt: r.last_seen_at,
    });
    correct += Number(r.correct_count);
    wrong += Number(r.wrong_count);
    if (r.mastered) mastered += 1;
  });
  const totalAttempts = correct + wrong;
  const xp = correct * 10 + mastered * 15;
  const today = kstDayKey();
  const dayRows = await dbAll(env, 'SELECT day, answers FROM sp_study_days WHERE user_id = ?', [uid]);
  const days = new Set(dayRows.map((d) => d.day));
  let todayAnswered = 0;
  dayRows.forEach((d) => { if (d.day === today) todayAnswered = Number(d.answers); });
  const summary = {
    totalQuestions: LANGS[lang].count, studied: rows.length, mastered, correct, wrong,
    totalAttempts, accuracy: accuracyOf(correct, totalAttempts),
    streakDays: computeStreak(days, today), studyDays: days.size,
    todayAnswered, dailyGoal: DAILY_GOAL,
    xp, level: 1 + Math.floor(xp / 100), xpInto: xp % 100, xpNext: 100,
  };
  const modeRows = await dbAll(env, 'SELECT mode, answers, correct, sessions FROM sp_mode_stats WHERE user_id = ? AND lang = ?', [uid, lang]);
  const order = { speed: 0, survival: 1, review: 2 };
  modeRows.sort((a, b) => (order[a.mode] ?? 9) - (order[b.mode] ?? 9));
  const modes = modeRows.map((r) => ({
    mode: r.mode, answers: Number(r.answers), correct: Number(r.correct),
    accuracy: accuracyOf(Number(r.correct), Number(r.answers)), sessions: Number(r.sessions),
  }));
  return { ok: true, authenticated: true, lang, user: publicUser(userRow), summary, questions, modes };
}

// ───────────────────────────── 랭킹 ─────────────────────────────
function leaderboardScope(mode, lang, period) {
  let sql = 'mode = ? AND lang = ? AND nickname IS NOT NULL AND correct >= 1';
  const params = [mode, lang];
  if (period === 'today') { sql += ' AND created_at >= ?'; params.push(kstDayStartIso()); }
  return { sql, params };
}
async function leaderboardPayload(env, mode, lang, period) {
  const scope = leaderboardScope(mode, lang, period);
  const rows = await dbAll(env,
    'SELECT id, nickname, score, correct, streak, created_at FROM sp_scores WHERE ' + scope.sql + ' ORDER BY score DESC, created_at ASC, id ASC LIMIT ' + LEADERBOARD_LIMIT,
    scope.params);
  const countRow = await dbFirst(env, 'SELECT COUNT(*) AS n FROM sp_scores WHERE ' + scope.sql, scope.params);
  const count = Number(countRow ? countRow.n : 0);
  const entries = [];
  let prevScore = null, prevRank = 0;
  rows.slice(0, LEADERBOARD_LIMIT).forEach((r, i) => {
    const score = Number(r.score);
    const rank = (i > 0 && score === prevScore) ? prevRank : i + 1;
    prevScore = score; prevRank = rank;
    entries.push({ rank, nickname: String(r.nickname), score, correct: Number(r.correct), streak: Number(r.streak), created_at: String(r.created_at) });
  });
  return {
    ok: true, mode, lang, period, limit: LEADERBOARD_LIMIT, entries, count,
    topScore: entries.length ? entries[0].score : null,
    tenthScore: entries.length >= LEADERBOARD_LIMIT ? entries[LEADERBOARD_LIMIT - 1].score : null,
    updatedAt: utcNow(),
  };
}
async function rankInfo(env, mode, lang, score, correct) {
  const scope = leaderboardScope(mode, lang, 'all');
  const countRow = await dbFirst(env, 'SELECT COUNT(*) AS n FROM sp_scores WHERE ' + scope.sql, scope.params);
  const topRow = await dbFirst(env, 'SELECT score FROM sp_scores WHERE ' + scope.sql + ' ORDER BY score DESC, created_at ASC, id ASC LIMIT 1', scope.params);
  const tenthRows = await dbAll(env, 'SELECT score FROM sp_scores WHERE ' + scope.sql + ' ORDER BY score DESC, created_at ASC, id ASC LIMIT 1 OFFSET 9', scope.params);
  const info = {
    eligible: correct >= 1, rank: null, in_top10: false, leaderboardCount: Number(countRow ? countRow.n : 0),
    topScore: topRow ? Number(topRow.score) : null, tenthScore: tenthRows.length ? Number(tenthRows[0].score) : null,
  };
  if (info.eligible) {
    const better = await dbFirst(env, 'SELECT COUNT(*) AS n FROM sp_scores WHERE ' + scope.sql + ' AND score > ?', scope.params.concat([score]));
    info.rank = 1 + Number(better ? better.n : 0);
    info.in_top10 = info.rank <= LEADERBOARD_LIMIT;
  }
  return info;
}

// ───────────────────────────── 관리자 인증 ─────────────────────────────
function adminConfigured(env) {
  return typeof env.SPELL_ADMIN_PASSWORD === 'string' && env.SPELL_ADMIN_PASSWORD.length >= 8;
}
function constantTimeEqualBytes(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a[i] ^ b[i];
  return diff === 0;
}
async function adminPasswordMatches(env, password) {
  if (!adminConfigured(env) || typeof password !== 'string' || !password) return false;
  const [a, b] = await Promise.all([
    crypto.subtle.digest('SHA-256', enc.encode(`spell-admin-pass:${password}`)),
    crypto.subtle.digest('SHA-256', enc.encode(`spell-admin-pass:${env.SPELL_ADMIN_PASSWORD}`)),
  ]);
  return constantTimeEqualBytes(new Uint8Array(a), new Uint8Array(b));
}
async function adminSessionKey(env) {
  const raw = enc.encode(`${env.SPELL_ADMIN_PASSWORD}|spell-admin-session-v1`);
  return crypto.subtle.importKey('raw', raw, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
}
async function createAdminToken(env) {
  const now = Math.floor(Date.now() / 1000);
  const payload = JSON.stringify({ v: 1, sub: 'admin', iat: now, exp: now + ADMIN_SESSION_TTL });
  const p64 = b64url(enc.encode(payload));
  const sig = await crypto.subtle.sign('HMAC', await adminSessionKey(env), enc.encode(p64));
  return p64 + '.' + b64url(new Uint8Array(sig));
}
async function verifyAdminToken(env, token) {
  if (!adminConfigured(env) || typeof token !== 'string' || token.split('.').length !== 2) return null;
  const parts = token.split('.');
  let given;
  try { given = b64urlDecode(parts[1]); } catch (err) { return null; }
  const expected = new Uint8Array(await crypto.subtle.sign('HMAC', await adminSessionKey(env), enc.encode(parts[0])));
  if (!constantTimeEqualBytes(expected, given)) return null;
  try {
    const data = JSON.parse(new TextDecoder().decode(b64urlDecode(parts[0])));
    if (!data || data.sub !== 'admin') return null;
    if (!Number.isFinite(data.exp) || data.exp * 1000 <= Date.now()) return null;
    return data;
  } catch (err) { return null; }
}
function adminSetCookie(secure, token, maxAge) {
  const parts = [`${ADMIN_COOKIE}=${token}`, 'Path=/', 'HttpOnly', 'SameSite=Strict', `Max-Age=${maxAge}`];
  if (secure) parts.push('Secure');
  return parts.join('; ');
}

async function adminLogin(request, env, clientIp, secure) {
  if (!adminConfigured(env)) return jsonError(503, 'admin_not_configured', '관리자 비밀번호가 아직 설정되지 않았어요.');
  const parsed = await readBody(request);
  if (!parsed.ok) return parsed.response;
  const body = parsed.data;
  if (typeof body.website === 'string' && body.website.trim()) return jsonError(400, 'spam', '요청을 처리할 수 없어요.');
  const key = await clientKey(clientIp, 'spell-admin-auth-v1');
  const f = flags(env);
  const recentFail = await dbFirst(env,
    "SELECT COUNT(*) AS n FROM sp_rate_events WHERE client_key = ? AND action = 'admin_login_fail' AND created_at >= ?",
    [key, utcIsoBefore(f.adminWindow)]);
  if (Number(recentFail ? recentFail.n : 0) >= f.adminMax) return jsonError(429, 'too_many_attempts', '로그인 시도가 너무 많아요. 잠시 후 다시 시도해 주세요.');
  const password = typeof body.password === 'string' ? body.password : '';
  if (!password || !(await adminPasswordMatches(env, password))) {
    const now = utcNow();
    await dbRun(env, 'DELETE FROM sp_rate_events WHERE created_at < ?', [utcIsoBefore(86400)]);
    await dbRun(env, "INSERT INTO sp_rate_events (client_key, action, created_at) VALUES (?, 'admin_login_fail', ?)", [key, now]);
    if (f.adminDelay > 0) await new Promise((resolve) => setTimeout(resolve, f.adminDelay));
    return jsonError(401, 'invalid_credentials', '비밀번호가 올바르지 않아요.');
  }
  const token = await createAdminToken(env);
  return json({ ok: true, authenticated: true, expiresIn: ADMIN_SESSION_TTL }, 200, { 'Set-Cookie': adminSetCookie(secure, token, ADMIN_SESSION_TTL) });
}
function adminLogout(secure) {
  return json({ ok: true, authenticated: false, message: '로그아웃했어요.' }, 200, { 'Set-Cookie': adminSetCookie(secure, '', 0) });
}

// ───────────────────────────── 관리자 통계 · 관리 데이터 ─────────────────────────────
function adminPct(correct, answers) {
  return answers > 0 ? Math.round(correct * 100 / answers) : 0;
}
async function adminScalar(env, sql, params = []) {
  const row = await dbFirst(env, sql, params);
  return Number((row && row.n) || 0);
}
function mapWrongRow(r) {
  const attempts = Number(r.attempts || 0);
  const correct = Number(r.correct || 0);
  return {
    questionId: r.question_id, lang: r.lang, attempts, correct,
    wrong: Number(r.wrong || 0), accuracy: adminPct(correct, attempts),
    learners: Number(r.learners || 0), mastered: Number(r.mastered || 0),
  };
}
async function adminStats(env, url) {
  const daysParam = (url.searchParams.get('days') || '14').trim();
  const days = daysParam === '30' ? 30 : 14;
  const today = kstDayKey();
  const dayKeys = [];
  for (let i = days - 1; i >= 0; i -= 1) dayKeys.push(shiftDay(today, -i));
  const firstDay = dayKeys[0];
  const sinceIso = new Date(firstDay + 'T00:00:00+09:00').toISOString();
  const todayIso = kstDayStartIso();
  const weekStart = shiftDay(today, -6);
  const weekStartIso = new Date(weekStart + 'T00:00:00+09:00').toISOString();

  const usersTotal = await adminScalar(env, 'SELECT COUNT(*) AS n FROM sp_users');
  const usersToday = await adminScalar(env, 'SELECT COUNT(*) AS n FROM sp_users WHERE created_at >= ?', [todayIso]);
  const users7d = await adminScalar(env, 'SELECT COUNT(*) AS n FROM sp_users WHERE created_at >= ?', [weekStartIso]);
  const answersToday = await adminScalar(env, 'SELECT COALESCE(SUM(answers), 0) AS n FROM sp_study_days WHERE day = ?', [today]);
  const answers7d = await adminScalar(env, 'SELECT COALESCE(SUM(answers), 0) AS n FROM sp_study_days WHERE day >= ? AND day <= ?', [weekStart, today]);
  const answersTotal = await adminScalar(env, 'SELECT COALESCE(SUM(answers), 0) AS n FROM sp_mode_stats');
  const correctTotal = await adminScalar(env, 'SELECT COALESCE(SUM(correct), 0) AS n FROM sp_mode_stats');
  const openSuggestions = await adminScalar(env, "SELECT COUNT(*) AS n FROM sp_suggestions WHERE status = 'new'");
  const suggestionsTotal = await adminScalar(env, 'SELECT COUNT(*) AS n FROM sp_suggestions');
  const scoresTotal = await adminScalar(env, 'SELECT COUNT(*) AS n FROM sp_scores');
  const scoresToday = await adminScalar(env, 'SELECT COUNT(*) AS n FROM sp_scores WHERE created_at >= ?', [todayIso]);
  const bank = { ko: LANGS.ko.count, en: LANGS.en.count, 'ko-learn': LANGS['ko-learn'].count };
  bank.total = bank.ko + bank.en + bank['ko-learn'];

  const dayMap = {};
  dayKeys.forEach((d) => { dayMap[d] = { day: d, answers: 0, correct: 0, newUsers: 0, scores: 0, hasDaily: false }; });
  const studyRows = await dbAll(env, 'SELECT day, COALESCE(SUM(answers), 0) AS answers FROM sp_study_days WHERE day >= ? AND day <= ? GROUP BY day', [firstDay, today]);
  studyRows.forEach((r) => { if (dayMap[r.day]) dayMap[r.day].answers = Number(r.answers || 0); });
  const dailyRows = await dbAll(env, 'SELECT day, COALESCE(SUM(answers), 0) AS answers, COALESCE(SUM(correct), 0) AS correct FROM sp_daily_stats WHERE day >= ? AND day <= ? GROUP BY day', [firstDay, today]);
  dailyRows.forEach((r) => {
    if (!dayMap[r.day]) return;
    dayMap[r.day].correct = Number(r.correct || 0);
    dayMap[r.day].hasDaily = Number(r.answers || 0) > 0;
  });
  const userRows = await dbAll(env, "SELECT date(created_at, '+9 hours') AS day, COUNT(*) AS n FROM sp_users WHERE created_at >= ? GROUP BY day", [sinceIso]);
  userRows.forEach((r) => { if (dayMap[r.day]) dayMap[r.day].newUsers = Number(r.n || 0); });
  const scoreRows = await dbAll(env, "SELECT date(created_at, '+9 hours') AS day, COUNT(*) AS n FROM sp_scores WHERE created_at >= ? GROUP BY day", [sinceIso]);
  scoreRows.forEach((r) => { if (dayMap[r.day]) dayMap[r.day].scores = Number(r.n || 0); });
  const daily = dayKeys.map((d) => {
    const x = dayMap[d];
    const acc = (x.hasDaily && x.answers > 0) ? adminPct(x.correct, x.answers) : null;
    return { day: x.day, answers: x.answers, correct: x.correct, accuracy: acc, newUsers: x.newUsers, scores: x.scores };
  });

  const langRows = await dbAll(env, 'SELECT lang, COALESCE(SUM(answers), 0) AS answers, COALESCE(SUM(correct), 0) AS correct, COALESCE(SUM(sessions), 0) AS sessions, COUNT(DISTINCT user_id) AS learners FROM sp_mode_stats GROUP BY lang');
  const langPeriodRows = await dbAll(env, 'SELECT lang, COALESCE(SUM(answers), 0) AS answers, COALESCE(SUM(correct), 0) AS correct FROM sp_daily_stats WHERE day >= ? AND day <= ? GROUP BY lang', [firstDay, today]);
  const langUsers = await dbAll(env, 'SELECT lang, COUNT(*) AS n FROM sp_users GROUP BY lang');
  const langScores = await dbAll(env, 'SELECT lang, COUNT(*) AS n, COALESCE(AVG(score), 0) AS avg_score, COALESCE(MAX(score), 0) AS max_score FROM sp_scores GROUP BY lang');
  const byLang = {}, byLangPeriod = {}, byLangUsers = {}, byLangScores = {};
  langRows.forEach((r) => { byLang[r.lang] = r; });
  langPeriodRows.forEach((r) => { byLangPeriod[r.lang] = r; });
  langUsers.forEach((r) => { byLangUsers[r.lang] = r; });
  langScores.forEach((r) => { byLangScores[r.lang] = r; });
  const totalLangAnswers = LANG_KEYS.reduce((sum, k) => sum + Number((byLang[k] && byLang[k].answers) || 0), 0);
  const languages = LANG_KEYS.map((lang) => {
    const r = byLang[lang] || {};
    const p = byLangPeriod[lang] || {};
    const u = byLangUsers[lang] || {};
    const s = byLangScores[lang] || {};
    const answers = Number(r.answers || 0), correct = Number(r.correct || 0);
    const pAnswers = Number(p.answers || 0), pCorrect = Number(p.correct || 0);
    return {
      lang, label: LANG_LABELS[lang] || lang, bankCount: LANGS[lang].count,
      answers, correct, accuracy: adminPct(correct, answers), sessions: Number(r.sessions || 0),
      learners: Number(r.learners || 0), periodAnswers: pAnswers, periodCorrect: pCorrect, periodAccuracy: adminPct(pCorrect, pAnswers),
      share: totalLangAnswers > 0 ? Math.round(answers * 100 / totalLangAnswers) : 0,
      users: Number(u.n || 0), scores: Number(s.n || 0), avgScore: Math.round(Number(s.avg_score || 0)), maxScore: Number(s.max_score || 0),
    };
  });

  const modeRows = await dbAll(env, 'SELECT mode, COALESCE(SUM(answers), 0) AS answers, COALESCE(SUM(correct), 0) AS correct, COALESCE(SUM(sessions), 0) AS sessions FROM sp_mode_stats GROUP BY mode');
  const byMode = {};
  modeRows.forEach((r) => { byMode[r.mode] = r; });
  const playModes = MODES_ALL.map((mode) => {
    const r = byMode[mode] || {};
    const answers = Number(r.answers || 0), correct = Number(r.correct || 0);
    return { mode, answers, correct, accuracy: adminPct(correct, answers), sessions: Number(r.sessions || 0) };
  });

  const wrongRows = await dbAll(env,
    'SELECT question_id, lang, SUM(attempts) AS attempts, SUM(correct_count) AS correct, SUM(wrong_count) AS wrong, SUM(mastered) AS mastered, COUNT(DISTINCT user_id) AS learners ' +
    'FROM sp_progress GROUP BY question_id, lang HAVING SUM(wrong_count) > 0 ORDER BY wrong DESC, attempts DESC, question_id ASC LIMIT 10');
  const stuckRows = await dbAll(env,
    'SELECT question_id, lang, SUM(attempts) AS attempts, SUM(correct_count) AS correct, SUM(wrong_count) AS wrong, SUM(mastered) AS mastered, COUNT(DISTINCT user_id) AS learners ' +
    'FROM sp_progress GROUP BY question_id, lang HAVING SUM(attempts) >= 2 AND SUM(wrong_count) > 0 AND SUM(mastered) = 0 ' +
    'AND (CAST(SUM(correct_count) AS REAL) / SUM(attempts)) < 0.6 ORDER BY (CAST(SUM(correct_count) AS REAL) / SUM(attempts)) ASC, SUM(attempts) DESC LIMIT 5');

  return json({
    ok: true, generatedAt: utcNow(), days,
    summary: {
      users: usersTotal, usersToday, users7d,
      answersToday, answers7d, answersTotal, correctTotal, accuracy: adminPct(correctTotal, answersTotal),
      openSuggestions, suggestionsTotal, bank,
      scoresTotal, scoresToday,
    },
    daily, languages, playModes,
    wrongTop: wrongRows.map(mapWrongRow),
    stuck: stuckRows.map(mapWrongRow),
  });
}

function likeEscape(q) {
  return String(q).replace(/[\\%_]/g, (m) => '\\' + m);
}
async function adminUsers(env, url) {
  const q = (url.searchParams.get('q') || '').trim().slice(0, 40);
  const limitRaw = Number(url.searchParams.get('limit') || 100);
  const limit = Number.isFinite(limitRaw) ? Math.min(Math.max(Math.floor(limitRaw), 1), 200) : 100;
  const params = [];
  let whereSql = '';
  if (q) { whereSql = " WHERE nickname LIKE ? ESCAPE '\\'"; params.push(`%${likeEscape(q)}%`); }
  const total = Number(((await dbFirst(env, 'SELECT COUNT(*) AS n FROM sp_users' + whereSql, params)) || {}).n || 0);
  const rows = await dbAll(env,
    'SELECT u.id, u.nickname, u.lang, u.created_at, u.last_login_at, ' +
    'COALESCE((SELECT SUM(m.answers) FROM sp_mode_stats m WHERE m.user_id = u.id), 0) AS answers, ' +
    'COALESCE((SELECT SUM(m.correct) FROM sp_mode_stats m WHERE m.user_id = u.id), 0) AS correct, ' +
    'COALESCE((SELECT COUNT(*) FROM sp_progress p WHERE p.user_id = u.id AND p.mastered = 1), 0) AS mastered, ' +
    'COALESCE((SELECT MAX(p.last_seen_at) FROM sp_progress p WHERE p.user_id = u.id), NULL) AS last_active ' +
    'FROM sp_users u' + whereSql + ' ORDER BY COALESCE(last_active, u.last_login_at) DESC, u.id DESC LIMIT ' + limit,
    params);
  const daySets = {};
  const ids = rows.map((r) => Number(r.id));
  if (ids.length) {
    const marks = ids.map(() => '?').join(',');
    const dayRows = await dbAll(env, 'SELECT user_id, day FROM sp_study_days WHERE user_id IN (' + marks + ')', ids);
    dayRows.forEach((r) => {
      const uid = Number(r.user_id);
      if (!daySets[uid]) daySets[uid] = new Set();
      daySets[uid].add(r.day);
    });
  }
  const today = kstDayKey();
  const users = rows.map((r) => {
    const answers = Number(r.answers || 0), correct = Number(r.correct || 0);
    const daySet = daySets[Number(r.id)] || new Set();
    return {
      id: Number(r.id), nickname: r.nickname, lang: r.lang, createdAt: r.created_at, lastLoginAt: r.last_login_at,
      lastActiveAt: r.last_active || null, answers, correct, accuracy: adminPct(correct, answers),
      mastered: Number(r.mastered || 0), streakDays: computeStreak(daySet, today), studyDays: daySet.size,
    };
  });
  return json({ ok: true, query: q, total, users });
}

async function adminSuggestions(env, url) {
  const raw = (url.searchParams.get('status') || 'all').trim();
  const status = ADMIN_STATUSES.includes(raw) ? raw : 'all';
  const whereSql = status === 'all' ? '' : ' WHERE status = ?';
  const params = status === 'all' ? [] : [status];
  const rows = await dbAll(env, 'SELECT id, lang, kind, body, created_at, status FROM sp_suggestions' + whereSql + ' ORDER BY created_at DESC, id DESC LIMIT 200', params);
  const counts = { all: 0, new: 0, reviewed: 0, done: 0, rejected: 0 };
  const countRows = await dbAll(env, 'SELECT status, COUNT(*) AS n FROM sp_suggestions GROUP BY status');
  countRows.forEach((r) => {
    const n = Number(r.n || 0);
    if (Object.prototype.hasOwnProperty.call(counts, r.status)) counts[r.status] = n;
    counts.all += n;
  });
  return json({
    ok: true, status, counts,
    suggestions: rows.map((r) => ({
      id: Number(r.id), lang: r.lang, kind: r.kind, body: r.body, createdAt: r.created_at, status: r.status,
      statusLabel: ADMIN_STATUS_LABELS[r.status] || r.status,
    })),
  });
}

async function adminSetSuggestionStatus(request, env, id) {
  const parsed = await readBody(request);
  if (!parsed.ok) return parsed.response;
  const status = parsed.data.status;
  if (!ADMIN_STATUSES.includes(status)) return jsonError(400, 'validation', '상태 값이 올바르지 않아요.', { fields: { status: '상태 값이 올바르지 않아요.' } });
  const row = await dbFirst(env, 'SELECT id FROM sp_suggestions WHERE id = ?', [id]);
  if (!row) return jsonError(404, 'not_found', '제보를 찾을 수 없어요.');
  await dbRun(env, 'UPDATE sp_suggestions SET status = ? WHERE id = ?', [status, id]);
  const label = ADMIN_STATUS_LABELS[status];
  return json({ ok: true, id, status, label, message: `제보 #${id} 상태를 '${label}'(으)로 바꿨어요.` });
}

async function handleAdmin(request, env, url, path, method, clientIp, cookies, secure) {
  if (method === 'POST' && path === '/api/admin/login') return await adminLogin(request, env, clientIp, secure);
  if (method === 'POST' && path === '/api/admin/logout') return adminLogout(secure);
  if (!adminConfigured(env)) return jsonError(503, 'admin_not_configured', '관리자 비밀번호가 아직 설정되지 않았어요.');
  if (method === 'GET' && path === '/api/admin/me') {
    const me = await verifyAdminToken(env, (cookies || {})[ADMIN_COOKIE]);
    return json({ ok: true, authenticated: Boolean(me), expiresAt: me ? new Date(me.exp * 1000).toISOString() : null });
  }
  const session = await verifyAdminToken(env, (cookies || {})[ADMIN_COOKIE]);
  if (!session) return jsonError(401, 'unauthorized', '관리자 로그인이 필요해요.');
  if (method === 'GET' && path === '/api/admin/stats') return await adminStats(env, url);
  if (method === 'GET' && path === '/api/admin/users') return await adminUsers(env, url);
  if (method === 'GET' && path === '/api/admin/suggestions') return await adminSuggestions(env, url);
  let m = path.match(/^\/api\/admin\/suggestions\/(\d+)\/status$/);
  if (m && method === 'POST') return await adminSetSuggestionStatus(request, env, Number(m[1]));
  if (ALL_ADMIN_GET.includes(path) || path.startsWith('/api/admin/suggestions/')) return jsonError(405, 'method_not_allowed', '허용되지 않는 요청 방식이에요.');
  return jsonError(404, 'not_found', '없는 관리자 API 주소예요.');
}
const ALL_ADMIN_GET = ['/api/admin/me', '/api/admin/stats', '/api/admin/users', '/api/admin/suggestions'];

// ───────────────────────────── GET 라우트 ─────────────────────────────
async function handleGet(request, env, url, path, cookies, clientIp) {
  if (path === '/api/health') {
    let dbOk = 'ok';
    try {
      const row = await dbFirst(env, 'SELECT 1 AS ok');
      if (!row || Number(row.ok) !== 1) dbOk = 'error';
    } catch (err) { dbOk = 'error'; }
    return json({ ok: dbOk === 'ok', db: dbOk, runtime: 'cloudflare-pages-functions' });
  }
  if (path === '/api/config') {
    const f = flags(env);
    return json({
      ok: true, siteUrl: SITE_URL, siteName: SITE_NAME,
      adsense: { client: ADSENSE_CLIENT, enabled: ADSENSE_ENABLED, slots: Object.assign({}, ADSENSE_SLOTS) },
      languages: LANG_KEYS, modes: SCORE_MODES, allModes: MODES_ALL,
      questionCounts: { ko: LANGS.ko.count, en: LANGS.en.count, 'ko-learn': LANGS['ko-learn'].count },
      dailyGoal: DAILY_GOAL, questionMs: QUESTION_MS,
      rateLimitPerHour: f.score, suggestRatePerHour: f.suggest, progressRatePerHour: f.progress, loginMaxFails: f.loginMax,
      leaderboard: { limit: LEADERBOARD_LIMIT, periods: ['all', 'today'], modes: SCORE_MODES, languages: LANG_KEYS, nickname: { min: NICKNAME_MIN, max: NICKNAME_MAX } },
      auth: { cookie: SESSION_COOKIE, sessionDays: 30, pinDigits: 4 },
    });
  }
  if (path === '/api/leaderboard') {
    const mode = (url.searchParams.get('mode') || 'speed').trim().toLowerCase() || 'speed';
    if (!SCORE_MODES.includes(mode)) return jsonError(400, 'validation', '게임 모드가 올바르지 않아요.', { fields: { mode: '게임 모드가 올바르지 않아요.' } });
    const lang = (url.searchParams.get('lang') || 'ko').trim().toLowerCase();
    if (!LANG_KEYS.includes(lang)) return jsonError(400, 'validation', '언어가 올바르지 않아요.', { fields: { lang: '언어가 올바르지 않아요.' } });
    const period = (url.searchParams.get('period') || 'all').trim().toLowerCase() || 'all';
    if (period !== 'all' && period !== 'today') return jsonError(400, 'validation', '기간은 all 또는 today 만 가능해요.', { fields: { period: '기간은 all 또는 today 만 가능해요.' } });
    return json(await leaderboardPayload(env, mode, lang, period));
  }
  if (path === '/api/auth/me') {
    const user = await currentUser(env, cookies);
    if (!user) return json({ ok: true, authenticated: false, user: null });
    return json({ ok: true, authenticated: true, user: publicUser(user) });
  }
  if (path === '/api/progress') {
    const user = await currentUser(env, cookies);
    if (!user) return jsonError(401, 'unauthorized', '로그인이 필요해요.');
    const lang = ((url.searchParams.get('lang') || user.lang || 'ko').trim().toLowerCase());
    if (!LANG_KEYS.includes(lang)) return jsonError(400, 'validation', '언어가 올바르지 않아요.', { fields: { lang: '언어가 올바르지 않아요.' } });
    return json(await progressPayload(env, user, lang));
  }
  return jsonError(404, 'not_found', '없는 API 주소예요.');
}

// ───────────────────────────── POST 라우트 ─────────────────────────────
async function createScore(request, env, clientIp) {
  const parsed = await readBody(request);
  if (!parsed.ok) return parsed.response;
  const body = parsed.data;
  if (typeof body.website === 'string' && body.website.trim()) return jsonError(400, 'spam', '요청을 처리할 수 없어요.');
  const v = validateScorePayload(body);
  if (v.code !== 'ok') return jsonError(400, 'validation', v.message, { fields: { [v.field]: v.message } });
  const d = v.data;
  const nickRaw = body.nickname;
  const nickRequested = nickRaw !== undefined && nickRaw !== null && !(typeof nickRaw === 'string' && !normalizeText(nickRaw));
  let nick = null;
  if (nickRequested) {
    const nv = validateNickname(nickRaw);
    if (nv.code !== 'ok') return jsonError(400, 'validation', nv.message, { reason: nv.reason, fields: { nickname: nv.message } });
    nick = nv.data.nickname;
  }
  const eligible = d.correct >= 1;
  const nicknameToStore = (nick && eligible) ? nick : null;
  const key = await clientKey(clientIp, 'spell-v1');
  const f = flags(env);
  const now = utcNow();
  const okRate = await recordRate(env, key, 'score', f.score, 3600, now);
  if (!okRate) return jsonError(429, 'rate_limited', '기록이 너무 많아요. 잠시 후 다시 시도해 주세요.');
  const inserted = await dbRun(env,
    'INSERT INTO sp_scores (mode, lang, nickname, score, correct, streak, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
    [d.mode, d.lang, nicknameToStore, d.score, d.correct, d.streak, now]);
  let newId = (inserted && inserted.meta && typeof inserted.meta.last_row_id === 'number') ? inserted.meta.last_row_id : null;
  if (newId === null) {
    const idRow = await dbFirst(env, 'SELECT last_insert_rowid() AS id');
    newId = idRow ? Number(idRow.id) : null;
  }
  const info = await rankInfo(env, d.mode, d.lang, d.score, d.correct);
  const registered = nicknameToStore !== null;
  const payload = {
    ok: true, id: newId, mode: d.mode, lang: d.lang, score: d.score, correct: d.correct, streak: d.streak,
    eligible, registered, nickname: nicknameToStore, rank: registered ? info.rank : null,
    in_top10: registered ? info.in_top10 : false, leaderboardCount: info.leaderboardCount,
    topScore: info.topScore, tenthScore: info.tenthScore,
    message: registered ? '순위표에 등록했어요.' : (nickRequested ? '순위표 등재 기준에 미달해 통계에만 저장했어요.' : '기록을 저장했어요.'),
  };
  if (nickRequested && !registered) payload.reason = 'not_eligible';
  return json(payload, 201);
}

async function createSuggestion(request, env, clientIp) {
  const parsed = await readBody(request);
  if (!parsed.ok) return parsed.response;
  const body = parsed.data;
  if (typeof body.website === 'string' && body.website.trim()) return jsonError(400, 'spam', '요청을 처리할 수 없어요.');
  const v = validateSuggestion(body);
  if (v.code !== 'ok') return jsonError(400, 'validation', v.message, { reason: v.reason, fields: { [v.field]: v.message } });
  const d = v.data;
  const key = await clientKey(clientIp, 'spell-v1');
  const f = flags(env);
  const now = utcNow();
  const okRate = await recordRate(env, key, 'suggest', f.suggest, 3600, now);
  if (!okRate) return jsonError(429, 'rate_limited', '제보가 너무 많아요. 잠시 후 다시 시도해 주세요.');
  const inserted = await dbRun(env, 'INSERT INTO sp_suggestions (lang, kind, body, created_at) VALUES (?, ?, ?, ?)', [d.lang, d.kind, d.body, now]);
  const newId = (inserted && inserted.meta && typeof inserted.meta.last_row_id === 'number') ? inserted.meta.last_row_id : null;
  return json({ ok: true, id: newId, message: '제보 감사합니다!' }, 201);
}

async function authLogin(request, env, clientIp, secure) {
  const parsed = await readBody(request);
  if (!parsed.ok) return parsed.response;
  const body = parsed.data;
  if (typeof body.website === 'string' && body.website.trim()) return jsonError(400, 'spam', '요청을 처리할 수 없어요.');
  const nv = validateNickname(body.nickname);
  if (nv.code !== 'ok') return jsonError(400, 'validation', nv.message, { reason: nv.reason, fields: { nickname: nv.message } });
  const pv = validatePin(body.pin);
  if (pv.code !== 'ok') return jsonError(400, 'validation', pv.message, { reason: 'pin', fields: { pin: pv.message } });
  const nickname = nv.data.nickname;
  const pin = pv.data.pin;
  const lang = LANG_KEYS.includes(body.lang) ? body.lang : 'ko';
  const key = await clientKey(clientIp, 'spell-auth-v1');
  const f = flags(env);
  const recentFail = await dbFirst(env,
    "SELECT COUNT(*) AS n FROM sp_rate_events WHERE client_key = ? AND action = 'login_fail' AND created_at >= ?",
    [key, utcIsoBefore(f.loginWindow)]);
  if (Number(recentFail ? recentFail.n : 0) >= f.loginMax) return jsonError(429, 'too_many_attempts', '로그인 시도가 너무 많아요. 잠시 후 다시 시도해 주세요.');
  const now = utcNow();
  let user = await dbFirst(env, 'SELECT * FROM sp_users WHERE nickname = ?', [nickname]);
  let created = false;
  if (!user) {
    const salt = bytesToHex(crypto.getRandomValues(new Uint8Array(16)));
    const pinHash = await sha256Hex(salt + ':' + pin);
    const inserted = await dbRun(env,
      'INSERT INTO sp_users (nickname, pin_hash, pin_salt, lang, created_at, last_login_at) VALUES (?, ?, ?, ?, ?, ?)',
      [nickname, pinHash, salt, lang, now, now]);
    const uid = (inserted && inserted.meta && typeof inserted.meta.last_row_id === 'number') ? inserted.meta.last_row_id : null;
    user = await dbFirst(env, 'SELECT * FROM sp_users WHERE id = ?', [uid]);
    created = true;
  } else {
    const attempt = await sha256Hex(user.pin_salt + ':' + pin);
    if (!timingSafeEqual(attempt, user.pin_hash)) {
      await dbRun(env, 'DELETE FROM sp_rate_events WHERE created_at < ?', [utcIsoBefore(86400)]);
      await dbRun(env, "INSERT INTO sp_rate_events (client_key, action, created_at) VALUES (?, 'login_fail', ?)", [key, now]);
      return jsonError(401, 'invalid_credentials', '닉네임 또는 PIN이 맞지 않아요.');
    }
    await dbRun(env, 'UPDATE sp_users SET last_login_at = ? WHERE id = ?', [now, user.id]);
    user = await dbFirst(env, 'SELECT * FROM sp_users WHERE id = ?', [user.id]);
  }
  const token = await makeSessionToken(user.id, sessionSecret(env));
  return json({ ok: true, authenticated: true, created, user: publicUser(user) }, 200, { 'Set-Cookie': sessionCookie(token, secure) });
}

async function progressSync(request, env, cookies, clientIp) {
  const user = await currentUser(env, cookies);
  if (!user) return jsonError(401, 'unauthorized', '로그인이 필요해요.');
  const parsed = await readBody(request);
  if (!parsed.ok) return parsed.response;
  const v = validateSync(parsed.data);
  if (v.code !== 'ok') return jsonError(400, 'validation', v.message, { fields: { [v.field]: v.message } });
  const { lang, answers } = v.data;
  const key = await clientKey(clientIp, 'spell-v1');
  const f = flags(env);
  const now = utcNow();
  const okRate = await recordRate(env, key, 'progress', f.progress, 3600, now);
  if (!okRate) return jsonError(429, 'rate_limited', '요청이 너무 많아요. 잠시 후 다시 시도해 주세요.');
  const today = kstDayKey();
  const uid = user.id;
  for (const a of answers) {
    const row = await dbFirst(env, 'SELECT * FROM sp_progress WHERE user_id = ? AND question_id = ?', [uid, a.questionId]);
    let attempts = row ? Number(row.attempts) : 0;
    let cc = row ? Number(row.correct_count) : 0;
    let wc = row ? Number(row.wrong_count) : 0;
    attempts += 1;
    let mastered;
    if (a.correct) { cc += 1; mastered = computeMastered(cc, wc, a.mode, true); }
    else { wc += 1; mastered = 0; }
    await dbRun(env,
      'INSERT INTO sp_progress (user_id, question_id, lang, attempts, correct_count, wrong_count, mastered, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ' +
      'ON CONFLICT(user_id, question_id) DO UPDATE SET lang = excluded.lang, attempts = excluded.attempts, correct_count = excluded.correct_count, ' +
      'wrong_count = excluded.wrong_count, mastered = excluded.mastered, last_seen_at = excluded.last_seen_at',
      [uid, a.questionId, lang, attempts, cc, wc, mastered, now]);
  }
  if (answers.length) {
    await dbRun(env,
      'INSERT INTO sp_study_days (user_id, day, answers) VALUES (?, ?, ?) ON CONFLICT(user_id, day) DO UPDATE SET answers = answers + excluded.answers',
      [uid, today, answers.length]);
    const groups = {};
    answers.forEach((a) => {
      if (!groups[a.mode]) groups[a.mode] = { answers: 0, correct: 0 };
      groups[a.mode].answers += 1;
      if (a.correct) groups[a.mode].correct += 1;
    });
    for (const mode of Object.keys(groups)) {
      const g = groups[mode];
      await dbRun(env,
        'INSERT INTO sp_mode_stats (user_id, lang, mode, answers, correct, sessions, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?) ' +
        'ON CONFLICT(user_id, lang, mode) DO UPDATE SET answers = answers + excluded.answers, correct = correct + excluded.correct, sessions = sessions + 1, updated_at = excluded.updated_at',
        [uid, lang, mode, g.answers, g.correct, now]);
      await dbRun(env,
        'INSERT INTO sp_daily_stats (day, lang, mode, answers, correct) VALUES (?, ?, ?, ?, ?) ' +
        'ON CONFLICT(day, lang, mode) DO UPDATE SET answers = answers + excluded.answers, correct = correct + excluded.correct',
        [today, lang, mode, g.answers, g.correct]);
    }
  }
  const payload = await progressPayload(env, user, lang);
  payload.synced = answers.length;
  return json(payload);
}

const GET_ROUTES = ['/api/health', '/api/config', '/api/leaderboard', '/api/auth/me', '/api/progress'];
const POST_ROUTES = ['/api/scores', '/api/suggestions', '/api/auth/login', '/api/auth/logout', '/api/progress/sync'];
const ALL_ROUTES = GET_ROUTES.concat(POST_ROUTES);

export async function onRequest(context) {
  const { request, env } = context;
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, '') || '/';
  const method = request.method.toUpperCase();
  if (!env.DB) return jsonError(500, 'db_not_configured', 'D1 데이터베이스 연결이 아직 설정되지 않았어요.');
  try {
    if (method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: { 'Access-Control-Allow-Methods': 'GET,POST,OPTIONS', 'Access-Control-Allow-Headers': 'Content-Type' } });
    }
    const cookies = parseCookies(request.headers.get('Cookie'));
    const clientIp = request.headers.get('CF-Connecting-IP') || 'local';
    const secure = url.protocol === 'https:';
    if (path === '/api/admin' || path.startsWith('/api/admin/')) {
      return await handleAdmin(request, env, url, path, method, clientIp, cookies, secure);
    }
    if (method === 'GET') return await handleGet(request, env, url, path, cookies, clientIp);
    if (method === 'POST') {
      if (path === '/api/scores') return await createScore(request, env, clientIp);
      if (path === '/api/suggestions') return await createSuggestion(request, env, clientIp);
      if (path === '/api/auth/login') return await authLogin(request, env, clientIp, secure);
      if (path === '/api/auth/logout') {
        return json({ ok: true, authenticated: false }, 200, { 'Set-Cookie': sessionCookie('', secure, true) });
      }
      if (path === '/api/progress/sync') return await progressSync(request, env, cookies, clientIp);
      if (GET_ROUTES.includes(path)) return jsonError(405, 'method_not_allowed', '허용되지 않는 요청 방식이에요.');
      return jsonError(404, 'not_found', '없는 API 주소예요.');
    }
    if (ALL_ROUTES.includes(path)) return jsonError(405, 'method_not_allowed', '허용되지 않는 요청 방식이에요.');
    return jsonError(404, 'not_found', '없는 API 주소예요.');
  } catch (err) {
    console.error('spell-1yeol api error', err && err.stack ? err.stack : err);
    return jsonError(500, 'server_error', '서버에서 문제가 생겼어요. 잠시 후 다시 시도해 주세요.');
  }
}
