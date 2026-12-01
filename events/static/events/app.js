// Lightweight progressive enhancement. Every page works without JavaScript.
(function () {
  'use strict';

  // Keep the current tab visible when a tab row scrolls
  document.querySelectorAll('.steps .on').forEach(function (a) {
    var row = a.parentElement; row.scrollLeft = a.offsetLeft - (row.clientWidth - a.offsetWidth) / 2;
  });

  // Copy / share invitation links
  document.querySelectorAll('[data-copy]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var input = document.getElementById(btn.getAttribute('data-copy'));
      var text = input ? input.value : btn.getAttribute('data-text');
      var title = btn.getAttribute('data-title') || document.title;
      if (navigator.share && btn.hasAttribute('data-share')) {
        navigator.share({ title: title, text: title, url: text }).catch(function () {});
        return;
      }
      var done = function () { var t = btn.textContent; btn.textContent = 'Copied!'; setTimeout(function () { btn.textContent = t; }, 1600); };
      if (navigator.clipboard) { navigator.clipboard.writeText(text).then(done); }
      else if (input) { input.select(); document.execCommand('copy'); done(); }
    });
  });

  // Prevent double submission of important forms (Join, Confirm, Generate)
  document.querySelectorAll('form[data-once]').forEach(function (form) {
    form.addEventListener('submit', function () {
      form.querySelectorAll('button[type=submit]').forEach(function (b) {
        setTimeout(function () { b.disabled = true; b.textContent = b.getAttribute('data-busy') || 'Working…'; }, 0);
      });
    });
  });

  // Confirm dangerous actions
  document.querySelectorAll('[data-confirm]').forEach(function (el) {
    el.addEventListener('click', function (e) {
      if (!window.confirm(el.getAttribute('data-confirm'))) { e.preventDefault(); }
    });
  });

  // Join form: only show the partner field for fixed doubles divisions
  var joinForm = document.getElementById('join-form');
  if (joinForm) {
    var partnerBox = document.getElementById('partner-fields');
    var sync = function () {
      var checked = joinForm.querySelector('input[name=division]:checked');
      if (checked && partnerBox) {
        partnerBox.classList.toggle('hide', checked.getAttribute('data-format') !== 'fixed');
      }
    };
    joinForm.addEventListener('change', sync);
    sync();
  }

  // Planner: live target analysis using the same server-side logic
  var planner = document.getElementById('planner-form');
  if (planner) {
    var url = planner.getAttribute('data-analyze');
    var timer = null;
    var render = function (data) {
      data.divisions.forEach(function (d) {
        var box = document.getElementById('analysis-' + d.plan_id);
        if (!box) { return; }
        var t = d.target;
        var html = '<div class="status ' + t.status + '">' + statusLabel(t.status) + '</div>';
        html += '<div class="equation">' + esc(t.summary || '') + '</div>';
        if (t.distribution_text) { html += '<p>' + esc(t.distribution_text) + '.</p>'; }
        (t.messages || []).forEach(function (m) { html += '<p class="warn">' + esc(m) + '</p>'; });
        (d.notes || []).forEach(function (m) { html += '<p class="warn">' + esc(m) + '</p>'; });
        if (t.choices && t.choices.length) {
          html += '<p><strong>Your decision:</strong></p>';
          t.choices.forEach(function (c) {
            html += '<div class="suggestion"><strong>' + esc(c.label) + '</strong> — ' + esc(c.distribution_text || '') + '</div>';
          });
          html += '<p class="muted">Choose under “When numbers do not fit”.</p>';
        }
        if (d.rotation && d.rotation.suggestions) {
          d.rotation.suggestions.forEach(function (s) { html += '<div class="suggestion">' + esc(s.text) + '</div>'; });
        }
        box.innerHTML = html;
        var choiceRow = document.getElementById('choice-row-' + d.plan_id);
        if (choiceRow) { choiceRow.classList.toggle('hide', !(t.choices && t.choices.length) && !t.chosen); }
      });
      var cap = document.getElementById('capacity-box');
      if (cap) {
        var c = data.capacity;
        var state = !c.fits ? ['bad', 'Does not fit'] : data.ready ? ['ok', 'Fits'] : ['needs_choice', 'Resolve the targets first'];
        var h = '<div class="status ' + state[0] + '">' + state[1] + '</div>';
        h += '<div class="equation">' + data.total + ' match' + (data.total === 1 ? '' : 'es') + ' requested · ' +
          c.courts + ' court' + (c.courts === 1 ? '' : 's') + ' × ' + c.slots + ' slot' + (c.slots === 1 ? '' : 's') +
          ' = ' + c.capacity + ' match capacity</div>';
        c.issues.forEach(function (m) { h += '<p class="bad">' + esc(m) + '</p>'; });
        c.suggestions.forEach(function (s) { h += '<div class="suggestion">' + esc(s.text) + '</div>'; });
        cap.innerHTML = h;
      }
    };
    var statusLabel = function (s) {
      return { ok: 'Ready', needs_choice: 'Needs your decision', conflict: 'Targets conflict', invalid: 'Not schedulable yet' }[s] || s;
    };
    var esc = function (s) { var d = document.createElement('div'); d.textContent = s; return d.innerHTML; };
    var refresh = function () {
      var fd = new FormData(planner);
      fetch(url, { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) { if (data) { render(data); } })
        .catch(function () {});
    };
    planner.addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(refresh, 250); });
    planner.addEventListener('change', function () { clearTimeout(timer); timer = setTimeout(refresh, 100); });
  }

  // Tie resolution: move items up/down and store order in hidden input
  document.querySelectorAll('[data-orderable]').forEach(function (list) {
    var input = document.getElementById(list.getAttribute('data-orderable'));
    var save = function () {
      input.value = Array.prototype.map.call(list.querySelectorAll('[data-id]'), function (li) { return li.getAttribute('data-id'); }).join(',');
    };
    list.addEventListener('click', function (e) {
      var b = e.target.closest('button[data-move]');
      if (!b) { return; }
      e.preventDefault();
      var li = b.closest('[data-id]');
      if (b.getAttribute('data-move') === 'up' && li.previousElementSibling) { list.insertBefore(li, li.previousElementSibling); }
      if (b.getAttribute('data-move') === 'down' && li.nextElementSibling) { list.insertBefore(li.nextElementSibling, li); }
      save();
    });
    save();
  });

  // Offline page and home-screen install support
  if ('serviceWorker' in navigator) { navigator.serviceWorker.register('/sw.js').catch(function () {}); }

  // Live pages refresh every 60 seconds unless the user is typing
  if (document.body.hasAttribute('data-autorefresh')) {
    setInterval(function () {
      var a = document.activeElement;
      var typed = Array.prototype.some.call(document.querySelectorAll('.quick-score input[type=number]'), function (i) { return i.value !== ''; });
      if (!typed && (!a || !/INPUT|TEXTAREA|SELECT/.test(a.tagName))) { window.location.reload(); }
    }, 60000);
  }
})();
