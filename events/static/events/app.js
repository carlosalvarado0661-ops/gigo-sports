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
      // Entry rules: show the chosen division's rules; the server checks the box either way
      var rules = joinForm.querySelector('[data-eligibility][data-pick]');
      if (rules) {
        var text = checked && checked.getAttribute('data-rules');
        rules.classList.toggle('hide', !text);
        rules.querySelector('input[name=confirm]').required = !!text;
        if (text) { rules.querySelector('[data-rules-text]').textContent = text; }
      }
    };
    joinForm.addEventListener('change', sync);
    sync();
  }

  // Profile photo: preview the new picture, or the initials after "Remove", before saving
  var profileForm = document.getElementById('profile-form');
  if (profileForm) {
    var avatar = profileForm.querySelector('[data-avatar]');
    var file = profileForm.querySelector('input[type=file]');
    var remove = profileForm.querySelector('input[name=remove_photo]');
    var note = document.getElementById('photo-note');
    var original = avatar.innerHTML, originalNote = note.textContent, url = null;
    var show = function (src) { avatar.innerHTML = ''; var img = document.createElement('img'); img.alt = 'New profile photo preview'; img.src = src; avatar.appendChild(img); };
    var initials = function () { avatar.innerHTML = ''; var s = document.createElement('span'); s.className = 'initials'; s.textContent = profileForm.getAttribute('data-initials'); avatar.appendChild(s); };
    file.addEventListener('change', function () {
      if (url) { URL.revokeObjectURL(url); url = null; }
      var f = file.files[0];
      if (!f) { avatar.innerHTML = original; note.textContent = originalNote; return; }
      if (['image/jpeg', 'image/png', 'image/webp'].indexOf(f.type) === -1 || f.size > 5 * 1024 * 1024) {
        file.value = ''; avatar.innerHTML = original;
        note.textContent = f.size > 5 * 1024 * 1024 ? 'That photo is larger than 5 MB. Choose a smaller one.' : 'Choose a JPEG, PNG or WebP photo.';
        return;
      }
      if (remove) { remove.checked = false; }
      url = URL.createObjectURL(f); show(url); note.textContent = 'Preview. Press Save to keep it.';
    });
    if (remove) {
      remove.addEventListener('change', function () {
        if (remove.checked) { file.value = ''; initials(); note.textContent = 'Your photo will be removed when you press Save.'; }
        else { avatar.innerHTML = original; note.textContent = originalNote; }
      });
    }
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
    // A decision about numbers that do not fit only counts for those numbers
    var decide = function (e) {
      var m = /^(p\d+-)(rule|matches_per_entry|total_matches|absent|target_choice)$/.exec(e.target.name || '');
      if (!m) { return; }
      var choice = planner.elements[m[1] + 'target_choice'], picked = planner.elements[m[1] + 'choice_picked'];
      if (m[2] === 'target_choice') { picked.value = '1'; } else { choice.value = ''; picked.value = ''; }
    };
    planner.addEventListener('input', decide);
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

  // Tiebreakers: move up or down, never pick one twice, and say the result in words
  var ties = document.querySelector('[data-tiebreaks]');
  if (ties) {
    var picks = Array.prototype.slice.call(ties.querySelectorAll('select'));
    var basisSelect = document.querySelector('[name=ranking_basis]');
    var preview = document.querySelector('[data-rules-preview]');
    var repeats = { record: ['record'], wins: ['record'], points: ['scored'] };
    var update = function () {
      var taken = picks.map(function (s) { return s.value; });
      picks.forEach(function (s, i) {
        Array.prototype.forEach.call(s.options, function (o) {
          o.disabled = !!o.value && (repeats[basisSelect.value].indexOf(o.value) !== -1 ||
            taken.some(function (v, j) { return j !== i && v === o.value; }));
        });
      });
      var names = picks.filter(function (s) { return s.value && repeats[basisSelect.value].indexOf(s.value) === -1; })
        .map(function (s) { return s.options[s.selectedIndex].text.toLowerCase(); });
      preview.textContent = 'Ranked by ' + basisSelect.options[basisSelect.selectedIndex].text.toLowerCase() + '. ' +
        (names.length ? 'Ties are broken by ' + names.join(', then ') + '.' : 'There are no tiebreakers.') +
        ' Anything still tied is decided by the director.';
    };
    ties.querySelectorAll('[data-shift]').forEach(function (b) {
      var at = picks.indexOf(b.closest('li').querySelector('select')), to = at + Number(b.getAttribute('data-shift'));
      if (to < 0 || to >= picks.length) { b.disabled = true; }
      b.hidden = false;
      b.addEventListener('click', function () {
        var v = picks[at].value;
        picks[at].value = picks[to].value; picks[to].value = v;
        // Values may have been disabled in the other list, so clear that first
        picks.forEach(function (s) { Array.prototype.forEach.call(s.options, function (o) { o.disabled = false; }); });
        update();
      });
    });
    basisSelect.addEventListener('change', function () {
      picks.forEach(function (s) { if (repeats[basisSelect.value].indexOf(s.value) !== -1) { s.value = ''; } });
      update();
    });
    ties.addEventListener('change', update);
    update();
  }

  // "Use my location": the browser asks only after the tap. Coordinates are rounded and sent once in a
  // POST body; the server answers with the nearest city we serve. Any failure keeps the current area.
  document.querySelectorAll('form[data-locate]').forEach(function (form) {
    var btn = form.querySelector('[data-locate-btn]');
    var msg = form.parentElement.querySelector('[data-locate-msg]');
    var label = btn.innerHTML;
    form.hidden = false;
    function fail() {
      btn.disabled = false; btn.innerHTML = label;
      if (!msg) { return; }
      var link = document.createElement('a');
      link.href = form.getAttribute('data-choose'); link.textContent = 'Choose your city';
      msg.textContent = 'We couldn’t get your location, so you’re still seeing ' +
        form.getAttribute('data-area-label').replace(/^Near /, 'events near ').replace(/^All public events$/, 'all public events') + '. ';
      msg.appendChild(link);
      msg.hidden = false;
    }
    btn.addEventListener('click', function () {
      if (msg) { msg.hidden = true; }
      if (!('geolocation' in navigator) || window.isSecureContext === false) { fail(); return; }
      btn.disabled = true; btn.textContent = btn.getAttribute('data-busy');
      navigator.geolocation.getCurrentPosition(function (pos) {
        form.elements.lat.value = pos.coords.latitude.toFixed(2);
        form.elements.lng.value = pos.coords.longitude.toFixed(2);
        form.submit();
      }, fail, { enableHighAccuracy: false, timeout: 15000, maximumAge: 600000 });
    });
  });

  // Keep closed date sections closed (live pages reload themselves)
  document.querySelectorAll('details.day').forEach(function (d) {
    var key = 'day:' + d.getAttribute('data-day');
    try {
      var kept = sessionStorage.getItem(key);
      if (kept !== null) { d.open = kept === '1'; }
      d.addEventListener('toggle', function () { try { sessionStorage.setItem(key, d.open ? '1' : '0'); } catch (e) { /* private mode */ } });
    } catch (e) { /* storage blocked: sections simply reopen */ }
  });

  // Live pages refresh every 60 seconds unless the user is typing
  if (document.body.hasAttribute('data-autorefresh')) {
    setInterval(function () {
      var a = document.activeElement;
      var typed = Array.prototype.some.call(document.querySelectorAll('.quick-score input[type=number]'), function (i) { return i.value !== ''; });
      if (!typed && (!a || !/INPUT|TEXTAREA|SELECT/.test(a.tagName))) { window.location.reload(); }
    }, 60000);
  }
})();
