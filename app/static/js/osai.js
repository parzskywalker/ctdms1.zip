/* v1.10 (AI agent) - OSAI Helper side panel.
   Alt+A opens it. A question (typed or spoken) goes to /osai/ask with a SCREEN REPORT of the page (grey buttons and
   their reason, messages, fields, buttons, tables - each element gets an id like e12) and, if ticked, a PICTURE of the
   page with names, amounts, phone numbers and GSTIN greyed out. The answer comes back with its sources and numbered
   steps that light up in yellow on the page (Next moves on; "Take me there" opens another screen first). */
(function () {
  const panel = document.getElementById('osai'), btn = document.getElementById('osai-btn');
  if (!panel || !btn) return;
  const $ = (s, el) => (el || document).querySelector(s), $$ = (s, el) => Array.from((el || document).querySelectorAll(s));
  const csrf = panel.dataset.csrf;
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const store = {get(k) { try { return JSON.parse(sessionStorage.getItem('osai.' + k) || 'null'); } catch (e) { return null; } },
                 set(k, v) { try { sessionStorage.setItem('osai.' + k, JSON.stringify(v)); } catch (e) {} }};
  let conv = store.get('conv'), busy = false, steps = [], at = 0, terms = null, status = store.get('status');

  // ---------------------------------------------------------------- keep the page's messages (a closed toast keeps its reason)
  (function keepMessages() {
    const now = $$('.toasts .alert, .alert-error, .alert-warn').filter((a) => a.getClientRects().length && !a.closest('[hidden]')).map((a) => (a.firstChild && a.firstChild.textContent || a.textContent || '').trim()).filter(Boolean);
    if (!now.length) return;
    const old = store.get('msgs') || [];
    now.forEach((m) => old.push({m: m.slice(0, 300), path: location.pathname, at: new Date().toTimeString().slice(0, 5)}));
    store.set('msgs', old.slice(-8));
  })();

  // ---------------------------------------------------------------- show the button only when the helper is on
  function reveal(s) { status = s; btn.hidden = !(s && s.enabled); if (s) store.set('status', {...s, t: Date.now()}); }
  if (status && Date.now() - (status.t || 0) < 300000) reveal(status);
  else fetch('/osai/status', {headers: {'Accept': 'application/json'}}).then((r) => r.ok ? r.json() : null).then(reveal).catch(() => {});

  function open(on) {
    panel.hidden = !on; document.body.classList.toggle('osai-open', on);
    if (on) { setTimeout(() => $('#osai-q').focus(), 0); if (!$('#osai-shot').dataset.set && status) { $('#osai-shot').checked = !!status.screenshot; $('#osai-shot').dataset.set = '1'; } }
    else { btn.focus(); }
  }
  btn.addEventListener('click', () => open(panel.hidden));
  let lastAns = null;
  function closedSoon() { if (lastAns && Date.now() - lastAns.t < 15000) post('/osai/feedback', {action_id: lastAns.id, signal: 'closed'}); lastAns = null; }
  $('#osai-close').addEventListener('click', () => { closedSoon(); open(false); });
  document.addEventListener('keydown', (e) => {
    if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key || '').toLowerCase() === 'a' && !btn.hidden) { e.preventDefault(); open(panel.hidden); }
  });
  panel.addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); clearMarks(); closedSoon(); open(false); } });

  // ---------------------------------------------------------------- the screen report
  let seq = 0;
  const main = () => $('main.content') || document.body;
  const idOf = (el) => el.dataset.osai || (el.dataset.osai = 'e' + (++seq));
  const shown = (el) => !!(el.getClientRects().length) && getComputedStyle(el).visibility !== 'hidden' && !el.closest('[hidden]');
  const txt = (el) => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  function labelOf(el) {
    if (el.id) { const l = $(`label[for="${CSS.escape(el.id)}"]`); if (l) return txt(l); }
    const wrap = el.closest('label'); if (wrap) return txt(wrap).slice(0, 80);
    return el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || '';
  }
  function valueOf(el) {
    if (el.tagName === 'SELECT') return el.selectedOptions[0] ? txt(el.selectedOptions[0]) : '';
    if (el.type === 'checkbox' || el.type === 'radio') return el.checked ? 'ticked' : 'not ticked';
    return (el.value || '').slice(0, 120);
  }
  function whyOf(b) {
    const sel = b.dataset.why; let w = sel ? $(sel) : null;
    if (!w) { const box = b.closest('form, .card, div'); w = box && box.querySelector('.why, [id$="-why"], .field-hint.pos'); }
    return w ? txt(w).slice(0, 300) : '';
  }
  function screenReport() {
    const m = main();
    const buttons = $$('button, input[type=submit], a.btn', m).filter(shown);
    const report = {
      path: location.pathname, title: (document.title || '').split('·')[0].trim(), heading: txt($('h1', m)),
      messages: $$('.alert, .msg, [role=alert], .why, .field-hint.pos', m).filter(shown).map(txt).filter(Boolean).slice(0, 12),
      earlier_messages: (store.get('msgs') || []).slice(-5),
      grey_buttons: buttons.filter((b) => b.disabled || b.getAttribute('aria-disabled') === 'true').map((b) => ({id: idOf(b), text: txt(b) || b.value, why: whyOf(b)})).slice(0, 10),
      buttons: buttons.filter((b) => !b.disabled).map((b) => ({id: idOf(b), text: (txt(b) || b.value || b.title || '').slice(0, 60)})).filter((b) => b.text).slice(0, 40),
      fields: $$('input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea', m).filter(shown).filter((f) => !f.closest('#osai'))
        .map((f) => ({id: idOf(f), label: labelOf(f).slice(0, 80), value: valueOf(f), empty: !valueOf(f), required: f.required || undefined,
                      wrong: (f.matches(':invalid') && !!f.value) || undefined, disabled: f.disabled || undefined})).slice(0, 50),
      tables: $$('table', m).filter(shown).slice(0, 3).map((t) => ({
        headers: $$('thead th', t).map(txt).slice(0, 14),
        rows: $$('tbody tr', t).filter(shown).slice(0, 14).map((r) => $$('td', r).map((c) => txt(c).slice(0, 60)).slice(0, 14)),
        more_rows: Math.max(0, $$('tbody tr', t).filter(shown).length - 14)})),
      focused: document.activeElement && document.activeElement !== document.body ? labelOf(document.activeElement) : '',
      width: window.innerWidth,
    };
    return report;
  }

  // ---------------------------------------------------------------- the picture (names / amounts greyed out)
  const AMOUNT = /(?:₹|\bRs\.?|\bINR)\s?-?\d[\d,]*(?:\.\d+)?/gi, PHONE = /(?<!\d)(?:\+?91[\s-]?)?[6-9](?:[ -]?\d){9}(?!\d)/g,
        GSTIN = /\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b/g;
  let nameRe = null;
  async function loadTerms() {
    if (terms) return;
    try { terms = await (await fetch('/osai/mask-terms')).json(); } catch (e) { terms = []; }
    const parts = (terms || []).filter((t) => t && t.length >= 3).sort((a, b) => b.length - a.length)
      .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '[^A-Za-z0-9]+'));
    nameRe = parts.length ? new RegExp('(?<![A-Za-z0-9])(' + parts.join('|') + ')(?![A-Za-z0-9])', 'gi') : null;
  }
  const blank = (s) => s.replace(/\S/g, '█');
  function maskText(s) {
    s = s.replace(GSTIN, blank).replace(AMOUNT, blank).replace(PHONE, blank);
    return nameRe ? s.replace(nameRe, blank) : s;
  }
  async function picture() {
    await loadTerms();
    const m = main(), r = m.getBoundingClientRect();
    const w = Math.ceil(m.scrollWidth || r.width), h = Math.min(Math.ceil(m.scrollHeight || r.height), 2600);
    const clone = m.cloneNode(true);
    const src = $$('input, select, textarea', m), dst = $$('input, select, textarea', clone);
    dst.forEach((el, i) => {                     // carry what is typed / chosen into the copy (masked)
      const o = src[i]; if (!o) return;
      if (el.tagName === 'SELECT') { el.replaceWith(Object.assign(document.createElement('span'), {textContent: maskText(valueOf(o)), className: 'box'})); }
      else if (el.type === 'checkbox' || el.type === 'radio') { if (o.checked) el.setAttribute('checked', ''); }
      else el.setAttribute('value', maskText(o.value || ''));
    });
    $$('script, #osai, img, video, canvas, svg', clone).forEach((x) => x.remove());
    const walker = document.createTreeWalker(clone, NodeFilter.SHOW_TEXT), bits = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) { n.nodeValue = maskText(n.nodeValue); bits.push(n.nodeValue); }
    // what the server checks: each piece of text on its own (cells glued together could look like a phone number)
    const text = bits.join(' | ').replace(/\s+/g, ' ').slice(0, 20000);
    let css = '';
    try { css = await (await fetch($('link[rel=stylesheet]').href)).text(); } catch (e) {}
    clone.setAttribute('xmlns', 'http://www.w3.org/1999/xhtml');
    clone.style.width = w + 'px'; clone.style.background = getComputedStyle(document.body).backgroundColor || '#fff';
    const xhtml = new XMLSerializer().serializeToString(clone);
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><foreignObject width="100%" height="100%"><div xmlns="http://www.w3.org/1999/xhtml"><style>${css.replace(/<\/style/gi, '')}</style>${xhtml}</div></foreignObject></svg>`;
    const img = new Image();
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
    await img.decode();
    const scale = Math.min(1, 1000 / w), c = document.createElement('canvas');
    c.width = Math.round(w * scale); c.height = Math.round(h * scale);
    const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.scale(scale, scale); g.drawImage(img, 0, 0);
    return {data: c.toDataURL('image/jpeg', 0.6), text};
  }

  window.OSAI = {picture, screenReport};   // to check by hand what the AI would receive (masked picture + report)

  // ---------------------------------------------------------------- talk
  const msgs = $('#osai-msgs');
  function say(html, cls) { const d = document.createElement('div'); d.className = 'osai-m ' + cls; d.innerHTML = html; msgs.appendChild(d); msgs.scrollTop = msgs.scrollHeight; return d; }
  function speakable(t) { return 'speechSynthesis' in window && t; }
  // voice language: 'en-IN' (English / Hinglish in Latin letters) or 'hi-IN' (Hindi script); remembered on this PC
  function voiceLang() { try { return localStorage.getItem('osai.voiceLang') === 'hi-IN' ? 'hi-IN' : 'en-IN'; } catch (e) { return 'en-IN'; } }
  function speak(t) {
    try {
      speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance(t); const L = /[ऀ-ॿ]/.test(t) ? 'hi-IN' : voiceLang(), vs = speechSynthesis.getVoices();
      const v = vs.find((x) => x.lang.replace('_', '-').toLowerCase() === L.toLowerCase()) || vs.find((x) => x.lang.toLowerCase().startsWith(L.slice(0, 2)));
      if (v) u.voice = v; u.lang = v ? v.lang : L; speechSynthesis.speak(u);
    } catch (e) {}
  }

  async function ask(q) {
    if (busy || !q.trim()) return;
    busy = true; $('#osai-send').disabled = true;
    say(esc(q), 'osai-me');
    const wait = say('<span class="osai-wait">Dekh raha hoon…</span>', 'osai-bot');
    const f = new FormData();
    f.append('csrf_token', csrf); f.append('question', q);
    if (conv) f.append('conversation_id', conv);
    f.append('screen', JSON.stringify(screenReport()));
    if ($('#osai-shot').checked) { try { const p = await picture(); f.append('picture', p.data); f.append('picture_text', p.text); } catch (e) {} }
    f.append('stream', '1');
    let r;
    try { r = await streamAsk(f, (st) => { const w = wait.querySelector('.osai-wait'); if (w) w.textContent = st.step + '… (' + Math.round(st.ms / 1000) + ' s)'; }); }
    catch (e) { r = {ok: false, answer: 'CTDMS se jawab nahi aaya (internet / connection toota).', retry: q}; }
    busy = false; $('#osai-send').disabled = false;
    lastAns = r.ok && r.action_id ? {id: r.action_id, t: Date.now()} : null;
    if (r.conversation_id) { conv = r.conversation_id; store.set('conv', conv); }
    let html = esc(r.answer || '').replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>').replace(/(^|\n)\s*[*-]\s+/g, '$1• ').replace(/\n/g, '<br>');
    if (r.sources && r.sources.length) html += '<div class="osai-src">Dekha: ' + r.sources.map((s) => `<a href="${esc(s.url)}">${esc(s.label)}</a>`).join(' · ') + '</div>';
    if (r.choices && r.choices.length) html += '<div class="osai-ch">' + r.choices.map((c, i) => `<button type="button" class="btn btn-sm osai-chip" data-ch="${i}">${esc(c.label)}</button>`).join('') + '</div>';
    if (r.proposal) {                    // v1.10.2: a draft the helper prepared - the person checks and sends it
      const c = r.proposal;
      html += `<div class="osai-draft" data-pid="${c.id}"><b>${esc(c.title)}</b><div class="small">For: ${esc(c.depot)}</div>`
        + c.lines.map((l) => `<div>${esc(l)}</div>`).join('')
        + c.warnings.map((w) => `<div class="osai-warn">⚠ ${esc(w)}</div>`).join('')
        + (c.needs_mobile ? '<label class="small">Mobile (aap khud likhiye - AI ko nahi jaata)<input type="tel" class="osai-mob" inputmode="numeric" maxlength="14" placeholder="10 digits"></label>' : '')
        + '<div class="osai-ch"><button type="button" class="btn btn-sm btn-primary" data-draft="send">Approval ke liye bhejo</button>'
        + '<button type="button" class="btn btn-sm btn-ghost" data-draft="cancel">Hatao</button></div><div class="osai-draft-msg small"></div></div>';
    }
    if (r.fact) html += `<div class="osai-fact">Yaad rakhun? “${esc(r.fact)}” <button type="button" class="btn btn-sm" data-fact="1">Haan</button> <button type="button" class="btn btn-sm btn-ghost" data-fact="0">Nahi</button></div>`;
    if (r.action_id && r.ok) html += `<div class="osai-fb">Madad mili? <button type="button" class="btn btn-sm btn-ghost" data-fb="1">👍</button><button type="button" class="btn btn-sm btn-ghost" data-fb="0">👎</button><button type="button" class="btn btn-sm btn-ghost" data-sig="done" title="Is jawab se kaam ho gaya">Isse ho gaya ✔</button><button type="button" class="btn btn-sm btn-ghost" data-sig="corrected" title="Sahi jawab likhiye">Galat hai</button>${speakable(r.answer) ? '<button type="button" class="btn btn-sm btn-ghost" data-say="1" title="Read aloud">🔊</button>' : ''}</div>`;
    if (r.retry) html += '<div class="osai-ch"><button type="button" class="btn btn-sm" data-retry="1">Dobara poochho</button></div>';
    wait.innerHTML = html; wait.classList.toggle('osai-err', !r.ok);
    wait.querySelectorAll('[data-retry]').forEach((b) => b.addEventListener('click', () => { b.disabled = true; ask(r.retry); }));
    wait.querySelectorAll('[data-sig]').forEach((b) => b.addEventListener('click', () => signal(r.action_id, b.dataset.sig, wait)));
    wait.querySelectorAll('[data-fb]').forEach((b) => b.addEventListener('click', () => feedback(r.action_id, b.dataset.fb === '1', wait)));
    wait.querySelectorAll('[data-say]').forEach((b) => b.addEventListener('click', () => speak(r.answer)));
    wait.querySelectorAll('[data-ch]').forEach((b) => b.addEventListener('click', () => { const c = r.choices[+b.dataset.ch]; wait.querySelectorAll('[data-ch]').forEach((x) => { x.disabled = true; }); b.classList.add('on'); ask(c.ask || c.label); }));
    wait.querySelectorAll('[data-draft]').forEach((b) => b.addEventListener('click', () => draft(b, b.dataset.draft)));
    wait.querySelectorAll('[data-fact]').forEach((b) => b.addEventListener('click', () => fact(r.action_id, r.fact, b.dataset.fact === '1', wait)));
    msgs.scrollTop = msgs.scrollHeight;
    if (r.steps && r.steps.length) startSteps(r.steps, r.action_id);
  }
  function post(url, data) {
    const f = new FormData(); f.append('csrf_token', csrf); Object.entries(data).forEach(([k, v]) => f.append(k, v));
    return fetch(url, {method: 'POST', body: f, headers: {'X-CSRF-Token': csrf}});
  }
  async function draft(btn, what) {
    const box = btn.closest('.osai-draft'), msg = $('.osai-draft-msg', box), mob = $('.osai-mob', box);
    box.querySelectorAll('button').forEach((x) => { x.disabled = true; });
    let r;
    try { r = await (await post(`/osai/proposals/${box.dataset.pid}/${what === 'send' ? 'submit' : 'cancel'}`, {mobile: mob ? mob.value : ''})).json(); }
    catch (e) { r = {ok: false, message: 'CTDMS se jawab nahi aaya - phir try kijiye.'}; }
    msg.textContent = r.message || '';
    if (!r.ok) { box.querySelectorAll('button').forEach((x) => { x.disabled = false; }); return; }
    if (what === 'send' && r.can_approve) {
      msg.innerHTML = esc(r.message) + ' <a href="/approvals#osai-drafts">Approvals kholiye</a> - wahan Approve dabaiye.';
      startSteps([{text: 'Approvals kholiye', url: '/approvals', goal: 'Helper ka card approve karna', tip: 'Menu: Approvals › Prepared by CTDMS Junior'},
                  {text: 'Approve dabaiye (remarks optional)', target_text: 'Approve'}]);
    }
  }
  async function streamAsk(f, onStep) {
    // v1.11: the answer comes as lines - each step the moment it happens, then {done: true, ...answer}
    const res = await fetch('/osai/ask', {method: 'POST', body: f, headers: {'X-CSRF-Token': csrf}});
    if (!res.ok || !res.body) throw new Error('no answer');
    const rd = res.body.getReader(), dec = new TextDecoder();
    let buf = '', last = null;
    for (;;) {
      const {value, done} = await rd.read();
      if (value) buf += dec.decode(value, {stream: true});
      let i;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
        if (!line) continue;
        const item = JSON.parse(line);
        if (item.done) last = item; else onStep(item);
      }
      if (done) break;
    }
    if (!last) throw new Error('cut');
    return last;
  }
  function signal(id, sig, box) {
    const fb = box.querySelector('.osai-fb');
    if (sig !== 'corrected') { post('/osai/feedback', {action_id: id, signal: sig}); if (fb) fb.textContent = 'Shukriya! Yaad rakhunga.'; return; }
    if (!fb) return;
    fb.innerHTML = '<label class="small">Sahi jawab kya hai? (aapke boss ke OK ke baad hi Junior ise seekhega)<textarea rows="2" style="width:100%" class="osai-corr"></textarea></label> <button type="button" class="btn btn-sm">Bhejo</button>';
    const ta = fb.querySelector('textarea'); ta.focus();
    fb.querySelector('button').addEventListener('click', () => { const t = ta.value.trim(); if (!t) return; post('/osai/feedback', {action_id: id, signal: 'corrected', text: t}); fb.textContent = 'Shukriya - boss ke OK ke baad Junior ye seekh lega.'; });
  }
  function feedback(id, ok, box) { post('/osai/feedback', {action_id: id, helped: ok ? '1' : '0'}); const fb = box.querySelector('.osai-fb'); if (fb) fb.textContent = ok ? 'Shukriya!' : 'Theek hai - yeh sudhaar ke liye note ho gaya.'; }
  function fact(id, text, yes, box) { post('/osai/fact', {action_id: id, fact: text, confirm: yes ? '1' : '0'}); const f = box.querySelector('.osai-fact'); if (f) f.textContent = yes ? 'Yaad rakh liya.' : 'Theek hai, nahi rakha.'; }

  $('#osai-form').addEventListener('submit', (e) => { e.preventDefault(); const q = $('#osai-q').value; $('#osai-q').value = ''; ask(q); });
  $('#osai-q').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); e.stopPropagation(); $('#osai-form').requestSubmit(); }
  });

  // ---------------------------------------------------------------- voice (Chrome)
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition, mic = $('#osai-mic');
  if (!SR) { mic.hidden = true; $('#osai-lang').hidden = true; }
  else {
    let rec = null;
    const lang = $('#osai-lang');
    function showLang() { const hi = voiceLang() === 'hi-IN'; lang.textContent = hi ? 'हिं' : 'EN'; lang.setAttribute('aria-pressed', hi ? 'true' : 'false'); }
    lang.addEventListener('click', () => { try { localStorage.setItem('osai.voiceLang', voiceLang() === 'hi-IN' ? 'en-IN' : 'hi-IN'); } catch (e) {} showLang(); });
    showLang();
    mic.addEventListener('click', () => {
      if (rec) { rec.stop(); return; }
      rec = new SR(); rec.lang = voiceLang(); rec.interimResults = true; rec.continuous = false;
      const base = $('#osai-q').value ? $('#osai-q').value + ' ' : '';
      mic.classList.add('on'); mic.textContent = '⏺';
      rec.onresult = (ev) => { $('#osai-q').value = base + Array.from(ev.results).map((x) => x[0].transcript).join(' '); };
      rec.onerror = (ev) => { if (ev.error === 'not-allowed') say('Mic ki permission nahi hai - Chrome mein mic allow kijiye, ya type kijiye.', 'osai-bot osai-err'); };
      rec.onend = () => { rec = null; mic.classList.remove('on'); mic.textContent = '🎤'; $('#osai-q').focus(); };
      rec.start();
    });
  }

  // ---------------------------------------------------------------- yellow steps on the page
  function visibleControl(c) {           // a select drawn as a search box (.combo) is lit up where the person types
    if (!c) return null;
    const combo = c.closest('.combo');
    if (combo) { const i = $('.combo-input', combo); return i && shown(i) ? i : combo; }
    return shown(c) ? c : null;
  }
  const clean = (s) => (s || '').toLowerCase().replace(/\(optional\)|\*/g, '').replace(/\s+/g, ' ').trim();
  function find(step) {
    const byId = step.target ? $(`[data-osai="${CSS.escape(step.target)}"]`) : null;
    const hit = visibleControl(byId);
    if (hit) return hit;
    const t = clean(step.target_text);
    if (!t) return null;
    const m = main();
    const labels = $$('label', m).filter(shown).filter((l) => !l.closest('#osai'));
    const ctl = (l) => visibleControl(l.htmlFor ? document.getElementById(l.htmlFor) : $('input, select, textarea', l));
    for (const test of [(s) => s === t, (s) => s.startsWith(t), (s) => s.includes(t)]) {   // exact label first
      for (const l of labels) { if (test(clean(txt(l)))) { const c = ctl(l); if (c) return c; } }
      const b = $$('button, a, input[type=submit], [placeholder], th, h2, h3', m).filter(shown)
        .find((x) => test(clean(txt(x) || x.value || x.getAttribute('placeholder'))));
      if (b) return b;
    }
    return null;
  }
  function clearMarks() {
    $$('.osai-hl').forEach((x) => x.classList.remove('osai-hl'));
    $$('.osai-badge, .osai-tip').forEach((x) => x.remove());
  }
  let goal = '', tip = '', stepsFrom = null;
  function save(extra) { store.set('steps', at < steps.length ? {list: steps, at, goal, tip, aid: stepsFrom, ...(extra || {})} : null); }
  function advance() { at += 1; save(); if (at >= steps.length) finish(); else setTimeout(() => mark(at), 250); }
  function finish() {
    clearMarks();
    $('#osai-steps').hidden = false; $('#osai-go').hidden = true; $('#osai-help').hidden = true; $('#osai-next').hidden = true;
    $('#osai-goal').hidden = !goal; $('#osai-goal').textContent = goal ? 'Kaam: ' + goal : '';
    $('#osai-step-txt').textContent = 'Ho gaya ✔' + (tip ? '  ·  Agli baar: ' + tip : '');
    if (stepsFrom) { post('/osai/feedback', {action_id: stepsFrom, signal: 'done'}); stepsFrom = null; }
    $('#osai-clear').textContent = 'OK';
    store.set('steps', null); steps = [];
  }
  function helpAsk(why) {
    const s = steps[at] || {};
    open(true);
    ask(`KAAM: ${goal || s.text}. Step ${at + 1}/${steps.length}: ${s.text}. ${why} Ab kya karu?`);
  }
  function mark(i) {
    clearMarks();
    const s = steps[i]; if (!s) { $('#osai-steps').hidden = true; store.set('steps', null); return; }
    $('#osai-steps').hidden = false; $('#osai-next').hidden = false; $('#osai-help').hidden = true;
    $('#osai-clear').textContent = 'Clear';
    $('#osai-goal').hidden = !goal; $('#osai-goal').textContent = goal ? 'Kaam: ' + goal : '';
    $('#osai-step-txt').textContent = `Step ${i + 1}/${steps.length}: ${s.text}`;
    $('#osai-next').textContent = i + 1 < steps.length ? 'Next ▸' : 'Done ✓';
    const other = s.url && s.url.split('?')[0] !== location.pathname;
    $('#osai-go').hidden = !other;
    if (other) return;
    if (s.url && !s.target && !s.target_text) { setTimeout(() => { if (steps[at] === s) advance(); }, 400); return; }   // "go there": arrived
    const red = $$('.alert-error, .flash-error, .alert-danger').filter(shown).filter((x) => !x.closest('#osai'))[0];
    const el = find(s);
    if (!el || red) {                    // not what the job expected: one tap asks the helper with this screen
      $('#osai-help').hidden = false;
      $('#osai-help').onclick = () => helpAsk(red ? `Screen par ye message aaya: "${txt(red).slice(0, 200)}".` : 'Ye is screen par nahi mila.');
      if (!el) { $('#osai-step-txt').textContent += ' (is screen par nahi dikha)'; return; }
    }
    if (!red && (el.disabled || el.getAttribute('aria-disabled') === 'true')) {   // the step's button is grey: say why, offer help
      const why = whyOf(el) || 'button abhi grey hai';
      $('#osai-step-txt').textContent += ` · Abhi grey: ${why}`;
      $('#osai-help').hidden = false;
      $('#osai-help').onclick = () => helpAsk(`"${txt(el).slice(0, 60)}" button grey hai (${why}).`);
    }
    el.classList.add('osai-hl');
    const host = el.parentElement || el;
    if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    host.insertAdjacentHTML('beforeend', `<span class="osai-badge">${i + 1}</span><span class="osai-tip">${esc(s.text)}</span>`);
    el.scrollIntoView({block: 'center', behavior: 'smooth'});
    if (el.matches('input, select, textarea, button, a')) setTimeout(() => { try { el.focus({preventScroll: true}); } catch (e) {} }, 350);
    // using the lit box moves the job on by itself; a click that opens another screen shows the next step there
    const typed = el.matches('input:not([type=submit]):not([type=button]):not([type=radio]):not([type=checkbox]), select, textarea');
    if (typed) {                         // a search-box list (.combo) fills a hidden select: listen there too
      const moved = () => { if (steps[at] === s) advance(); };
      el.addEventListener('change', moved, {once: true});
      const combo = el.closest('.combo'), real = combo && combo.querySelector('select');
      if (real) real.addEventListener('change', moved, {once: true});
    }
    else el.addEventListener('click', () => {
      if (steps[at] !== s) return;
      at += 1; save();                                   // saved first: the click may open another screen
      setTimeout(() => { if (steps[at - 1] === s) { at -= 1; advance(); } }, 600);   // same screen: show the next step
    }, {once: true});
  }
  function startSteps(list, aid) { steps = list; at = 0; goal = (list[0] && list[0].goal) || ''; tip = (list[0] && list[0].tip) || ''; stepsFrom = aid || null; save({path: location.pathname}); mark(0); }
  $('#osai-next').addEventListener('click', () => advance());
  $('#osai-go').addEventListener('click', () => { const s = steps[at]; save({go: true}); location.href = s.url; });
  const pending = store.get('steps');
  if (pending && pending.list) { steps = pending.list; at = pending.at || 0; goal = pending.goal || ''; tip = pending.tip || ''; stepsFrom = pending.aid || null; setTimeout(() => { open(true); if (at >= steps.length) finish(); else mark(at); }, 300); }   // a job is on: the guide stays open on every screen
})();
