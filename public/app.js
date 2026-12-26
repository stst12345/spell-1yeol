/* spell.1yeol.com — 맞춤법 맞추기 / Spelling Quiz / Learn Korean
   단일 정적 프런트엔드. 데이터(문제·i18n)는 questions.<lang>.js / i18n.js 에서 window 전역으로 읽는다. */
(function () {
  'use strict';

  var LANG = window.SPELL_LANG;
  var T = window.SPELL_I18N[LANG];
  var PAGE_PATH = window.SPELL_PAGE_PATH || '/';
  var SITE_URL = window.SPELL_SITE_URL || ('https://spell.1yeol.com' + PAGE_PATH);
  var ITEMS = (window.SPELL_QUESTIONS && window.SPELL_QUESTIONS.items) || [];
  var BY_ID = new Map(ITEMS.map(function (q) { return [q.id, q]; }));
  var IS_LEARN = LANG === 'ko-learn';
  var TTS_LANG = LANG === 'en' ? 'en-US' : 'ko-KR';
  var DAILY_GOAL = 10;
  var TIMING = Object.assign({ questionMs: 10000, feedbackMs: 950, tickMs: 100 }, window.SPELL_TIMING || {});
  // 애드센스 (2026-12-26 슬롯 발급·활성화). 퀴즈 중에는 CSS로 모든 광고 영역을 숨긴다.
  var ADSENSE = {
    enabled: true,
    client: 'ca-pub-3132562341790872',
    slots: { top: '2917016641', mid: '8907709921', bottom: '7935565724' }
  };
  var adPushed = {};
  var parkedMidAdIns = null;

  function $(id) { return document.getElementById(id); }
  function fmt(template, vars) {
    return String(template).replace(/\{(\w+)\}/g, function (m, k) { return Object.prototype.hasOwnProperty.call(vars, k) ? String(vars[k]) : m; });
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]; });
  }
  function cap(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
  function shuffle(arr) {
    var a = arr.slice();
    for (var i = a.length - 1; i > 0; i--) {
      var j = Math.floor(Math.random() * (i + 1));
      var t = a[i]; a[i] = a[j]; a[j] = t;
    }
    return a;
  }
  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function dateKey(d) { d = d || new Date(); return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }
  function shiftDateKey(key, delta) {
    var p = key.split('-');
    var d = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    d.setDate(d.getDate() + delta);
    return dateKey(d);
  }

  // ───────────── localStorage ─────────────
  function storeGet(key, fallback) {
    try { var raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; } catch (e) { return fallback; }
  }
  function storeSet(key, val) { try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) { /* ignore */ } }
  function pKey() { return 'spell_progress_v1_' + LANG; }
  function dKey() { return 'spell_days_v1_' + LANG; }
  function mKey() { return 'spell_modes_v1_' + LANG; }
  function bKey() { return 'spell_best_v1_' + LANG; }
  function lastNickKey() { return 'spell_nickname'; }

  function loadLocalProgress() {
    var raw = storeGet(pKey(), {});
    var out = {};
    if (raw && typeof raw === 'object') {
      Object.keys(raw).forEach(function (id) {
        if (!BY_ID.has(id)) return;
        var r = raw[id] || {};
        out[id] = {
          attempts: Number(r.attempts) || 0,
          correctCount: Number(r.correctCount) || 0,
          wrongCount: Number(r.wrongCount) || 0,
          mastered: !!r.mastered,
          lastSeenAt: r.lastSeenAt || ''
        };
      });
    }
    return out;
  }

  function computeMastered(correctCount, wrongCount, mode, correct) {
    if (!correct) return false;
    if (mode === 'review') return true;
    return correctCount >= 2 && (correctCount - wrongCount) >= 1;
  }

  function applyAnswerTo(progress, qid, correct, now, mode) {
    var row = progress[qid] || { attempts: 0, correctCount: 0, wrongCount: 0, mastered: false, lastSeenAt: '' };
    row.attempts += 1;
    if (correct) {
      row.correctCount += 1;
      row.mastered = computeMastered(row.correctCount, row.wrongCount, mode, true);
    } else {
      row.wrongCount += 1;
      row.mastered = false;
    }
    row.lastSeenAt = now;
    progress[qid] = row;
    return row;
  }

  function incLocalDay() {
    var days = storeGet(dKey(), {});
    if (!days || typeof days !== 'object') days = {};
    var today = dateKey();
    days[today] = (Number(days[today]) || 0) + 1;
    storeSet(dKey(), days);
    return days;
  }

  function localStreak(days) {
    var keys = Object.keys(days || {}).filter(function (k) { return Number(days[k]) > 0; });
    if (!keys.length) return 0;
    var set = new Set(keys);
    var today = dateKey();
    var cur = set.has(today) ? today : (set.has(shiftDateKey(today, -1)) ? shiftDateKey(today, -1) : null);
    if (!cur) return 0;
    var n = 0;
    while (set.has(cur)) { n += 1; cur = shiftDateKey(cur, -1); }
    return n;
  }

  function summarize(progress) {
    var correct = 0, wrong = 0, mastered = 0, studied = 0;
    Object.keys(progress || {}).forEach(function (id) {
      if (!BY_ID.has(id)) return;
      var r = progress[id];
      studied += 1;
      correct += Number(r.correctCount) || 0;
      wrong += Number(r.wrongCount) || 0;
      if (r.mastered) mastered += 1;
    });
    var totalAttempts = correct + wrong;
    var xp = correct * 10 + mastered * 15;
    return {
      totalQuestions: ITEMS.length, studied: studied, mastered: mastered, correct: correct, wrong: wrong,
      totalAttempts: totalAttempts,
      accuracy: totalAttempts ? Math.round(correct * 100 / totalAttempts) : 0,
      streakDays: 0, studyDays: 0, todayAnswered: 0, dailyGoal: DAILY_GOAL,
      xp: xp, level: 1 + Math.floor(xp / 100), xpInto: xp % 100, xpNext: 100
    };
  }

  function summarizeLocal() {
    var s = summarize(state.progress);
    var days = storeGet(dKey(), {}) || {};
    s.streakDays = localStreak(days);
    s.studyDays = Object.keys(days).filter(function (k) { return Number(days[k]) > 0; }).length;
    s.todayAnswered = Number(days[dateKey()]) || 0;
    return s;
  }

  function localModesList() {
    var modes = storeGet(mKey(), {}) || {};
    var out = [];
    ['speed', 'survival', 'review'].forEach(function (m) {
      var x = modes[m];
      if (!x || !x.sessions) return;
      var ans = Number(x.answers) || 0;
      out.push({ mode: m, answers: ans, correct: Number(x.correct) || 0, accuracy: ans ? Math.round((Number(x.correct) || 0) * 100 / ans) : 0, sessions: Number(x.sessions) || 0 });
    });
    return out;
  }

  // ───────────── state ─────────────
  var state = {
    user: null, authed: false, source: 'local',
    progress: {}, summary: summarize({}), modes: [],
    screen: 'home',
    lbMode: 'speed', lbPeriod: 'all',
    // game
    mode: null, questions: [], index: 0, score: 0, correct: 0, streak: 0, bestStreak: 0,
    results: [], pending: [], locked: false, timerId: null, feedbackTimer: null,
    qStartedAt: 0, survivalNext: null, lastResult: null, registered: false
  };
  window.__SPELL_STATE__ = state;

  function wrongIds() {
    return Object.keys(state.progress).filter(function (id) {
      var r = state.progress[id];
      return BY_ID.has(id) && r && r.wrongCount > 0 && !r.mastered;
    }).sort(function (a, b) { return String(state.progress[b].lastSeenAt).localeCompare(String(state.progress[a].lastSeenAt)); });
  }
  function masteredIds() {
    return Object.keys(state.progress).filter(function (id) {
      var r = state.progress[id];
      return BY_ID.has(id) && r && r.mastered;
    }).sort(function (a, b) { return String(state.progress[b].lastSeenAt).localeCompare(String(state.progress[a].lastSeenAt)); });
  }

  // ───────────── TTS (Web Speech API · 무료) ─────────────
  var ttsSupported = false;
  function setupTTS() {
    ttsSupported = (typeof window.speechSynthesis !== 'undefined' && window.speechSynthesis !== null &&
      typeof window.SpeechSynthesisUtterance !== 'undefined');
    document.body.classList.toggle('no-tts', !ttsSupported);
  }
  function speak(text) {
    if (!ttsSupported || !text) return;
    try {
      var u = new window.SpeechSynthesisUtterance(text);
      u.lang = TTS_LANG;
      u.rate = IS_LEARN ? 0.82 : 0.95;
      window.speechSynthesis.cancel();
      window.speechSynthesis.speak(u);
    } catch (e) { /* speech unsupported — ignore */ }
  }
  function speechForQuestion(q) {
    var correct = q.options[q.answer];
    var full = q.sentence.replace('___', correct);
    return IS_LEARN ? (correct + '. ' + full) : full;
  }
  function speechForOptions(q) { return q.options.join(', '); }

  // ───────────── 화면 전환 ─────────────
  function showScreen(name) {
    state.screen = name;
    $('home-screen').hidden = name !== 'home';
    $('game-screen').hidden = name !== 'game';
    $('result-screen').hidden = name !== 'result';
    document.body.dataset.screen = name;
    if (name === 'result') revealMidAd();
    try { window.scrollTo(0, 0); } catch (e) { /* ignore */ }
  }

  // ───────────── 애드센스 ─────────────
  // 슬롯 ID는 ins의 data-ad-slot에 이미 박혀 있고, 설정값으로 한 번 더 맞춘다.
  function pushAd(wrap) {
    if (!ADSENSE.enabled || !wrap) return;
    var unit = wrap.dataset.spellAd;
    if (!unit || adPushed[unit]) return;
    if (!wrap.querySelector('ins.adsbygoogle')) return;
    adPushed[unit] = true;
    try { (window.adsbygoogle = window.adsbygoogle || []).push({}); } catch (e) { /* ignore */ }
  }
  function setupAds() {
    document.querySelectorAll('.ad-wrap').forEach(function (wrap) {
      var unit = wrap.dataset.spellAd;
      var ins = wrap.querySelector('ins.adsbygoogle');
      if (ins && ADSENSE.slots[unit]) ins.setAttribute('data-ad-slot', ADSENSE.slots[unit]);
    });
    if (!ADSENSE.enabled) return;
    document.body.classList.add('ads-enabled');
    // 결과 화면 전용(mid) 인아티클은 숨은 상태에서 push하면 0 크기로 처리되므로
    // DOM에서 잠시 떼어 두었다가 결과 화면에서 다시 붙이고 push한다.
    var midWrap = document.querySelector('.ad-wrap[data-spell-ad="mid"]');
    var midIns = midWrap && midWrap.querySelector('ins.adsbygoogle');
    if (midIns && midIns.parentNode) {
      parkedMidAdIns = midIns;
      midIns.parentNode.removeChild(midIns);
    }
    document.querySelectorAll('.ad-wrap').forEach(function (wrap) {
      if (wrap.dataset.spellAd !== 'mid') pushAd(wrap);
    });
  }
  function revealMidAd() {
    if (!ADSENSE.enabled) return;
    var midWrap = document.querySelector('.ad-wrap[data-spell-ad="mid"]');
    if (!midWrap) return;
    if (parkedMidAdIns && !parkedMidAdIns.parentNode) {
      midWrap.appendChild(parkedMidAdIns);
      parkedMidAdIns = null;
    }
    pushAd(midWrap);
  }

  function modeTitle(m) { return m === 'speed' ? T.modeSpeedTitle : m === 'survival' ? T.modeSurvivalTitle : T.modeReviewTitle; }

  // ───────────── 홈 렌더 ─────────────
  function renderHome() {
    var s = state.summary || {};
    var today = Math.max(0, Number(s.todayAnswered) || 0);
    $('goal-count').textContent = fmt(T.dailyGoalCount, { n: today, goal: DAILY_GOAL });
    var pct = Math.min(100, Math.round(today * 100 / DAILY_GOAL));
    $('goal-fill').style.width = pct + '%';
    $('goal-progress').setAttribute('aria-valuenow', String(Math.min(DAILY_GOAL, today)));
    $('goal-done').hidden = today < DAILY_GOAL;
    $('streak-value').textContent = '🔥 ' + (Number(s.streakDays) || 0);
    $('level-value').textContent = 'Lv.' + (Number(s.level) || 1) + ' · ' + (Number(s.xp) || 0) + ' XP';

    var wc = wrongIds().length;
    var pill = $('home-review-pill');
    pill.textContent = fmt(T.reviewWaiting, { n: wc }); pill.hidden = wc === 0;
    $('review-priority-note').hidden = wc === 0;
    var badge = $('review-badge');
    badge.textContent = fmt(T.reviewWaiting, { n: wc }); badge.hidden = wc === 0;
    var rb = $('mode-review');
    if (wc === 0) { rb.setAttribute('aria-disabled', 'true'); $('mode-review-desc').textContent = T.modeReviewEmpty; }
    else { rb.removeAttribute('aria-disabled'); $('mode-review-desc').textContent = T.modeReviewDesc; }

    var best = storeGet(bKey(), {}) || {};
    $('best-speed').textContent = best.speed ? fmt(T.bestSpeed, { score: best.speed.score }) : '';
    $('best-survival').textContent = best.survival ? fmt(T.bestSurvival, { n: best.survival.correct }) : '';
    $('best-review').textContent = best.review ? fmt(T.bestReview, { correct: best.review.correct, total: best.review.total }) : '';
  }

  // ───────────── 랭킹 ─────────────
  function fetchLeaderboard(mode, period) {
    var url = '/api/leaderboard?mode=' + encodeURIComponent(mode) + '&lang=' + encodeURIComponent(LANG) + '&period=' + encodeURIComponent(period);
    return fetch(url, { headers: { Accept: 'application/json' } }).then(function (res) {
      if (!res.ok) throw new Error('leaderboard');
      return res.json();
    });
  }
  function renderLbList(listEl, entries, emptyEl, metaEl, count) {
    listEl.innerHTML = '';
    if (!entries || !entries.length) { if (emptyEl) emptyEl.hidden = false; if (metaEl) metaEl.textContent = ''; return; }
    if (emptyEl) emptyEl.hidden = true;
    entries.forEach(function (e) {
      var li = document.createElement('li');
      var rank = document.createElement('span'); rank.className = 'lb-rank'; rank.textContent = LANG === 'ko' ? (e.rank + '위') : ('#' + e.rank);
      var mid = document.createElement('span'); mid.className = 'lb-nick'; mid.textContent = e.nickname;
      var sub = document.createElement('span'); sub.className = 'lb-sub'; sub.textContent = fmt(T.lbCorrect, { correct: e.correct });
      mid.appendChild(sub);
      var sc = document.createElement('span'); sc.className = 'lb-score'; sc.textContent = fmt(T.lbScore, { score: e.score });
      li.appendChild(rank); li.appendChild(mid); li.appendChild(sc);
      listEl.appendChild(li);
    });
    if (metaEl) metaEl.textContent = fmt(T.lbCount, { n: count });
  }
  function loadLeaderboard() {
    var mode = state.lbMode, period = state.lbPeriod;
    var list = $('lb-list'), empty = $('lb-empty'), meta = $('lb-meta');
    list.innerHTML = '<li class="lb-loading">' + esc(T.lbLoading) + '</li>'; empty.hidden = true; meta.textContent = '';
    fetchLeaderboard(mode, period).then(function (data) {
      if (state.lbMode !== mode || state.lbPeriod !== period) return;
      renderLbList(list, data.entries, empty, meta, data.count);
    }).catch(function () { list.innerHTML = ''; empty.hidden = true; meta.textContent = T.lbError; });
  }
  function loadResultLeaderboard(mode) {
    var lbMode = mode === 'survival' ? 'survival' : 'speed';
    var list = $('lb-list-result'), empty = $('lb-empty-result');
    list.innerHTML = '<li class="lb-loading">' + esc(T.lbLoading) + '</li>'; empty.hidden = true;
    fetchLeaderboard(lbMode, 'all').then(function (data) {
      renderLbList(list, data.entries, empty, null, data.count);
    }).catch(function () { list.innerHTML = ''; empty.hidden = true; });
  }

  // ───────────── 게임 ─────────────
  function pickSpeedQuestions() {
    var wrong = shuffle(wrongIds().filter(function (id) { return BY_ID.has(id); })).slice(0, 3);
    var picked = new Set(wrong);
    var order = wrong.slice();
    var unseen = shuffle(ITEMS.filter(function (q) { return !picked.has(q.id) && !state.progress[q.id]; }).map(function (q) { return q.id; }));
    var seen = shuffle(ITEMS.filter(function (q) { return !picked.has(q.id) && state.progress[q.id]; }).map(function (q) { return q.id; }));
    unseen.concat(seen).forEach(function (id) {
      if (order.length >= 10) return;
      if (!picked.has(id)) { picked.add(id); order.push(id); }
    });
    return order.slice(0, 10).map(function (id) { return BY_ID.get(id); }).filter(Boolean);
  }
  function makeSurvivalQueue() {
    var wrong = shuffle(wrongIds().filter(function (id) { return BY_ID.has(id); })).slice(0, 3);
    var picked = new Set(wrong);
    var queue = wrong.slice();
    shuffle(ITEMS.map(function (q) { return q.id; })).forEach(function (id) {
      if (!picked.has(id)) { picked.add(id); queue.push(id); }
    });
    return function next() {
      if (!queue.length) queue = shuffle(ITEMS.map(function (q) { return q.id; }));
      var id = queue.shift();
      return BY_ID.get(id) || null;
    };
  }

  function startMode(mode) {
    clearTimers();
    if (mode === 'review') {
      var ids = shuffle(wrongIds());
      if (!ids.length) { showToast(T.modeReviewEmpty); return; }
      state.questions = ids.map(function (id) { return BY_ID.get(id); });
    } else if (mode === 'speed') {
      state.questions = pickSpeedQuestions();
    } else if (mode === 'survival') {
      state.survivalNext = makeSurvivalQueue();
      state.questions = [];
      var first = state.survivalNext();
      if (first) state.questions.push(first);
    } else { return; }
    if (!state.questions.length) return;
    state.mode = mode; state.index = 0; state.score = 0; state.correct = 0;
    state.streak = 0; state.bestStreak = 0; state.results = []; state.pending = [];
    state.locked = false; state.lastResult = null; state.registered = false;
    showScreen('game');
    renderQuestion();
  }

  function renderQuestion() {
    clearTimers();
    var q = state.questions[state.index];
    if (!q) { finishGame(); return; }
    state.locked = false;
    state.qStartedAt = (window.performance && performance.now) ? performance.now() : Date.now();
    var fb = $('feedback'); fb.hidden = true;
    $('feedback-title').textContent = ''; $('feedback-answer').textContent = '';
    $('feedback-rom').hidden = true; $('feedback-rom').textContent = ''; $('feedback-tip').textContent = '';
    $('q-category').textContent = q.category;
    $('q-instruction').textContent = T.chooseCorrect;
    renderSentence($('q-sentence'), q.sentence, q.options[q.answer], false);
    if (IS_LEARN && q.translation) { $('q-sub').hidden = false; $('q-sub').textContent = q.translation; }
    else { $('q-sub').hidden = true; $('q-sub').textContent = ''; }
    var opts = $('options'); opts.innerHTML = '';
    q.options.forEach(function (text, i) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'option-btn'; b.dataset.index = String(i); b.textContent = text;
      opts.appendChild(b);
    });
    $('game-mode-label').textContent = modeTitle(state.mode);
    $('game-score').textContent = String(state.score);
    $('game-streak').textContent = String(state.streak);
    if (state.mode === 'survival') $('game-progress').textContent = fmt(T.survivalProgress, { n: state.index + 1 });
    else $('game-progress').textContent = (state.index + 1) + ' / ' + state.questions.length;
    var timed = state.mode !== 'review';
    $('game-timer-label').hidden = !timed;
    $('timer-track').hidden = !timed;
    $('game-streak-wrap').hidden = !timed;
    if (timed) {
      $('timer-fill').style.width = '100%'; $('timer-fill').classList.remove('low');
      $('game-timer').textContent = (TIMING.questionMs / 1000).toFixed(1);
      startTimer();
    }
    $('btn-speak-prompt').hidden = !ttsSupported;
    $('btn-speak-answer').hidden = !ttsSupported;
  }

  function renderSentence(el, sentence, correct, reveal) {
    el.innerHTML = '';
    var parts = String(sentence).split('___');
    el.appendChild(document.createTextNode(parts[0] || ''));
    var span = document.createElement('span');
    span.className = 'blank';
    span.textContent = reveal ? correct : '?';
    if (reveal) { span.style.borderBottomColor = 'var(--green)'; span.style.color = 'var(--green)'; }
    el.appendChild(span);
    el.appendChild(document.createTextNode(parts[1] || ''));
  }

  function startTimer() {
    var started = state.qStartedAt;
    function tick() {
      if (state.locked || state.screen !== 'game') return;
      var remain = Math.max(0, TIMING.questionMs - (nowMs() - started));
      $('game-timer').textContent = (remain / 1000).toFixed(1);
      var pct = Math.max(0, Math.min(100, remain * 100 / TIMING.questionMs));
      $('timer-fill').style.width = pct + '%';
      $('timer-fill').classList.toggle('low', remain <= 3000);
      if (remain <= 0) { stopTimer(); handleAnswer(-1); }
    }
    tick();
    state.timerId = setInterval(tick, TIMING.tickMs);
  }
  function nowMs() { return (window.performance && performance.now) ? performance.now() : Date.now(); }
  function stopTimer() { if (state.timerId) { clearInterval(state.timerId); state.timerId = null; } }
  function clearTimers() {
    stopTimer();
    if (state.feedbackTimer) { clearTimeout(state.feedbackTimer); state.feedbackTimer = null; }
  }

  function handleAnswer(idx) {
    if (state.locked || state.screen !== 'game') return;
    state.locked = true;
    stopTimer();
    var q = state.questions[state.index];
    if (!q) return;
    var remain = Math.max(0, TIMING.questionMs - (nowMs() - state.qStartedAt));
    var correct = idx === q.answer;
    if (correct) {
      state.correct += 1; state.streak += 1;
      if (state.streak > state.bestStreak) state.bestStreak = state.streak;
      if (state.mode === 'speed') state.score += 100 + Math.min(100, Math.max(0, Math.round(remain / 100)));
      else if (state.mode === 'survival') state.score += 100 + 10 * Math.min(state.streak, 10);
      else state.score += 100;
    } else {
      state.streak = 0;
    }
    state.results.push({ questionId: q.id, correct: correct, mode: state.mode });
    state.pending.push({ questionId: q.id, correct: correct, mode: state.mode });
    applyAnswerTo(state.progress, q.id, correct, new Date().toISOString(), state.mode);
    if (state.authed) {
      var base = state.summary || {};
      var s = summarize(state.progress);
      s.streakDays = Number(base.streakDays) || 0;
      s.studyDays = Number(base.studyDays) || 0;
      s.todayAnswered = (Number(base.todayAnswered) || 0) + 1;
      state.summary = s;
    } else {
      storeSet(pKey(), state.progress);
      incLocalDay();
      state.summary = summarizeLocal();
    }
    Array.prototype.forEach.call(document.querySelectorAll('#options .option-btn'), function (b, i) {
      b.disabled = true;
      if (i === q.answer) b.classList.add('correct');
      else if (i === idx) b.classList.add('wrong');
    });
    $('game-score').textContent = String(state.score);
    $('game-streak').textContent = String(state.streak);
    var fb = $('feedback'); fb.hidden = false;
    var title = $('feedback-title');
    title.className = 'feedback-title ' + (correct ? 'correct' : 'wrong');
    title.textContent = correct ? T.correctFeedback : fmt(idx < 0 ? T.timeUpFeedback : T.wrongFeedback, { answer: q.options[q.answer] });
    renderSentence($('feedback-answer'), q.sentence, q.options[q.answer], true);
    if (IS_LEARN) {
      $('feedback-rom').hidden = false;
      $('feedback-rom').textContent = fmt(T.romanizationLabel, {}) + ': ' + q.romanization + ' (' + q.romanizationFull + ') · ' +
        T.meaningLabel + ': ' + q.meaning + ' · ' + T.translationLabel + ': ' + q.translation;
    }
    $('feedback-tip').textContent = T.tipLabel + ': ' + q.tip;
    $('btn-speak-answer').hidden = !ttsSupported;
    state.feedbackTimer = setTimeout(function () { state.feedbackTimer = null; advance(); }, TIMING.feedbackMs);
  }

  function advance() {
    if (state.screen !== 'game') return;
    var last = state.results[state.results.length - 1];
    if (state.mode === 'survival') {
      if (last && !last.correct) { finishGame(); return; }
      if (state.correct >= ITEMS.length) { finishGame(); return; }
      var nextQ = state.survivalNext ? state.survivalNext() : null;
      if (!nextQ) { finishGame(); return; }
      state.questions.push(nextQ);
      state.index += 1;
    } else {
      state.index += 1;
      if (state.index >= state.questions.length) { finishGame(); return; }
    }
    renderQuestion();
  }

  function gradeFor(mode, correct, total) {
    if (mode === 'survival') {
      return correct >= 25 ? 'master' : correct >= 15 ? 'expert' : correct >= 8 ? 'good' : correct >= 4 ? 'rookie' : 'beginner';
    }
    var ratio = total ? correct / total : 0;
    return ratio >= 1 ? 'master' : ratio >= 0.9 ? 'expert' : ratio >= 0.7 ? 'good' : ratio >= 0.5 ? 'rookie' : 'beginner';
  }

  function finishGame() {
    clearTimers();
    var mode = state.mode;
    var answers = state.results.length;
    var correct = state.correct;
    var total = mode === 'survival' ? answers : state.questions.length;
    var accuracy = answers ? Math.round(correct * 100 / answers) : 0;
    var best = storeGet(bKey(), {}) || {};
    if (mode === 'speed') { if (!best.speed || state.score > best.speed.score) best.speed = { score: state.score, correct: correct, total: total }; }
    else if (mode === 'survival') { if (!best.survival || correct > best.survival.correct) best.survival = { correct: correct, score: state.score }; }
    else { best.review = { correct: correct, total: total }; }
    storeSet(bKey(), best);
    if (!state.authed) {
      var modes = storeGet(mKey(), {}) || {};
      var cur = modes[mode] || { sessions: 0, answers: 0, correct: 0 };
      cur.sessions += 1; cur.answers += answers; cur.correct += correct;
      modes[mode] = cur;
      storeSet(mKey(), modes);
      state.modes = localModesList();
      state.summary = summarizeLocal();
    } else {
      var s = summarize(state.progress);
      s.streakDays = Number(state.summary.streakDays) || 0;
      s.studyDays = Number(state.summary.studyDays) || 0;
      s.todayAnswered = Number(state.summary.todayAnswered) || 0;
      state.summary = s;
    }
    state.lastResult = { mode: mode, score: state.score, correct: correct, total: total, accuracy: accuracy, bestStreak: state.bestStreak, answers: answers };
    showScreen('result');
    renderResult(state.lastResult);
    loadResultLeaderboard(mode);
    if (state.authed) syncProgress();
  }

  function quitGame() {
    clearTimers();
    state.locked = true;
    if (state.authed && state.pending.length) syncProgress();
    showScreen('home');
    renderHome();
    loadLeaderboard();
  }

  // ───────────── 결과 ─────────────
  function renderResult(r) {
    var g = gradeFor(r.mode, r.correct, r.total);
    var gk = 'grade' + cap(g);
    $('result-mode').textContent = r.mode === 'speed' ? T.resultTitleSpeed : r.mode === 'survival' ? T.resultTitleSurvival : T.resultTitleReview;
    $('grade-badge').dataset.grade = g;
    $('grade-name').textContent = T[gk];
    $('grade-desc').textContent = T[gk + 'Desc'];
    $('result-score').textContent = String(r.score);
    $('result-score-unit').textContent = LANG === 'ko' ? '점' : 'pts';
    $('result-correct').textContent = r.mode === 'survival' ? String(r.correct) : (r.correct + ' / ' + r.total);
    $('result-accuracy').textContent = r.accuracy + '%';
    $('result-streak').textContent = String(r.bestStreak);
    $('copy-msg').textContent = '';
    var msg = $('register-msg'); msg.className = 'register-msg'; msg.textContent = '';
    var form = $('register-form'); if (form && form.reset) form.reset();
    $('btn-register').disabled = false; $('register-nickname').disabled = false;
    var lastNick = '';
    try { lastNick = localStorage.getItem(lastNickKey()) || ''; } catch (e) { lastNick = ''; }
    $('register-nickname').value = state.user ? state.user.nickname : lastNick;
    var canRank = r.mode !== 'review';
    var eligible = canRank && r.correct >= 1;
    $('register-box').hidden = !eligible;
    var note = $('register-note');
    if (canRank && !eligible) { note.hidden = false; note.textContent = T.registerNeedOne; }
    else if (!canRank) { note.hidden = false; note.textContent = T.registerReviewNote; }
    else { note.hidden = true; note.textContent = ''; }
    var wc = wrongIds().length;
    var brw = $('btn-review-wrong');
    if (wc > 0) { brw.hidden = false; brw.textContent = fmt(T.btnReviewWrong, { n: wc }); } else { brw.hidden = true; }
    try { drawResultCard(r); } catch (e) { /* canvas may be unsupported */ }
  }

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }
  var FONT_STACK = '"Noto Sans CJK KR", "Noto Sans KR", "Apple SD Gothic Neo", "Malgun Gothic", "Segoe UI", sans-serif';

  function drawResultCard(r) {
    var c = $('result-canvas');
    if (!c || !c.getContext) return null;
    var ctx = c.getContext('2d');
    var W = c.width, H = c.height;
    ctx.fillStyle = '#f7f1e3'; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = '#ece1c8'; ctx.lineWidth = 2;
    for (var y = 170; y < H; y += 58) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }
    ctx.strokeStyle = '#f0c4bd'; ctx.lineWidth = 6;
    ctx.beginPath(); ctx.moveTo(92, 0); ctx.lineTo(92, H); ctx.stroke();

    ctx.textBaseline = 'middle'; ctx.textAlign = 'left';
    ctx.fillStyle = '#2b2a4c'; roundRect(ctx, 132, 64, 430, 72, 36); ctx.fill();
    ctx.fillStyle = '#f7f1e3'; ctx.font = '700 32px ' + FONT_STACK;
    ctx.fillText('spell.1yeol.com', 158, 101);

    var brand = LANG === 'ko' ? '맞춤법 맞추기' : (LANG === 'en' ? 'Spelling Quiz' : 'Learn Korean Quiz');
    ctx.fillStyle = '#2b2a4c'; ctx.font = '800 60px ' + FONT_STACK;
    ctx.fillText(brand, 132, 212);
    ctx.fillStyle = '#6e685c'; ctx.font = '600 28px ' + FONT_STACK;
    var modeLine = r.mode === 'speed' ? T.resultTitleSpeed : r.mode === 'survival' ? T.resultTitleSurvival : T.resultTitleReview;
    ctx.fillText(modeLine, 134, 268);

    var g = gradeFor(r.mode, r.correct, r.total);
    var gk = 'grade' + cap(g);
    var colors = { master: '#ffe08a', expert: '#ffe9c4', good: '#e6f6ee', rookie: '#fff3d6', beginner: '#fdeae7' };
    ctx.fillStyle = colors[g] || '#fff3d6';
    roundRect(ctx, 132, 322, 560, 84, 42); ctx.fill();
    ctx.strokeStyle = '#2b2a4c'; ctx.lineWidth = 4; roundRect(ctx, 132, 322, 560, 84, 42); ctx.stroke();
    ctx.fillStyle = '#2b2a4c';
    var gname = T[gk];
    var gsize = 44;
    ctx.font = '800 ' + gsize + 'px ' + FONT_STACK;
    while (ctx.measureText(gname).width > 480 && gsize > 24) { gsize -= 2; ctx.font = '800 ' + gsize + 'px ' + FONT_STACK; }
    ctx.fillText(gname, 164, 366);

    ctx.fillStyle = '#2b2a4c'; ctx.font = '800 170px ' + FONT_STACK;
    var scoreText = String(r.score);
    ctx.fillText(scoreText, 128, 510);
    var sw = ctx.measureText(scoreText).width;
    ctx.fillStyle = '#6e685c'; ctx.font = '800 46px ' + FONT_STACK;
    ctx.fillText(LANG === 'ko' ? '점' : 'pts', 146 + sw, 560);

    var stats = [
      [T.resCorrect, r.mode === 'survival' ? String(r.correct) : (r.correct + ' / ' + r.total)],
      [T.resAccuracy, r.accuracy + '%'],
      [T.resBestStreak, String(r.bestStreak)]
    ];
    var bw = 286, bh = 146, gap = 20, x0 = 132, y0 = 664;
    stats.forEach(function (st, i) {
      var x = x0 + i * (bw + gap);
      ctx.fillStyle = '#fffdf7'; roundRect(ctx, x, y0, bw, bh, 24); ctx.fill();
      ctx.strokeStyle = '#2b2a4c'; ctx.lineWidth = 4; roundRect(ctx, x, y0, bw, bh, 24); ctx.stroke();
      ctx.fillStyle = '#6e685c'; ctx.font = '700 26px ' + FONT_STACK;
      ctx.fillText(st[0], x + 22, y0 + 44);
      ctx.fillStyle = '#2b2a4c'; ctx.font = '800 48px ' + FONT_STACK;
      ctx.fillText(st[1], x + 22, y0 + 100);
    });

    if (IS_LEARN) {
      ctx.fillStyle = '#6e685c'; ctx.font = '600 26px ' + FONT_STACK;
      ctx.fillText('Let’s learn Korean! · 안녕하세요!', 134, 862);
    }

    ctx.fillStyle = '#2b2a4c'; ctx.font = '800 44px ' + FONT_STACK;
    ctx.fillText('spell.1yeol.com' + PAGE_PATH, 132, 1170);
    ctx.fillStyle = '#6e685c'; ctx.font = '600 28px ' + FONT_STACK;
    ctx.fillText(dateKey() + (LANG === 'ko' ? ' · 무료 맞춤법 게임' : ' · free spelling quiz'), 134, 1232);
    ctx.strokeStyle = '#2b2a4c'; ctx.lineWidth = 4;
    ctx.beginPath(); ctx.moveTo(132, 1090); ctx.lineTo(W - 112, 1090); ctx.stroke();
    return c;
  }

  function onSavePng() {
    var r = state.lastResult; if (!r) return;
    var c = drawResultCard(r); if (!c) return;
    var name = 'spell-result-' + LANG + '-' + r.score + '.png';
    function fallback() {
      var a = document.createElement('a'); a.href = c.toDataURL('image/png'); a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
    }
    try {
      if (c.toBlob) {
        c.toBlob(function (blob) {
          if (!blob) { fallback(); return; }
          var url = URL.createObjectURL(blob);
          var a = document.createElement('a'); a.href = url; a.download = name;
          document.body.appendChild(a); a.click(); a.remove();
          setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
        }, 'image/png');
      } else fallback();
    } catch (e) { fallback(); }
  }

  function onCopy() {
    var r = state.lastResult; if (!r) return;
    var text = r.mode === 'survival' ? fmt(T.shareTextSurvival, { correct: r.correct })
      : fmt(T.shareText, { score: r.score, correct: r.correct, total: r.total });
    var full = text + ' ' + SITE_URL;
    var finish = function (ok) { $('copy-msg').textContent = ok ? T.copied : T.copyFail; };
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(full).then(function () { finish(true); }, function () { finish(fallbackCopy(full)); });
        return;
      }
    } catch (e) { /* fallthrough */ }
    finish(fallbackCopy(full));
  }
  function fallbackCopy(text) {
    try {
      var ta = document.createElement('textarea'); ta.value = text; ta.setAttribute('readonly', '');
      ta.style.position = 'fixed'; ta.style.left = '-9999px'; document.body.appendChild(ta); ta.select();
      var ok = document.execCommand('copy'); ta.remove(); return ok;
    } catch (e) { return false; }
  }

  function onRegisterSubmit(e) {
    e.preventDefault();
    var r = state.lastResult;
    if (!r || r.mode === 'review') return;
    var nickname = $('register-nickname').value.trim();
    var msg = $('register-msg');
    if (!nickname) { msg.className = 'register-msg err'; msg.textContent = T.errRequired; return; }
    var body = {
      mode: r.mode, lang: LANG, score: r.score, correct: r.correct,
      streak: r.mode === 'survival' ? r.correct : r.bestStreak,
      nickname: nickname, website: $('register-website').value
    };
    $('btn-register').disabled = true; msg.className = 'register-msg'; msg.textContent = '';
    fetch('/api/scores', {
      method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(body)
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) { return { status: res.status, data: data }; });
    }).then(function (out) {
      var data = out.data || {};
      if (out.status === 201 && data.ok) {
        if (data.registered) {
          msg.className = 'register-msg ok';
          if (data.in_top10) msg.textContent = fmt(T.registeredTop10, { rank: data.rank });
          else if (data.tenthScore !== null && data.tenthScore !== undefined) msg.textContent = fmt(T.registeredOutside, { rank: data.rank, cut: data.tenthScore });
          else msg.textContent = fmt(T.registered, { rank: data.rank });
          $('register-nickname').value = data.nickname || nickname;
          try { localStorage.setItem(lastNickKey(), data.nickname || nickname); } catch (e2) { /* ignore */ }
          state.registered = true;
          loadResultLeaderboard(r.mode);
        } else {
          msg.className = 'register-msg err'; msg.textContent = T.registerNeedOne; $('btn-register').disabled = false;
        }
      } else if (out.status === 429) {
        msg.className = 'register-msg err'; msg.textContent = T.registerRate; $('btn-register').disabled = false;
      } else {
        msg.className = 'register-msg err';
        var map = { required: T.errRequired, length: T.errLen, chars: T.errChars, profanity: T.errProfanity, link: T.errLink, contact: T.errContact };
        msg.textContent = (data.reason && map[data.reason]) ? map[data.reason] : T.registerErr;
        $('btn-register').disabled = false;
      }
    }).catch(function () { msg.className = 'register-msg err'; msg.textContent = T.registerErr; $('btn-register').disabled = false; });
  }

  // ───────────── 인증 · 내 기록 ─────────────
  function updateAuthButton() {
    var btn = $('auth-btn');
    btn.textContent = state.authed ? (T.authButtonIn + ' (' + state.user.nickname + ')') : T.authButtonOut;
    btn.classList.toggle('logged-in', !!state.authed);
  }

  function loadLocalIntoState() {
    state.progress = loadLocalProgress();
    state.source = 'local';
    state.summary = summarizeLocal();
    state.modes = localModesList();
  }

  function applyServerProgress(data) {
    var prog = {};
    (data.questions || []).forEach(function (q) {
      if (!BY_ID.has(q.questionId)) return;
      prog[q.questionId] = { attempts: q.attempts, correctCount: q.correctCount, wrongCount: q.wrongCount, mastered: !!q.mastered, lastSeenAt: q.lastSeenAt };
    });
    state.progress = prog;
    state.source = 'server';
    state.summary = Object.assign(summarize({}), data.summary || {});
    state.modes = data.modes || [];
    if (data.user) state.user = data.user;
    renderHome();
    if (!$('dash-modal').hidden) renderDashboard();
  }

  function fetchProgress() {
    if (!state.user) return Promise.resolve();
    return fetch('/api/progress?lang=' + encodeURIComponent(LANG), { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (res) {
        if (res.status === 401) {
          state.user = null; state.authed = false; loadLocalIntoState(); renderHome(); updateAuthButton(); return null;
        }
        if (!res.ok) return null;
        return res.json();
      }).then(function (data) { if (data) applyServerProgress(data); })
      .catch(function () { /* offline — keep local */ });
  }

  function syncProgress() {
    if (!state.authed || !state.pending.length) return;
    var answers = state.pending.slice();
    state.pending = [];
    fetch('/api/progress/sync', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ lang: LANG, answers: answers })
    }).then(function (res) {
      if (res.status === 401) { state.user = null; state.authed = false; loadLocalIntoState(); updateAuthButton(); return null; }
      if (!res.ok) return null;
      return res.json();
    }).then(function (data) { if (data && data.ok) applyServerProgress(data); })
      .catch(function () { /* ignore */ });
  }

  function checkAuth() {
    fetch('/api/auth/me', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        if (data && data.authenticated && data.user) {
          state.user = data.user; state.authed = true; updateAuthButton();
          return fetchProgress();
        }
        return null;
      }).catch(function () { /* ignore */ });
  }

  function openModal(id) { $(id).hidden = false; }
  function closeModal(id) { $(id).hidden = true; }

  function openAuthOrDash() {
    if (state.authed) {
      renderDashboard();
      openModal('dash-modal');
      fetchProgress();
    } else {
      $('auth-msg').textContent = '';
      $('auth-form').reset();
      openModal('auth-modal');
      setTimeout(function () { try { $('auth-nickname').focus(); } catch (e) { /* */ } }, 30);
    }
  }

  function mapReason(data) {
    var map = { required: T.errRequired, length: T.errLen, chars: T.errChars, profanity: T.errProfanity, link: T.errLink, contact: T.errContact, pin: T.errPin };
    return (data && data.reason && map[data.reason]) ? map[data.reason] : null;
  }

  function onAuthSubmit(e) {
    e.preventDefault();
    var nickname = $('auth-nickname').value.trim();
    var pin = $('auth-pin').value.trim();
    var msg = $('auth-msg');
    if (!nickname) { msg.textContent = T.errRequired; return; }
    if (!/^\d{4}$/.test(pin)) { msg.textContent = T.errPin; return; }
    msg.textContent = '';
    $('auth-submit').disabled = true;
    fetch('/api/auth/login', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ nickname: nickname, pin: pin, lang: LANG, website: $('auth-website').value })
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) { return { status: res.status, data: data }; });
    }).then(function (out) {
      var data = out.data || {};
      if (out.status === 200 && data.authenticated) {
        state.user = data.user; state.authed = true;
        closeModal('auth-modal');
        updateAuthButton();
        $('auth-msg').textContent = '';
        return fetchProgress().then(function () {
          renderHome();
          showToast(fmt(T.authWelcome, { nickname: state.user.nickname }));
        });
      }
      if (out.status === 401) { msg.textContent = T.errLogin; }
      else if (out.status === 429) { msg.textContent = T.errLoginLocked; }
      else { msg.textContent = mapReason(data) || T.errLogin; }
    }).catch(function () { msg.textContent = T.errNetwork; })
      .then(function () { $('auth-submit').disabled = false; });
  }

  function logout() {
    fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .catch(function () { /* ignore */ })
      .then(function () {
        state.user = null; state.authed = false;
        closeModal('dash-modal');
        loadLocalIntoState();
        updateAuthButton(); renderHome(); loadLeaderboard();
      });
  }

  function renderDashboard() {
    var s = state.summary || {};
    $('dash-nickname').textContent = state.user ? state.user.nickname : '';
    $('dash-level').textContent = 'Lv.' + (Number(s.level) || 1) + ' · ' + (Number(s.xp) || 0) + ' XP';
    var xpNext = Number(s.xpNext) || 100, xpInto = Number(s.xpInto) || 0;
    $('dash-xp-fill').style.width = Math.min(100, Math.max(0, Math.round(xpInto * 100 / xpNext))) + '%';
    $('dash-xp-text').textContent = fmt(T.dashXpText, { level: Number(s.level) || 1, xp: Number(s.xp) || 0, remain: Math.max(0, xpNext - xpInto) });
    $('dash-today').textContent = fmt(T.dailyGoalCount, { n: Number(s.todayAnswered) || 0, goal: Number(s.dailyGoal) || DAILY_GOAL });
    $('dash-streak').textContent = '🔥 ' + (Number(s.streakDays) || 0);
    $('dash-mastered').textContent = (Number(s.mastered) || 0) + ' / ' + ITEMS.length;
    $('dash-accuracy').textContent = (Number(s.accuracy) || 0) + '%';
    $('dash-studydays').textContent = String(Number(s.studyDays) || 0);
    $('dash-total').textContent = String(Number(s.totalAttempts) || 0);

    var ml = $('dash-modes'); ml.innerHTML = '';
    var names = { speed: T.lbModeSpeed, survival: T.lbModeSurvival, review: T.dashModeReview };
    ['speed', 'survival', 'review'].forEach(function (m) {
      var row = null;
      (state.modes || []).forEach(function (x) { if (x.mode === m) row = x; });
      if (!row) return;
      var li = document.createElement('li');
      var nm = document.createElement('strong'); nm.textContent = names[m];
      var val = document.createElement('span'); val.textContent = fmt(T.dashModeLine, { sessions: row.sessions || 0, acc: row.accuracy || 0 });
      li.appendChild(nm); li.appendChild(val); ml.appendChild(li);
    });

    var wids = wrongIds();
    $('dash-wrong-count').textContent = String(wids.length);
    var wl = $('dash-wrong-list'); wl.innerHTML = '';
    wids.forEach(function (id) {
      var q = BY_ID.get(id), row = state.progress[id]; if (!q) return;
      var li = document.createElement('li');
      var strong = document.createElement('strong'); strong.textContent = q.title;
      var sub = document.createElement('span');
      sub.textContent = fmt(T.dashWrongItem, { wrong: row.wrongCount, correct: row.correctCount }) + ' · ' + (IS_LEARN ? (q.romanization + ' — ' + q.meaning) : q.tip);
      li.appendChild(strong); li.appendChild(sub); wl.appendChild(li);
    });
    $('dash-wrong-empty').hidden = wids.length > 0;
    var rb = $('dash-review-btn');
    rb.hidden = wids.length === 0; rb.textContent = fmt(T.dashReviewBtn, { n: wids.length });

    var mids = masteredIds();
    $('dash-learned-count').textContent = String(mids.length);
    var ll = $('dash-learned-list'); ll.innerHTML = '';
    mids.forEach(function (id) {
      var q = BY_ID.get(id); if (!q) return;
      var li = document.createElement('li');
      var strong = document.createElement('strong'); strong.textContent = q.title;
      var sub = document.createElement('span');
      sub.textContent = IS_LEARN ? (q.romanization + ' — ' + q.meaning + ' · ' + q.tip) : q.tip;
      li.appendChild(strong); li.appendChild(sub); ll.appendChild(li);
    });
    $('dash-learned-empty').hidden = mids.length > 0;
  }

  // ───────────── 토스트 ─────────────
  var toastTimer = null;
  function showToast(text) {
    var el = $('toast'); if (!el) return;
    el.textContent = text; el.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, 2600);
  }

  // ───────────── 사전 검색 ─────────────
  function initDict() {
    var input = $('dict-search'), clearBtn = $('dict-clear'), list = $('dict-list');
    if (!input || !list) return;
    var items = Array.prototype.slice.call(list.querySelectorAll('.dict-item'));
    var total = items.length;
    function updateCount(shown) { if ($('dict-count')) $('dict-count').textContent = fmt(T.dictCount, { total: total, shown: shown }); }
    function apply() {
      var query = input.value.trim().toLowerCase();
      var tokens = query.split(/\s+/).filter(Boolean);
      var shown = 0;
      items.forEach(function (it) {
        var hay = it.dataset.search || '';
        var match = !tokens.length || tokens.every(function (t) { return hay.indexOf(t) >= 0; });
        it.hidden = !match;
        if (match) shown += 1;
      });
      if (clearBtn) clearBtn.hidden = !query;
      if ($('dict-empty')) $('dict-empty').hidden = shown > 0;
      updateCount(shown);
    }
    input.addEventListener('input', apply);
    if (clearBtn) clearBtn.addEventListener('click', function () { input.value = ''; apply(); input.focus(); });
    list.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.speak-btn') : null;
      if (!btn) return;
      var q = BY_ID.get(btn.dataset.speakId);
      if (q) speak(speechForQuestion(q));
    });
    apply();
  }

  // ───────────── 문제 제보 ─────────────
  function onSuggestSubmit(e) {
    e.preventDefault();
    var bodyEl = $('suggest-body'), msg = $('suggest-msg');
    var text = bodyEl.value.trim();
    msg.className = 'suggest-msg';
    if (text.length < 10 || text.length > 500) { msg.classList.add('err'); msg.textContent = T.suggestErrLen; return; }
    $('suggest-submit').disabled = true; msg.textContent = '';
    fetch('/api/suggestions', {
      method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ lang: LANG, kind: $('suggest-kind').value, body: text, website: $('suggest-website').value })
    }).then(function (res) {
      return res.json().catch(function () { return {}; }).then(function (data) { return { status: res.status, data: data }; });
    }).then(function (out) {
      var data = out.data || {};
      if (out.status === 201 && data.ok) { msg.classList.add('ok'); msg.textContent = T.suggestOk; bodyEl.value = ''; }
      else if (out.status === 429) { msg.classList.add('err'); msg.textContent = T.suggestRate; }
      else {
        msg.classList.add('err');
        var map = { length: T.suggestErrLen, link: T.suggestErrLink, contact: T.suggestErrContact, profanity: T.suggestErrProfanity };
        msg.textContent = (data.reason && map[data.reason]) ? map[data.reason] : T.suggestErr;
      }
    }).catch(function () { msg.className = 'suggest-msg err'; msg.textContent = T.suggestErr; })
      .then(function () { $('suggest-submit').disabled = false; });
  }

  // ───────────── 이벤트 ─────────────
  function bindEvents() {
    document.querySelectorAll('.mode-card').forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (btn.getAttribute('aria-disabled') === 'true') { showToast(T.modeReviewEmpty); return; }
        startMode(btn.dataset.mode);
      });
    });
    $('options').addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.option-btn') : null;
      if (!btn || btn.disabled) return;
      handleAnswer(Number(btn.dataset.index));
    });
    $('btn-quit').addEventListener('click', quitGame);
    $('btn-retry').addEventListener('click', function () { startMode(state.lastResult ? state.lastResult.mode : 'speed'); });
    $('btn-home').addEventListener('click', function () { showScreen('home'); renderHome(); loadLeaderboard(); });
    $('btn-review-wrong').addEventListener('click', function () { startMode('review'); });
    $('btn-png').addEventListener('click', onSavePng);
    $('btn-copy').addEventListener('click', onCopy);
    $('register-form').addEventListener('submit', onRegisterSubmit);

    // 랭킹 탭
    document.querySelectorAll('.lb-tab').forEach(function (tab) {
      tab.addEventListener('click', function () {
        state.lbMode = tab.dataset.lbMode;
        document.querySelectorAll('.lb-tab').forEach(function (t) {
          var on = t === tab; t.classList.toggle('active', on); t.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        loadLeaderboard();
      });
    });
    document.querySelectorAll('.lb-period').forEach(function (tab) {
      tab.addEventListener('click', function () {
        state.lbPeriod = tab.dataset.lbPeriod;
        document.querySelectorAll('.lb-period').forEach(function (t) { t.classList.toggle('active', t === tab); });
        loadLeaderboard();
      });
    });

    // 말하기
    $('btn-speak-prompt').addEventListener('click', function () {
      var q = state.questions[state.index]; if (q) speak(speechForOptions(q));
    });
    $('btn-speak-answer').addEventListener('click', function () {
      var q = state.questions[state.index]; if (q) speak(speechForQuestion(q));
    });

    // 인증 · 내 기록
    $('auth-btn').addEventListener('click', openAuthOrDash);
    $('auth-form').addEventListener('submit', onAuthSubmit);
    $('btn-logout').addEventListener('click', logout);
    $('dash-review-btn').addEventListener('click', function () { closeModal('dash-modal'); startMode('review'); });
    document.querySelectorAll('[data-close-modal]').forEach(function (b) {
      b.addEventListener('click', function () { closeModal(b.dataset.closeModal); });
    });
    document.querySelectorAll('.modal-backdrop').forEach(function (bd) {
      bd.addEventListener('click', function (e) { if (e.target === bd) bd.hidden = true; });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { ['auth-modal', 'dash-modal'].forEach(function (id) { if (!$(id).hidden) $(id).hidden = true; }); }
    });

    // 언어 토글 선택 저장 (자동 감지 재방문용)
    document.querySelectorAll('.lang-switch a').forEach(function (a) {
      a.addEventListener('click', function () { try { localStorage.setItem('spell_lang', a.dataset.lang); } catch (e) { /* */ } });
    });

    // 제보 폼
    $('suggest-form').addEventListener('submit', onSuggestSubmit);

    // 애드센스 슬롯 반영·활성화 (퀴즈 중에는 CSS로 전부 숨김)
    setupAds();
  }

  function init() {
    setupTTS();
    loadLocalIntoState();
    renderHome();
    bindEvents();
    initDict();
    updateAuthButton();
    loadLeaderboard();
    checkAuth();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
