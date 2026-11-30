// CTDMS UI helpers - vanilla JS, no dependencies.
(function () {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => Array.from(el.querySelectorAll(s));

  // Mobile / tablet navigation
  const mb = $('.menu-btn');
  if (mb) mb.addEventListener('click', () => document.body.classList.toggle('nav-open'));
  document.addEventListener('click', (e) => {
    if (document.body.classList.contains('nav-open') && !e.target.closest('.side') && !e.target.closest('.menu-btn')) {
      document.body.classList.remove('nav-open');
    }
  });

  // "/" focuses the quick invoice search
  document.addEventListener('keydown', (e) => {
    if (e.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)) {
      const q = $('#quick-q') || $('#pending-q');
      if (q) { e.preventDefault(); q.focus(); q.select(); }
    }
  });

  // Select-all checkbox for bulk tables
  $$('[data-check-all]').forEach((master) => {
    const name = master.getAttribute('data-check-all');
    master.addEventListener('change', () => {
      $$(`input[type=checkbox][name="${name}"]`).forEach((c) => { if (!c.disabled) { c.checked = master.checked; c.dispatchEvent(new Event('change')); } });
    });
  });
  const bulkCount = $('#bulk-count');
  function updateBulk() {
    if (!bulkCount) return;
    const n = $$('input[type=checkbox][name="ids"]:checked').length;
    bulkCount.textContent = n;
    $$('[data-needs-selection]').forEach((b) => { b.disabled = n === 0; });
    const bar = bulkCount.closest('.sticky-bar');
    if (bar) bar.classList.toggle('is-empty', n === 0);
    $$('input[type=checkbox][name="ids"]').forEach((c) => c.closest('tr') && c.closest('tr').classList.toggle('sel', c.checked));
  }
  $$('input[type=checkbox][name="ids"]').forEach((c) => c.addEventListener('change', updateBulk));
  updateBulk();

  // Forms that open output in a new tab (slip print) refresh this page afterwards
  $$('form[data-refresh-after]').forEach((f) => {
    f.addEventListener('submit', () => setTimeout(() => window.location.reload(), 1500));
  });

  // v1.9.2 phones: a table opens at its first column (the cursor jumping to a box must not hide invoice / customer)
  if (window.matchMedia && matchMedia('(pointer: coarse)').matches) {
    setTimeout(() => $$('.table-wrap').forEach((t) => { t.scrollLeft = 0; }), 50);
  }

  // Double-submit protection; v1.9.2: the pressed button says "Working…" with a spinner until the page answers
  function working(b, on) {
    if (on && !b.classList.contains('is-working')) {
      b.dataset.label = b.innerHTML; b.classList.add('is-working');
      b.innerHTML = '<span class="spin" aria-hidden="true"></span>Working…';
    } else if (!on && b.classList.contains('is-working')) {
      b.classList.remove('is-working'); b.innerHTML = b.dataset.label;
    }
  }
  $$('form').forEach((f) => {
    if (f.hasAttribute('data-allow-resubmit') || f.target === '_blank') return;
    f.addEventListener('submit', (e) => {
      const pressed = e.submitter || $('button[type=submit], button:not([type])', f);
      $$('button[type=submit], button:not([type])', f).forEach((b) => {
        setTimeout(() => { b.disabled = true; if (b === pressed) working(b, true); }, 0);
        setTimeout(() => { b.disabled = false; working(b, false); }, 8000);
      });
    });
  });
  // Back / Forward brings a page from the browser's memory: never leave a button stuck on "Working…"
  window.addEventListener('pageshow', () => $$('.is-working').forEach((b) => { b.disabled = false; working(b, false); }));

  // v1.9.2 pop-up messages: green / blue ones close by themselves after 7 s; red and orange ones stay until closed
  // (x, or Esc - Esc closes a message first and only then goes back a screen)
  const closeToast = (a) => { a.classList.add('gone'); setTimeout(() => a.remove(), 200); };
  $$('.toasts .alert').forEach((a) => {
    a.querySelector('.toast-x').addEventListener('click', () => closeToast(a));
    if (/alert-(success|info)/.test(a.className)) setTimeout(() => closeToast(a), 7000);
  });
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || e.defaultPrevented || document.querySelector('.kb-layer')) return;
    const open = $$('.toasts .alert:not(.gone)');
    if (open.length) { e.preventDefault(); e.stopImmediatePropagation(); closeToast(open[open.length - 1]); }
  }, true);

  // Confirmation that needs a typed reason: <button data-reason-for="#field">
  $$('[data-require-reason]').forEach((b) => {
    b.addEventListener('click', (e) => {
      const fld = $(b.getAttribute('data-require-reason'));
      if (fld && fld.value.trim().length < 5) {
        e.preventDefault();
        fld.focus();
        fld.style.outline = '2px solid #e07a70';
        const hint = fld.parentElement.querySelector('.field-hint');
        if (hint) hint.textContent = 'Please enter a reason (min 5 characters).';
      }
    });
  });

  // Show / hide a block (mobile filter panel)
  $$('[data-toggle]').forEach((b) => b.addEventListener('click', () => {
    const t = $(b.getAttribute('data-toggle'));
    if (t) t.classList.toggle('collapsed');
  }));

  // Buttons that unlock another control once used (bulk print -> enable bulk complete)
  $$('[data-unlocks]').forEach((b) => b.addEventListener('click', () => {
    const t = $(b.getAttribute('data-unlocks'));
    if (t) setTimeout(() => { t.disabled = false; t.removeAttribute('title'); }, 800);
  }));

  // "Are you sure?" for irreversible actions: <button data-confirm="message">.
  // Registered after data-require-reason so a missing reason is reported first (no dialog in that case).
  // v1.6: keyboard Yes / No dialog (keys.js); for red (danger) buttons "No" is pre-selected, so Enter never deletes.
  $$('[data-confirm]').forEach((b) => {
    b.addEventListener('click', (e) => {
      if (e.defaultPrevented) return;
      if (b._confirmed) { b._confirmed = false; return; }
      e.preventDefault(); e.stopImmediatePropagation();
      const msg = b.getAttribute('data-confirm');
      const ask = window.CTDMSKeys && window.CTDMSKeys.ask;
      if (!ask) { if (window.confirm(msg)) { b._confirmed = true; b.click(); } return; }
      ask(msg, {danger: b.classList.contains('btn-danger'), yes: b.getAttribute('data-confirm-yes') || 'Yes'})
        .then((ok) => { if (ok) { b._confirmed = true; b.click(); } });
    });
  });

  // Click-to-fill demo credentials on the login page (whole row is clickable / keyboard accessible)
  $$('[data-fill-user]').forEach((el) => {
    const fill = () => {
      const u = $('#username'), p = $('#password');
      if (u && p) { u.value = el.getAttribute('data-fill-user'); p.value = el.getAttribute('data-fill-pass'); p.focus(); }
    };
    el.addEventListener('click', fill);
    el.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fill(); } });
  });

  // Accessibility: link each <label> to the field that follows it (screen readers, click-to-focus)
  let autoId = 0;
  $$('label:not([for])').forEach((lb) => {
    if (lb.querySelector('input, select, textarea')) return;
    let fld = null;
    for (let el = lb.nextElementSibling; el && !fld; el = el.nextElementSibling) {
      if (el.tagName === 'LABEL') break;
      fld = el.matches('input:not([type=hidden]), select, textarea') ? el : el.querySelector('input:not([type=hidden]), select, textarea');
    }
    if (!fld || fld.labels && fld.labels.length) return;
    if (!fld.id) fld.id = 'f-auto-' + (++autoId);
    lb.htmlFor = fld.id;
  });

  // Date range presets in filter bars
  $$('[data-preset]').forEach((a) => a.addEventListener('click', (e) => {
    e.preventDefault();
    const form = a.closest('form');
    const [from, to] = a.getAttribute('data-preset').split('|');
    form.querySelector('[name=date_from]').value = from;
    form.querySelector('[name=date_to]').value = to;
    form.submit();
  }));

  // Auto-uppercase fields
  $$('input[data-upper]').forEach((i) => i.addEventListener('input', () => {
    const p = i.selectionStart; i.value = i.value.toUpperCase(); i.setSelectionRange(p, p);
  }));
})();
