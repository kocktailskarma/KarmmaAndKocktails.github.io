/* Catering and private-event enquiry (W5, BUILD-PLAN 9, SCOPE F5).
   Without this script the form cannot submit (no action, hidden + disabled button).
   With it: validate, then (optional handler first) open a mailto: to the chosen location's
   enquiry_email and show a panel that says the enquiry is sent only when the guest presses Send
   in their email app. All text is written with textContent. Addresses and phones come from the
   page (rendered from locations.json), never from this file. */
(function () {
  'use strict';

  var EMAIL_RE = /^[^\s@<>"]+@[^\s@<>"]+\.[^\s@<>"]{2,}$/;
  var TIMEOUT_MS = 10000;

  /* Today's date (YYYY-MM-DD) in the restaurant's time zone, whatever zone the visitor is in. */
  function today(zone, now) {
    var d = now ? new Date(now) : new Date();
    try {
      var parts = new Intl.DateTimeFormat('en-CA', { timeZone: zone || 'America/Chicago', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(d);
      var o = {};
      parts.forEach(function (p) { o[p.type] = p.value; });
      return o.year + '-' + o.month + '-' + o.day;
    } catch (e) {
      return d.toISOString().slice(0, 10);
    }
  }

  /* Field rules: values in, { field: message } out (empty object = valid). */
  function validate(v, todayStr) {
    var err = {};
    if (v.type !== 'catering' && v.type !== 'event') err.type = 'Choose catering or private event.';
    if (!v.location) err.location = 'Choose the restaurant.';
    if ((v.name || '').trim().length < 2) err.name = 'Enter your name.';
    var phone = (v.phone || '').trim(), email = (v.email || '').trim();
    if (!phone && !email) {
      err.phone = 'Enter a phone number or an email address.';
    } else {
      if (phone && phone.replace(/\D/g, '').length < 10) err.phone = 'Enter a phone number with at least 10 digits.';
      if (email && !EMAIL_RE.test(email)) err.email = 'Enter an email address like name@example.com.';
    }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v.date || '')) err.date = 'Choose the event date.';
    else if (v.date < todayStr) err.date = 'Choose a date from today onwards.';
    var g = String(v.guests || '').trim(), n = Number(g);
    if (!/^\d+$/.test(g) || n < 1 || n > 1000) err.guests = 'Enter the number of guests (1 to 1000).';
    return err;
  }

  function subject(v, short) {
    return (v.type === 'event' ? 'Private event enquiry' : 'Catering enquiry') + ', ' + short + ', ' + v.date;
  }

  function body(v, short) {
    return [
      (v.type === 'event' ? 'Private event' : 'Catering') + ' enquiry for Karmma & Kocktails ' + short,
      '',
      'Name: ' + v.name.trim(),
      'Phone: ' + ((v.phone || '').trim() || '-'),
      'Email: ' + ((v.email || '').trim() || '-'),
      'Event date: ' + v.date,
      'Guests: ' + String(v.guests).trim(),
      '',
      'Message:',
      (v.message || '').trim() || '-'
    ].join('\r\n');
  }

  /* mailto: link, or '' when the address is missing or not an address (nothing goes to an empty address). */
  function mailto(address, v, short) {
    if (!address || !EMAIL_RE.test(address)) return '';
    return 'mailto:' + address + '?subject=' + encodeURIComponent(subject(v, short)) + '&body=' + encodeURIComponent(body(v, short));
  }

  var api = {
    today: today, validate: validate, subject: subject, body: body, mailto: mailto,
    go: function (href) { window.location.href = href; }   // opening the email app (tests replace this)
  };
  window.KKEnquiry = api;

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function start() {
    var form = document.getElementById('inquiry-form');
    if (!form) return;
    var zone = form.getAttribute('data-tz') || 'America/Chicago';
    var endpoint = (form.getAttribute('data-endpoint') || '').trim();
    var button = form.querySelector('button[type="submit"]');
    var status = form.querySelector('[data-enq-status]');
    var slot = document.querySelector('[data-enq-panel-slot]');
    var nojs = document.querySelector('[data-enq-nojs]');
    var dateInput = form.elements.date;
    var busy = false;

    if (button) { button.hidden = false; button.disabled = false; }
    if (nojs) nojs.hidden = true;
    if (dateInput) dateInput.min = today(zone);

    try {
      var q = new URLSearchParams(window.location.search).get('loc');
      if (q) form.querySelectorAll('input[name="location"]').forEach(function (r) { if (r.value === q) r.checked = true; });
    } catch (e) { /* ignore */ }

    /* G3: the chosen restaurant (html[data-kk-loc], set by the early head script or the gateway) is the
       recipient; the location choice is hidden by CSS (.kk-no-loc) and preselected here. */
    function pickChosen() {
      var k = document.documentElement.getAttribute('data-kk-loc');
      if (!k) return;
      form.querySelectorAll('input[name="location"]').forEach(function (r) { r.checked = r.value === k; });
    }
    pickChosen();
    document.addEventListener('kk:loc', pickChosen);

    function values() {
      var f = form.elements;
      var loc = form.querySelector('input[name="location"]:checked');
      var type = form.querySelector('input[name="type"]:checked');
      return {
        type: type ? type.value : '', location: loc ? loc.value : '', name: f.name.value, phone: f.phone.value,
        email: f.email.value, date: f.date.value, guests: f.guests.value, message: f.message.value
      };
    }

    var FIELDS = ['type', 'location', 'name', 'phone', 'email', 'date', 'guests'];
    var ERR_ID = { type: 'e-type-err', location: 'e-loc-err', name: 'e-name-err', phone: 'e-phone-err', email: 'e-email-err', date: 'e-date-err', guests: 'e-guests-err' };

    function controls(name) {
      var c = form.elements[name];
      if (!c) return [];
      return c.length !== undefined && !c.tagName ? Array.prototype.slice.call(c) : [c];
    }

    function show(errors) {
      FIELDS.forEach(function (name) {
        var msg = errors[name] || '';
        var p = document.getElementById(ERR_ID[name]);
        if (p) p.textContent = msg;
        controls(name).forEach(function (c) { if (msg) c.setAttribute('aria-invalid', 'true'); else c.removeAttribute('aria-invalid'); });
      });
    }

    var checked = false;   // after the first submit, errors update as the guest corrects them
    form.addEventListener('input', function () { if (checked) show(validate(values(), today(zone))); });
    form.addEventListener('change', function () { if (checked) show(validate(values(), today(zone))); });

    function setStatus(text) {
      if (!status) return;
      status.textContent = text || '';
      status.hidden = !text;
    }

    function closePanel() {
      if (slot) slot.textContent = '';
      if (button) button.focus();
    }

    function panel(loc) {
      if (!slot) return;
      slot.textContent = '';
      var box = el('div', 'enq-panel');
      box.setAttribute('role', 'region');
      box.setAttribute('aria-labelledby', 'enq-panel-title');
      var h = el('h3', 'enq-panel__title', 'Check your email app');
      h.id = 'enq-panel-title';
      h.tabIndex = -1;
      box.appendChild(h);
      box.appendChild(el('p', 'enq-panel__lead', 'Your email app should open. Your enquiry is sent only when you press Send there.'));

      var p = el('p', 'enq-panel__alt');
      p.appendChild(document.createTextNode('No email app? Copy this address: '));
      var addr = el('span', 'enq-panel__addr', loc.email);
      addr.setAttribute('data-enq-address', '');
      p.appendChild(addr);
      p.appendChild(document.createTextNode(' or call '));
      var tel = el('a', 'enq-panel__tel', loc.phone);
      tel.href = loc.tel;
      p.appendChild(tel);
      p.appendChild(document.createTextNode('.'));
      box.appendChild(p);

      var row = el('div', 'btn-row enq-panel__actions');
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function' && window.isSecureContext) {
        var copy = el('button', 'btn btn--quiet btn--sm enq-panel__copy', 'Copy address');
        copy.type = 'button';
        copy.setAttribute('aria-describedby', 'enq-copy-note');
        var note = el('span', 'enq-panel__note');
        note.id = 'enq-copy-note';
        note.setAttribute('role', 'status');
        copy.addEventListener('click', function () {
          navigator.clipboard.writeText(loc.email).then(function () {
            note.textContent = 'Address copied.';
          }, function () {
            note.textContent = 'Could not copy. Select the address above instead.';
            selectText(addr);
          });
        });
        row.appendChild(copy);
        row.appendChild(note);
      }
      var close = el('button', 'btn btn--secondary btn--sm enq-panel__close', 'Close');
      close.type = 'button';
      close.addEventListener('click', closePanel);
      row.appendChild(close);
      box.appendChild(row);

      slot.appendChild(box);
      h.focus();
    }

    function selectText(node) {
      try {
        var r = document.createRange();
        r.selectNodeContents(node);
        var s = window.getSelection();
        s.removeAllRanges();
        s.addRange(r);
      } catch (e) { /* ignore */ }
    }

    function contactFallback() {
      setStatus('Please email or call us using the links in the contact block.');
      var c = document.querySelector('.enq-contact');
      if (c) { c.setAttribute('tabindex', '-1'); c.focus(); }
    }

    function mailFlow(v, loc) {
      var href = mailto(loc.email, v, loc.short);
      if (!href) { contactFallback(); return; }
      api.go(href);
      panel(loc);
    }

    function post(v, loc) {
      var ctrl = typeof AbortController === 'function' ? new AbortController() : null;
      var timer = setTimeout(function () { if (ctrl) ctrl.abort(); }, TIMEOUT_MS);
      var payload = { type: v.type, location: v.location, name: v.name.trim(), phone: v.phone.trim(), email: v.email.trim(),
        date: v.date, guests: Number(v.guests), message: v.message.trim() };
      var timeout = new Promise(function (resolve, reject) { setTimeout(function () { reject(new Error('timeout')); }, TIMEOUT_MS + 50); });
      var req = fetch(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
        credentials: 'omit', signal: ctrl ? ctrl.signal : undefined })
        .then(function (r) { return r.ok ? r.json() : { ok: false }; });
      return Promise.race([req, timeout]).then(function (j) {
        clearTimeout(timer);
        return !!(j && j.ok === true);
      }, function () { clearTimeout(timer); return false; });
    }

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (busy) return;
      var v = values();
      var errors = validate(v, today(zone));
      checked = true;
      show(errors);
      var first = FIELDS.filter(function (n) { return errors[n]; })[0];
      if (first) {
        setStatus('');
        var c = controls(first)[0];
        if (c) c.focus();
        return;
      }
      var radio = form.querySelector('input[name="location"]:checked');
      var loc = { short: radio.getAttribute('data-short') || '', email: (radio.getAttribute('data-email') || '').trim(),
        phone: radio.getAttribute('data-phone') || '', tel: radio.getAttribute('data-tel') || '' };
      if (!loc.email || !EMAIL_RE.test(loc.email)) { contactFallback(); return; }

      if (!endpoint) { setStatus(''); mailFlow(v, loc); return; }
      busy = true;
      if (button) button.setAttribute('aria-disabled', 'true');
      setStatus('Sending your details…');
      post(v, loc).then(function (ok) {
        busy = false;
        if (button) button.removeAttribute('aria-disabled');
        if (ok) {
          if (slot) slot.textContent = '';
          setStatus('Sent. Your details went to Karmma & Kocktails ' + loc.short + '.');
          return;
        }
        setStatus('We could not send it. Please use your email app instead.');
        mailFlow(v, loc);
      });
    });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
