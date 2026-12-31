/* ✏️ spell.1yeol.com — 관리자 페이지 (/admin) 스크립트
   - 광고 0개 · noindex · 세션 쿠키(HttpOnly) 인증은 서버(/api/admin/*)가 검증
   - PIN 해시/솔트는 API가 아예 내려주지 않으며 화면에도 표시하지 않는다. */
(function () {
  'use strict';

  const LANG_LABELS = { ko: '한국어 맞춤법', en: 'English Spelling', 'ko-learn': 'Learn Korean' };
  const KIND_LABELS = { question: '문제', typo: '오타', idea: '아이디어' };
  const MODE_LABELS = { speed: '스피드', survival: '서바이벌', review: '오답노트 복습' };
  const STATUS_LABELS = { new: '대기', reviewed: '검토 중', done: '처리 완료', rejected: '보류' };
  const STATUS_NEXT = {
    new: ['reviewed', 'done', 'rejected'],
    reviewed: ['done', 'rejected', 'new'],
    done: ['new', 'rejected'],
    rejected: ['done', 'new'],
  };
  const NEXT_LABELS = { new: '대기로', reviewed: '검토 중', done: '처리 완료', rejected: '보류' };

  const state = { tab: 'overview', days: 14, stats: null, users: null, userQuery: '', suggestions: null, suggestStatus: 'all' };
  const bank = {};

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function esc(v) {
    return String(v === null || v === undefined ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function num(n) { const x = Number(n) || 0; return x.toLocaleString('en-US'); }
  function pctText(acc) { return acc === null || acc === undefined ? '–' : Math.round(Number(acc)) + '%'; }
  function dt(iso) {
    const ms = Date.parse(iso);
    if (!Number.isFinite(ms)) return '–';
    const d = new Date(ms + 9 * 3600 * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getUTCFullYear()}.${p(d.getUTCMonth() + 1)}.${p(d.getUTCDate())} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
  }
  function dOnly(iso) {
    const ms = Date.parse(iso);
    if (!Number.isFinite(ms)) return '–';
    const d = new Date(ms + 9 * 3600 * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getUTCFullYear()}.${p(d.getUTCMonth() + 1)}.${p(d.getUTCDate())}`;
  }
  function toast(msg, ms) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = msg; el.hidden = false;
    clearTimeout(toast._t);
    toast._t = setTimeout(() => { el.hidden = true; }, ms || 2400);
  }
  function showError(msg) {
    const el = $('#admin-error');
    if (!el) return;
    if (!msg) { el.hidden = true; el.textContent = ''; return; }
    el.textContent = msg; el.hidden = false;
  }

  async function api(path, opts) {
    const options = Object.assign({ method: 'GET', headers: {}, credentials: 'same-origin' }, opts || {});
    if (options.body !== undefined && typeof options.body !== 'string') {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(options.body);
    }
    const res = await fetch(path, options);
    let data = null;
    try { data = await res.json(); } catch (err) { data = null; }
    if (!res.ok || !data || data.ok === false) {
      const e = new Error((data && data.message) || '요청을 처리하지 못했어요.');
      e.status = res.status; e.code = data && data.error;
      throw e;
    }
    return data;
  }

  // ── 문제 은행(제목·문장 표시용, 정적 파일에서 로드) ──
  async function ensureBanks() {
    if (ensureBanks._done) return;
    ensureBanks._done = true;
    await Promise.all(Object.keys(LANG_LABELS).map(async (lang) => {
      try {
        const res = await fetch('/questions.' + lang + '.js', { credentials: 'same-origin' });
        if (!res.ok) return;
        const text = await res.text();
        const m = text.match(/^\s*window\.SPELL_QUESTIONS\s*=\s*([\s\S]*?);?\s*$/);
        if (!m) return;
        const obj = JSON.parse(m[1]);
        (obj.items || []).forEach((it) => {
          bank[it.id] = { id: it.id, lang, title: it.title || it.id, sentence: it.sentence || '' };
        });
      } catch (err) { /* 문항 제목 없이 ID로 표시 */ }
    }));
  }
  function qTitle(qid) { return (bank[qid] && bank[qid].title) || qid; }
  function qSentence(qid) { return (bank[qid] && bank[qid].sentence) || ''; }

  // ── 인증 ──
  async function checkSession() {
    try {
      const me = await api('/api/admin/me');
      if (me.authenticated) showApp(); else showLogin();
    } catch (err) { showLogin(); }
  }
  function showLogin() {
    $('#login-view').hidden = false;
    $('#app-view').hidden = true;
    $('#btn-logout').hidden = true;
    const pw = $('#admin-password');
    if (pw) { pw.value = ''; setTimeout(() => { try { pw.focus(); } catch (e) { /* ignore */ } }, 30); }
  }
  function showApp() {
    $('#login-view').hidden = true;
    $('#app-view').hidden = false;
    $('#btn-logout').hidden = false;
    switchTab(state.tab);
  }

  function switchTab(tab) {
    state.tab = tab;
    $$('#admin-tabs .chip').forEach((b) => b.classList.toggle('is-active', b.getAttribute('data-tab') === tab));
    ['overview', 'users', 'suggestions'].forEach((t) => {
      const el = $('#tab-' + t);
      if (el) el.hidden = t !== tab;
    });
    showError('');
    if (tab === 'overview') loadOverview();
    else if (tab === 'users') loadUsers();
    else if (tab === 'suggestions') loadSuggestions();
  }

  // ── 통계 개요 ──
  function niceCeil(v) {
    const x = Math.max(1, Number(v) || 0);
    const pow = Math.pow(10, Math.floor(Math.log(x) / Math.LN10));
    const n = x / pow;
    const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
    return Math.max(1, Math.round(step * pow));
  }

  function renderKpis(stats) {
    const s = stats.summary;
    const dailySum = stats.daily.reduce((a, d) => a + d.answers, 0);
    const dailyUsers = stats.daily.reduce((a, d) => a + d.newUsers, 0);
    const b = s.bank;
    const cards = [
      { lab: '가입 회원', val: num(s.users), sub: `오늘 +${num(s.usersToday)} · 7일 +${num(s.users7d)}`, cls: 'is-accent' },
      { lab: '오늘 풀이 수', val: num(s.answersToday), sub: `최근 7일 ${num(s.answers7d)}` },
      { lab: '누적 풀이 수', val: num(s.answersTotal), sub: `정답 ${num(s.correctTotal)}` },
      { lab: '전체 정답률', val: s.answersTotal > 0 ? pctText(s.accuracy) : '–', sub: '누적 답안 기준' },
      { lab: '미처리 제보', val: num(s.openSuggestions), sub: `전체 ${num(s.suggestionsTotal)}건`, cls: s.openSuggestions > 0 ? 'is-alert' : '' },
      { lab: '문제 은행 총계', val: num(b.total), sub: `KO ${num(b.ko)} · EN ${num(b.en)} · Learn Korean ${num(b['ko-learn'])}` },
      { lab: '랭킹 등록', val: num(s.scoresTotal), sub: `오늘 +${num(s.scoresToday)}` },
      { lab: `최근 ${stats.days}일 풀이`, val: num(dailySum), sub: `최근 ${stats.days}일 신규 가입 ${num(dailyUsers)}` },
    ];
    $('#kpi-cards').innerHTML = cards.map((c) => `
      <div class="stat-card ${c.cls || ''}">
        <div class="lab">${esc(c.lab)}</div>
        <div class="val">${esc(c.val)}</div>
        <div class="sub">${esc(c.sub)}</div>
      </div>`).join('');
  }

  function renderDailyChart(daily) {
    const W = 720, H = 250, L = 44, R = 46, T = 16, B = 30;
    const iw = W - L - R, ih = H - T - B;
    const n = Math.max(1, daily.length);
    const maxA = niceCeil(Math.max(1, ...daily.map((d) => d.answers)));
    const slot = iw / n;
    const bw = Math.max(3, Math.min(26, slot * 0.6));
    const parts = [];
    [0, 0.5, 1].forEach((t) => {
      const y = T + ih * (1 - t);
      parts.push(`<line x1="${L}" y1="${y.toFixed(1)}" x2="${W - R}" y2="${y.toFixed(1)}" stroke="#ddd1b8" stroke-width="1" />`);
      parts.push(`<text x="${L - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="10" fill="#6e685c">${num(Math.round(maxA * t))}</text>`);
    });
    [0, 50, 100].forEach((p) => {
      const y = T + ih * (1 - p / 100);
      parts.push(`<text x="${W - R + 6}" y="${(y + 4).toFixed(1)}" font-size="10" fill="#3568b8">${p}%</text>`);
    });
    daily.forEach((d, i) => {
      const h = (d.answers / maxA) * ih;
      const x = L + slot * i + (slot - bw) / 2;
      const y = T + ih - h;
      parts.push(`<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(0, h).toFixed(1)}" rx="3" fill="#d9483b" fill-opacity="0.86"><title>${esc(d.day)} · 풀이 ${num(d.answers)} · 정답률 ${pctText(d.accuracy)}</title></rect>`);
    });
    const pts = [];
    daily.forEach((d, i) => {
      if (d.accuracy === null || d.accuracy === undefined) return;
      pts.push([L + slot * i + slot / 2, T + ih * (1 - Number(d.accuracy) / 100)]);
    });
    if (pts.length >= 2) {
      parts.push(`<polyline points="${pts.map((p) => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ')}" fill="none" stroke="#3568b8" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />`);
    }
    pts.forEach((p) => parts.push(`<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="2.8" fill="#3568b8" />`));
    const stepX = Math.max(1, Math.ceil(n / 7));
    daily.forEach((d, i) => {
      if (i % stepX !== 0 && i !== n - 1) return;
      parts.push(`<text x="${(L + slot * i + slot / 2).toFixed(1)}" y="${H - 10}" text-anchor="middle" font-size="10" fill="#6e685c">${esc(String(d.day).slice(5))}</text>`);
    });
    const hasData = daily.some((d) => d.answers > 0 || (d.accuracy !== null && d.answers > 0));
    $('#daily-chart').innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="일별 풀이 수와 정답률 차트">${parts.join('')}</svg>` +
      (hasData ? '' : '<div class="chart-empty">이 기간에는 아직 풀이 기록이 없어요. 로그인한 사용자가 문제를 풀면 여기에 쌓입니다.</div>');
  }

  function renderGrowthChart(daily) {
    const W = 720, H = 210, L = 44, R = 46, T = 16, B = 30;
    const iw = W - L - R, ih = H - T - B;
    const n = Math.max(1, daily.length);
    const maxV = niceCeil(Math.max(1, ...daily.map((d) => Math.max(d.newUsers, d.scores))));
    const slot = iw / n;
    const bw = Math.max(3, Math.min(22, slot * 0.5));
    const parts = [];
    [0, 0.5, 1].forEach((t) => {
      const y = T + ih * (1 - t);
      parts.push(`<line x1="${L}" y1="${y.toFixed(1)}" x2="${W - R}" y2="${y.toFixed(1)}" stroke="#ddd1b8" stroke-width="1" />`);
      parts.push(`<text x="${L - 6}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="10" fill="#6e685c">${num(Math.round(maxV * t))}</text>`);
    });
    daily.forEach((d, i) => {
      const h = (d.newUsers / maxV) * ih;
      const x = L + slot * i + (slot - bw) / 2;
      const y = T + ih - h;
      parts.push(`<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(0, h).toFixed(1)}" rx="3" fill="#1f8a5c" fill-opacity="0.86"><title>${esc(d.day)} · 신규 가입 ${num(d.newUsers)}</title></rect>`);
    });
    const linePts = daily.map((d, i) => [L + slot * i + slot / 2, T + ih * (1 - d.scores / maxV)]);
    if (linePts.length >= 2) {
      parts.push(`<polyline points="${linePts.map((p) => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ')}" fill="none" stroke="#d8901f" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" />`);
    }
    linePts.forEach((p, i) => parts.push(`<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="2.6" fill="#d8901f"><title>${esc(daily[i].day)} · 랭킹 등록 ${num(daily[i].scores)}</title></circle>`));
    const stepX = Math.max(1, Math.ceil(n / 7));
    daily.forEach((d, i) => {
      if (i % stepX !== 0 && i !== n - 1) return;
      parts.push(`<text x="${(L + slot * i + slot / 2).toFixed(1)}" y="${H - 10}" text-anchor="middle" font-size="10" fill="#6e685c">${esc(String(d.day).slice(5))}</text>`);
    });
    $('#growth-chart').innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="일별 신규 가입과 랭킹 등록 차트">${parts.join('')}</svg>`;
  }

  function renderDailyTable(daily) {
    const todayDay = daily.length ? daily[daily.length - 1].day : '';
    const rows = daily.slice().reverse();
    $('#daily-tbody').innerHTML = rows.map((d) => `
      <tr class="${d.day === todayDay ? 'is-today' : ''}">
        <td>${esc(d.day)}${d.day === todayDay ? ' (오늘)' : ''}</td>
        <td>${num(d.answers)}</td>
        <td>${num(d.correct)}</td>
        <td>${pctText(d.accuracy)}</td>
        <td>${num(d.newUsers)}</td>
        <td>${num(d.scores)}</td>
      </tr>`).join('');
  }

  function renderLangs(stats) {
    $('#lang-cards').innerHTML = stats.languages.map((l) => `
      <div class="lang-card" data-lang="${esc(l.lang)}">
        <h4>${esc(l.label)}</h4>
        <div class="lang-code">${esc(l.lang)} · 문제 ${num(l.bankCount)}문항</div>
        <div class="lang-nums">
          <div><strong>${num(l.answers)}</strong><span>누적 풀이</span></div>
          <div><strong>${l.answers > 0 ? pctText(l.accuracy) : '–'}</strong><span>정답률</span></div>
          <div><strong>${num(l.learners)}</strong><span>학습자</span></div>
        </div>
        <div class="admin-meta">비중 ${num(l.share)}% · 최근 ${stats.days}일 ${num(l.periodAnswers)}답안${l.periodAnswers > 0 ? ' (' + pctText(l.periodAccuracy) + ')' : ''}</div>
        <div class="meter" role="img" aria-label="비중 ${num(l.share)}%"><i style="width:${Math.max(0, Math.min(100, l.share))}%"></i></div>
        <div class="meter meter-acc" style="margin-top:5px;" role="img" aria-label="정답률 ${num(l.accuracy)}%"><i style="width:${l.answers > 0 ? Math.max(0, Math.min(100, l.accuracy)) : 0}%"></i></div>
      </div>`).join('');
    $('#lang-tbody').innerHTML = stats.languages.map((l) => `
      <tr>
        <td>${esc(l.label)} <span class="admin-meta">(${esc(l.lang)})</span></td>
        <td>${num(l.bankCount)}</td>
        <td>${num(l.answers)}</td>
        <td>${l.answers > 0 ? pctText(l.accuracy) : '–'}</td>
        <td>${num(l.share)}%</td>
        <td>${num(l.learners)}</td>
        <td>${num(l.users)}</td>
        <td>${num(l.scores)}</td>
        <td>${l.scores > 0 ? num(l.avgScore) : '–'}</td>
      </tr>`).join('');
    $('#modes-tbody').innerHTML = stats.playModes.map((m) => `
      <tr>
        <td>${esc(MODE_LABELS[m.mode] || m.mode)} <span class="admin-meta">(${esc(m.mode)})</span></td>
        <td>${num(m.answers)}</td>
        <td>${num(m.correct)}</td>
        <td>${m.answers > 0 ? pctText(m.accuracy) : '–'}</td>
        <td>${num(m.sessions)}</td>
      </tr>`).join('');
  }

  function renderWrong(stats) {
    const rows = stats.wrongTop || [];
    if (!rows.length) {
      $('#wrong-tbody').innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--muted);padding:16px;">아직 오답 기록이 없어요. 로그인한 사용자가 틀린 문항이 쌓이면 여기에 표시됩니다.</td></tr>';
    } else {
      $('#wrong-tbody').innerHTML = rows.map((w, i) => `
        <tr data-qid="${esc(w.questionId)}">
          <td>${i + 1}</td>
          <td class="wrap-cell"><strong>${esc(qTitle(w.questionId))}</strong><div class="admin-meta">${esc(w.questionId)} · ${esc(qSentence(w.questionId))}</div></td>
          <td><span class="badge">${esc(w.lang)}</span></td>
          <td>${num(w.attempts)}</td>
          <td>${num(w.wrong)}</td>
          <td>${pctText(w.accuracy)}</td>
          <td>${num(w.mastered)}</td>
        </tr>`).join('');
    }
    const stuck = stats.stuck || [];
    $('#stuck-list').innerHTML = stuck.length ? stuck.map((w) => `
      <div class="admin-item" data-qid="${esc(w.questionId)}">
        <div class="admin-item-head">
          <span class="badge badge-warn">정체</span>
          <span class="badge">${esc(w.lang)}</span>
          <span class="admin-meta">${esc(w.questionId)}</span>
        </div>
        <div class="admin-item-title">${esc(qTitle(w.questionId))}</div>
        <div class="admin-meta">${esc(qSentence(w.questionId))}</div>
        <div class="admin-meta">시도 ${num(w.attempts)} · 정답 ${num(w.correct)} · 오답 ${num(w.wrong)} · 정답률 ${pctText(w.accuracy)} · 학습자 ${num(w.learners)} · 마스터 0</div>
      </div>`).join('') : '<div class="admin-empty">정체 문제가 없어요.</div>';
  }

  async function loadOverview() {
    const panel = $('#tab-overview');
    if (!state.stats) {
      const cards = $('#kpi-cards');
      if (cards) cards.innerHTML = '<div class="admin-empty" style="grid-column:1/-1;">불러오는 중…</div>';
    }
    try {
      const [stats] = await Promise.all([api('/api/admin/stats?days=' + state.days), ensureBanks()]);
      state.stats = stats;
      const badge = $('#suggest-badge');
      if (badge) badge.textContent = stats.summary.openSuggestions ? `(${stats.summary.openSuggestions})` : '';
      const range = $('#chart-range');
      if (range && stats.daily.length) range.textContent = `${stats.daily[0].day} ~ ${stats.daily[stats.daily.length - 1].day} (KST)`;
      $$('#period-toggle .chip').forEach((b) => b.classList.toggle('is-active', Number(b.getAttribute('data-days')) === state.days));
      renderKpis(stats);
      renderDailyChart(stats.daily);
      renderGrowthChart(stats.daily);
      renderDailyTable(stats.daily);
      renderLangs(stats);
      renderWrong(stats);
      panel.hidden = false;
    } catch (err) {
      if (err.status === 401) { showLogin(); return; }
      const cards = $('#kpi-cards');
      if (cards) cards.innerHTML = `<div class="admin-empty" style="grid-column:1/-1;">${esc(err.message)}</div>`;
      showError(err.message);
    }
  }

  // ── 회원 관리 ──
  async function loadUsers() {
    const tbody = $('#users-tbody');
    tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:var(--muted);padding:16px;">불러오는 중…</td></tr>';
    try {
      const params = new URLSearchParams();
      if (state.userQuery) params.set('q', state.userQuery);
      const data = await api('/api/admin/users' + (params.toString() ? '?' + params.toString() : ''));
      state.users = data;
      $('#users-count').textContent = `표시 ${num(data.users.length)}명 / 검색 결과 ${num(data.total)}명`;
      if (!data.users.length) {
        tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:var(--muted);padding:16px;">${state.userQuery ? '검색 결과가 없어요.' : '아직 가입한 회원이 없어요.'}</td></tr>`;
        return;
      }
      tbody.innerHTML = data.users.map((u) => `
        <tr data-uid="${u.id}">
          <td><strong>${esc(u.nickname)}</strong> <span class="admin-meta">#${u.id}</span></td>
          <td>${esc(LANG_LABELS[u.lang] || u.lang)}</td>
          <td>${esc(dOnly(u.createdAt))}</td>
          <td>${num(u.answers)}</td>
          <td>${u.answers > 0 ? pctText(u.accuracy) : '–'}</td>
          <td>${num(u.mastered)}</td>
          <td>${u.streakDays > 0 ? '🔥 ' + num(u.streakDays) + '일' : '0'}</td>
          <td>${esc(dt(u.lastActiveAt || u.lastLoginAt))}</td>
        </tr>`).join('');
    } catch (err) {
      if (err.status === 401) { showLogin(); return; }
      tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:var(--red);padding:16px;">${esc(err.message)}</td></tr>`;
    }
  }

  // ── 제보함 ──
  function renderSuggestions(data) {
    const counts = data.counts || {};
    $$('#suggest-status [data-count]').forEach((el) => {
      const k = el.getAttribute('data-count');
      el.textContent = counts[k] ? `(${counts[k]})` : '';
    });
    const badge = $('#suggest-badge');
    if (badge) badge.textContent = counts.new ? `(${counts.new})` : '';
    $$('#suggest-status .chip').forEach((b) => b.classList.toggle('is-active', b.getAttribute('data-status') === state.suggestStatus));
    const wrap = $('#suggestions-list');
    if (!data.suggestions.length) {
      wrap.innerHTML = '<div class="admin-empty">해당 상태의 제보가 없어요.</div>';
      return;
    }
    wrap.innerHTML = data.suggestions.map((s) => {
      const nexts = STATUS_NEXT[s.status] || [];
      const stCls = s.status === 'new' ? 'badge-new' : s.status === 'done' ? 'badge-ok' : s.status === 'rejected' ? 'badge-danger' : 'badge-warn';
      return `
      <div class="admin-item" data-suggestion="${s.id}">
        <div class="admin-item-head">
          <span class="badge ${stCls}">${esc(STATUS_LABELS[s.status] || s.status)}</span>
          <span class="badge">${esc(LANG_LABELS[s.lang] || s.lang)}</span>
          <span class="badge">${esc(KIND_LABELS[s.kind] || s.kind)}</span>
          <span class="admin-meta">#${s.id} · ${esc(dt(s.createdAt))}</span>
        </div>
        <p class="admin-item-body">${esc(s.body)}</p>
        <div class="admin-item-actions">
          ${nexts.map((n) => `<button type="button" class="btn btn-sm${n === 'done' ? ' btn-primary' : ''}" data-action="set-suggest" data-id="${s.id}" data-status="${n}">${n === 'done' ? '✔ ' : ''}${esc(NEXT_LABELS[n])}</button>`).join('')}
        </div>
      </div>`;
    }).join('');
  }

  async function loadSuggestions() {
    const wrap = $('#suggestions-list');
    wrap.innerHTML = '<div class="admin-empty">불러오는 중…</div>';
    try {
      const data = await api('/api/admin/suggestions?status=' + encodeURIComponent(state.suggestStatus));
      state.suggestions = data;
      renderSuggestions(data);
    } catch (err) {
      if (err.status === 401) { showLogin(); return; }
      wrap.innerHTML = `<div class="admin-empty">${esc(err.message)}</div>`;
    }
  }

  async function setSuggestionStatus(id, status) {
    try {
      const d = await api(`/api/admin/suggestions/${id}/status`, { method: 'POST', body: { status } });
      toast(d.message || '상태를 바꿨어요.');
      await loadSuggestions();
      if (state.stats) { try { state.stats = await api('/api/admin/stats?days=' + state.days); const badge = $('#suggest-badge'); if (badge) badge.textContent = state.stats.summary.openSuggestions ? `(${state.stats.summary.openSuggestions})` : ''; } catch (e) { /* ignore */ } }
    } catch (err) {
      if (err.status === 401) { showLogin(); return; }
      toast(err.message);
    }
  }

  // ── CSV 내보내기 (브라우저 로컬 생성) ──
  function csvCell(v) {
    const s = String(v === null || v === undefined ? '' : v);
    return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }
  function downloadCsv(filename, header, rows) {
    const lines = [header].concat(rows).map((r) => r.map(csvCell).join(','));
    const blob = new Blob(['\uFEFF' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = filename; styleHidden(a);
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => { try { URL.revokeObjectURL(url); } catch (e) { /* ignore */ } }, 2000);
    toast(filename + ' 내려받기 시작');
  }
  function styleHidden(el) { el.style.position = 'fixed'; el.style.left = '-9999px'; }
  function stamp() {
    const d = new Date(Date.now() + 9 * 3600 * 1000);
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getUTCFullYear()}${p(d.getUTCMonth() + 1)}${p(d.getUTCDate())}`;
  }
  function csvDaily() {
    if (!state.stats) { toast('통계를 먼저 불러와 주세요.'); return; }
    downloadCsv(`spell-daily-stats-${stamp()}.csv`,
      ['날짜(KST)', '풀이수', '정답수', '정답률(%)', '신규가입', '랭킹등록'],
      state.stats.daily.map((d) => [d.day, d.answers, d.correct, d.accuracy === null ? '' : d.accuracy, d.newUsers, d.scores]));
  }
  function csvLang() {
    if (!state.stats) { toast('통계를 먼저 불러와 주세요.'); return; }
    downloadCsv(`spell-language-stats-${stamp()}.csv`,
      ['언어', '코드', '문제수', '누적풀이', '정답', '정답률(%)', '비중(%)', '학습자', '가입자', '랭킹등록', '평균점수', '최고점수'],
      state.stats.languages.map((l) => [l.label, l.lang, l.bankCount, l.answers, l.correct, l.answers > 0 ? l.accuracy : '', l.share, l.learners, l.users, l.scores, l.scores > 0 ? l.avgScore : '', l.scores > 0 ? l.maxScore : '']));
  }
  function csvWrong() {
    if (!state.stats) { toast('통계를 먼저 불러와 주세요.'); return; }
    downloadCsv(`spell-wrong-top10-${stamp()}.csv`,
      ['순위', '문항ID', '언어', '문항', '문장', '시도', '정답', '오답', '정답률(%)', '학습자', '마스터'],
      state.stats.wrongTop.map((w, i) => [i + 1, w.questionId, w.lang, qTitle(w.questionId), qSentence(w.questionId), w.attempts, w.correct, w.wrong, w.accuracy, w.learners, w.mastered]));
  }
  function csvUsers() {
    if (!state.users) { toast('회원 목록을 먼저 불러와 주세요.'); return; }
    downloadCsv(`spell-users-${stamp()}.csv`,
      ['ID', '닉네임', '언어', '가입일', '최근활동', '풀이', '정답', '정답률(%)', '마스터', '스트릭(일)', '학습일수'],
      state.users.users.map((u) => [u.id, u.nickname, u.lang, u.createdAt, u.lastActiveAt || u.lastLoginAt, u.answers, u.correct, u.answers > 0 ? u.accuracy : '', u.mastered, u.streakDays, u.studyDays]));
  }
  function csvSuggestions() {
    if (!state.suggestions) { toast('제보 목록을 먼저 불러와 주세요.'); return; }
    downloadCsv(`spell-suggestions-${stamp()}.csv`,
      ['ID', '접수일', '언어', '종류', '상태', '내용'],
      state.suggestions.suggestions.map((s) => [s.id, s.createdAt, s.lang, s.kind, STATUS_LABELS[s.status] || s.status, s.body]));
  }

  // ── 이벤트 ──
  function bind() {
    $('#login-form').addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const errEl = $('#login-error');
      errEl.textContent = '';
      const password = $('#admin-password').value;
      const btn = $('#btn-login');
      btn.disabled = true;
      try {
        await api('/api/admin/login', { method: 'POST', body: { password } });
        $('#admin-password').value = '';
        showApp();
      } catch (err) {
        errEl.textContent = err.message;
      } finally { btn.disabled = false; }
    });
    $('#btn-logout').addEventListener('click', async () => {
      try { await api('/api/admin/logout', { method: 'POST' }); } catch (err) { /* ignore */ }
      state.stats = null; state.users = null; state.suggestions = null;
      showLogin();
    });
    $('#admin-tabs').addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-tab]');
      if (btn) switchTab(btn.getAttribute('data-tab'));
    });
    $('#btn-refresh').addEventListener('click', () => switchTab(state.tab));
    $('#period-toggle').addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-days]');
      if (!btn) return;
      state.days = Number(btn.getAttribute('data-days')) === 30 ? 30 : 14;
      loadOverview();
    });
    $('#suggest-status').addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-status]');
      if (!btn) return;
      state.suggestStatus = btn.getAttribute('data-status');
      loadSuggestions();
    });
    $('#user-search-form').addEventListener('submit', (ev) => {
      ev.preventDefault();
      state.userQuery = ($('#user-search').value || '').trim().slice(0, 40);
      loadUsers();
    });
    $('#csv-daily').addEventListener('click', csvDaily);
    $('#csv-lang').addEventListener('click', csvLang);
    $('#csv-wrong').addEventListener('click', csvWrong);
    $('#csv-users').addEventListener('click', csvUsers);
    $('#csv-suggestions').addEventListener('click', csvSuggestions);
    document.addEventListener('click', (ev) => {
      const btn = ev.target.closest('[data-action="set-suggest"]');
      if (btn) setSuggestionStatus(Number(btn.getAttribute('data-id')), btn.getAttribute('data-status'));
    });
  }

  bind();
  checkSession();
})();
