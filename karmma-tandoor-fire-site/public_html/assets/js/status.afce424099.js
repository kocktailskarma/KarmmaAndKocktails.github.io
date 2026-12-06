/* Karmma & Kocktails: open-now status (W1a, SCOPE F2).
   Data: window.KK_DATA (assets/js/kk-data.js) only: timeZone, and per location `confirmed`, phone, tel,
   week (Sunday first, {open, close} in minutes, close past 1440 = after midnight, or null) and
   specialDays ({date: 'YYYY-MM-DD', closed, open: 'HH:MM', close: 'HH:MM', closes_next_day}).

   Markup (partials/status.html):
     <p class="status" role="status" data-status data-loc="KEY">
       <span data-status-neutral>Hours being confirmed. Call <a href="tel:...">phone</a>.</span>
       <span class="status__live" data-status-live hidden></span></p>

   Rules:
   - A location whose hours are not confirmed keeps the neutral line from the HTML. This script never
     touches it and starts no timer for it (in every mode, whatever the release flags say).
   - For a confirmed location the computed status (Central Time, via Intl, whatever the visitor's zone)
     is written with textContent into the one live span, and only when the text changes. No element is
     created or removed, nothing is focused, no innerHTML.
   - One timer for the whole page, at most once a minute, only while the tab is visible and only when a
     confirmed location is on the page. If the time zone cannot be read, the neutral line stays.
   The same rules live in tools/kk/hours.py live_status(); tools/tests/test_status_cases.json holds the
   shared cases both must pass. */
(function () {
  'use strict';
  var KK = window.KK_DATA; if (!KK || !KK.locations) return;
  var LOCS = KK.locations;
  var TZ = KK.timeZone || 'America/Chicago';
  var DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  var WD = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  var TICK = 60000;

  var fmt = null;
  try {
    fmt = new Intl.DateTimeFormat('en-US', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit',
      weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  } catch (e) { fmt = null; }

  /* local date and minute of the day in Central Time, or null (then the neutral line stays) */
  function central(date) {
    if (!fmt) return null;
    try {
      var o = {};
      fmt.formatToParts(date).forEach(function (p) { o[p.type] = p.value; });
      var day = WD.indexOf(o.weekday);
      if (day < 0) return null;
      return { y: +o.year, m: +o.month, d: +o.day, day: day, min: ((+o.hour) % 24) * 60 + (+o.minute) };
    } catch (e) { return null; }
  }

  function fmtMin(min) {
    var m = min % 1440, h = Math.floor(m / 60), mm = m % 60;
    var ap = h >= 12 ? 'PM' : 'AM', h12 = h % 12 === 0 ? 12 : h % 12;
    return h12 + ':' + (mm < 10 ? '0' : '') + mm + ' ' + ap;
  }
  /* 'HH:MM' -> minutes; W7b: anything else throws, so a malformed special day never prints "NaN" */
  var BAD = 'bad-hours';
  function toMin(hhmm) {
    var m = /^(\d{1,2}):(\d{2})$/.exec(String(hhmm));
    if (!m || +m[1] > 24 || +m[2] > 59) throw new Error(BAD);
    return (+m[1]) * 60 + (+m[2]);
  }

  /* the calendar day `off` days after c: ISO date and weekday (0 = Sunday) */
  function dayAt(c, off) {
    var t = new Date(Date.UTC(c.y, c.m - 1, c.d + off));
    return { iso: t.toISOString().slice(0, 10), wd: t.getUTCDay() };
  }
  /* hours of one calendar day: a special day wins over the weekly row */
  function hoursOn(L, day) {
    var sp = L.specialDays || [];
    for (var i = 0; i < sp.length; i++) {
      var s = sp[i];
      if (s && s.date === day.iso) {
        if (s.closed) return null;
        var o = toMin(s.open), cl = toMin(s.close);
        return { open: o, close: s.closes_next_day ? cl + 1440 : cl };
      }
    }
    return (L.week || [])[day.wd] || null;
  }

  function neutralText(L) { return 'Hours being confirmed. Call ' + L.phone + '.'; }

  /* { state: 'open' | 'soon' | 'closed' | 'neutral', text } for location key at `date`, or null.
     W7b: null too when a special day's times cannot be read (the line on the page is left as it is). */
  function statusAt(key, date) {
    try { return computeAt(key, date); } catch (e) { if (e && e.message === BAD) return null; throw e; }
  }
  function computeAt(key, date) {
    var L = LOCS[key]; if (!L) return null;
    if (L.confirmed !== true) return { state: 'neutral', text: neutralText(L) };
    var c = central(date || new Date()); if (!c) return null;
    var prev = hoursOn(L, dayAt(c, -1)), today = hoursOn(L, dayAt(c, 0));
    if (prev && prev.close > 1440 && c.min < prev.close - 1440) return open(prev.close - 1440 - c.min, prev.close);
    if (today && c.min >= today.open && c.min < today.close) return open(today.close - c.min, today.close);
    if (today && c.min < today.open) return closed('opens today at ' + fmtMin(today.open));
    for (var i = 1; i <= 7; i++) {
      var d = dayAt(c, i), h = hoursOn(L, d);
      if (h) return closed('opens ' + (i === 1 ? 'tomorrow' : DAYS[d.wd]) + ' at ' + fmtMin(h.open));
    }
    return { state: 'closed', text: 'Closed' };
    function open(left, close) {
      return left <= 60 ? { state: 'soon', text: 'Closing soon · closes at ' + fmtMin(close) }
                        : { state: 'open', text: 'Open now · until ' + fmtMin(close) };
    }
    function closed(note) { return { state: 'closed', text: 'Closed now · ' + note }; }
  }

  /* ---------- page ---------- */
  var lines = Array.prototype.filter.call(document.querySelectorAll('[data-status][data-loc]'), function (el) {
    var L = LOCS[el.getAttribute('data-loc')];
    return L && L.confirmed === true && el.querySelector('[data-status-live]');
  });

  function paint(el, now) {
    var s = statusAt(el.getAttribute('data-loc'), now);
    if (!s || s.state === 'neutral') return;
    var live = el.querySelector('[data-status-live]');
    if (live.textContent !== s.text) live.textContent = s.text;
    if (el.getAttribute('data-state') !== s.state) el.setAttribute('data-state', s.state);
    if (live.hidden) {   // first paint only: show the computed line instead of the neutral one
      var neutral = el.querySelector('[data-status-neutral]');
      live.hidden = false;
      if (neutral) neutral.hidden = true;
    }
  }

  /* W7b: the minute timer is aligned to the clock: one short wait to the start of the next minute, then
     one setInterval of exactly a minute (so "Closing soon" turns over on the minute, not up to 59 s late). */
  var timer = null, waiting = false, last = 0;
  function tick() {
    var now = new Date(); last = now.getTime();
    lines.forEach(function (el) { paint(el, now); });
  }
  function start() {
    if (timer !== null || !lines.length) return;
    var wait = TICK - (Date.now() % TICK);
    waiting = true;
    timer = setTimeout(function () {
      waiting = false; tick();
      timer = setInterval(tick, TICK);
    }, wait);
  }
  function stop() {
    if (timer === null) return;
    if (waiting) clearTimeout(timer); else clearInterval(timer);
    timer = null; waiting = false;
  }

  window.KKStatus = { at: statusAt, running: function () { return timer !== null; } };

  if (!lines.length || !central(new Date())) return;   // nothing confirmed or no time zone: no timer at all
  tick();
  if (!document.hidden) start();
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) { stop(); return; }
    if (Date.now() - last >= TICK) tick();
    start();
  });
})();
