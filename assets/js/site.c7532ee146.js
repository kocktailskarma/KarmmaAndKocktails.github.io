/* Karmma & Kocktails: shared page behaviour. Facts (names, addresses, phones, Toast links, hours text,
   prices) are written into the HTML by tools/build.py; this file only adds behaviour on top.
   Data: window.KK_DATA (assets/js/kk-data.js): the location keys. Text is written with textContent only.
   The open-now status lives in status.js (W1a); this file has no timer and no hours code.
   Hooks:  details.chooser -> popover menus (order / reserve / call); work without JS, JS adds Esc + outside click.
           [data-sig-loc] buttons + [data-sig-for] blocks -> signature dish prices per location (home).
           [data-copy-address][data-copy-text] -> copy the address.
           .mbar -> sets --mbar-space on <html> to the bar's measured height (W1b). */
(function () {
  'use strict';
  var KK = window.KK_DATA; if (!KK) return;
  var LOCS = KK.locations;

  /* ---------- storage (never throws) ---------- */
  var store = {
    get: function (k) { try { return window.sessionStorage.getItem(k); } catch (e) { return null; } },
    set: function (k, v) { try { window.sessionStorage.setItem(k, v); } catch (e) { /* storage blocked */ } }
  };
  window.KKStore = store;

  function locKey(el) { var s = el.closest('[data-loc]'); return s ? s.getAttribute('data-loc') : ''; }

  /* ---------- choosers (details popovers) ---------- */
  function initChoosers() {
    var all = Array.prototype.slice.call(document.querySelectorAll('details.chooser'));
    all.forEach(function (d) {
      d.addEventListener('toggle', function () {
        if (d.open) all.forEach(function (o) { if (o !== d) o.open = false; });
      });
      d.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && d.open) { d.open = false; d.querySelector('summary').focus(); }
      });
    });
    document.addEventListener('click', function (e) {
      all.forEach(function (d) { if (d.open && !d.contains(e.target)) d.open = false; });
    });
    document.addEventListener('focusin', function (e) {
      all.forEach(function (d) { if (d.open && !d.contains(e.target)) d.open = false; });
    });
  }

  /* ---------- nav toggle ---------- */
  function initNav() {
    var header = document.querySelector('[data-header]'), btn = document.querySelector('[data-nav-toggle]');
    if (!header || !btn) return;
    function set(open) {
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      if (open) header.setAttribute('data-nav-open', ''); else header.removeAttribute('data-nav-open');
    }
    var links = function () { return Array.prototype.slice.call(header.querySelectorAll('.site-nav a')); };
    var isOpen = function () { return btn.getAttribute('aria-expanded') === 'true'; };
    btn.addEventListener('click', function () {
      var open = !isOpen(); set(open);
      if (open) { var l = links(); if (l.length) l[0].focus(); }  // focus moves into the open menu
    });
    document.addEventListener('keydown', function (e) {
      if (!isOpen()) return;
      if (e.key === 'Escape') { set(false); btn.focus(); return; }
      if (e.key !== 'Tab') return;
      // keep Tab / Shift+Tab inside the open menu: nav links + the toggle that closes it
      var ring = links().concat([btn]), i = ring.indexOf(document.activeElement);
      if (i === -1) return;
      e.preventDefault();
      ring[(i + (e.shiftKey ? -1 : 1) + ring.length) % ring.length].focus();
    });
    window.matchMedia && window.matchMedia('(min-width: 72em)').addEventListener && window.matchMedia('(min-width: 72em)').addEventListener('change', function (m) { if (m.matches) set(false); });
    header.querySelectorAll('.site-nav a').forEach(function (a) { a.addEventListener('click', function () { set(false); }); });
  }

  /* ---------- copy address (text written by the build) ---------- */
  function initCopy() {
    document.querySelectorAll('[data-copy-address]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var text = btn.getAttribute('data-copy-text') || '';
        var msg = document.querySelector(btn.getAttribute('data-copy-address'));
        function done(ok) { if (msg) msg.textContent = ok ? 'Address copied.' : 'Could not copy. Address: ' + text; }
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).then(function () { done(true); }, function () { done(fallback(text)); });
        } else done(fallback(text));
      });
    });
    function fallback(t) {
      try { var ta = document.createElement('textarea'); ta.value = t; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0'; document.body.appendChild(ta); ta.select(); var ok = document.execCommand('copy'); ta.remove(); return ok; } catch (e) { return false; }
    }
  }

  /* ---------- signature dishes: show the prices of one location (all written by the build) ---------- */
  function initSignature() {
    var btns = document.querySelectorAll('[data-sig-loc]'); if (!btns.length) return;
    function show(key) {
      var label = '';
      btns.forEach(function (b) { var on = b.getAttribute('data-sig-loc') === key; b.setAttribute('aria-pressed', on ? 'true' : 'false'); if (on) label = b.textContent; });
      document.querySelectorAll('[data-sig-for]').forEach(function (el) { el.hidden = el.getAttribute('data-sig-for') !== key; });
      document.querySelectorAll('[data-sig-where]').forEach(function (el) { el.textContent = label; });
    }
    btns.forEach(function (b) { b.addEventListener('click', function () { var k = b.getAttribute('data-sig-loc'); store.set('kk-loc', k); show(k); }); });
    var pref = store.get('kk-loc'), keys = Array.prototype.map.call(btns, function (b) { return b.getAttribute('data-sig-loc'); });
    if (pref && keys.indexOf(pref) !== -1) show(pref);
  }

  function initTicker() {
    var btn = document.querySelector('[data-ticker-toggle]'), t = document.querySelector('.ticker'); if (!btn || !t) return;
    btn.hidden = false;
    btn.addEventListener('click', function () {
      var paused = t.classList.toggle('is-paused');
      btn.setAttribute('aria-pressed', paused ? 'true' : 'false');
      btn.querySelector('span').textContent = paused ? 'Play' : 'Pause';
    });
  }
  /* ---------- signature plates strip: scroll-snap track + prev/next buttons ---------- */
  function initPlates() {
    var track = document.getElementById('plates-track'); if (!track) return;
    var prev = document.querySelector('[data-plates-prev]'), next = document.querySelector('[data-plates-next]');
    if (!prev || !next) return;
    prev.hidden = false; next.hidden = false;
    var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    function step() { var c = track.querySelector('li'); return c ? c.getBoundingClientRect().width + 24 : track.clientWidth * .8; }
    function go(dir) { if ((dir < 0 ? prev : next).getAttribute('aria-disabled') === 'true') return; track.scrollBy({ left: dir * step(), behavior: reduce ? 'auto' : 'smooth' }); }
    function update() {
      var max = track.scrollWidth - track.clientWidth - 2;
      prev.setAttribute('aria-disabled', track.scrollLeft <= 2 ? 'true' : 'false'); next.setAttribute('aria-disabled', track.scrollLeft >= max ? 'true' : 'false');
    }
    prev.addEventListener('click', function () { go(-1); });
    next.addEventListener('click', function () { go(1); });
    var t; track.addEventListener('scroll', function () { clearTimeout(t); t = setTimeout(update, 60); }, { passive: true });
    window.addEventListener('resize', update);
    update();
  }

  /* ---------- mobile bar (W1b): keep --mbar-space equal to the bar's real height (text zoom, wrapped
     labels, safe area), so focused controls scroll clear of it and the page end stays reachable.
     Without JS the CSS fallback (design height + safe area) applies. ---------- */
  function initBar() {
    var bar = document.querySelector('.mbar'); if (!bar) return;
    var root = document.documentElement, last = -1;
    function measure() {
      var h = getComputedStyle(bar).display === 'none' ? 0 : Math.ceil(bar.getBoundingClientRect().height);
      if (h === last) return; last = h;
      if (h) root.style.setProperty('--mbar-space', h + 'px'); else root.style.removeProperty('--mbar-space');
    }
    measure();
    if (window.ResizeObserver) new ResizeObserver(measure).observe(bar);
    window.addEventListener('resize', measure);
  }

  /* ---------- first-party click tracking (no cookies, no IDs, no third parties; off unless a listener exists) ---------- */
  function privacyOn() {
    try { return navigator.globalPrivacyControl === true || navigator.doNotTrack === '1' || window.doNotTrack === '1'; } catch (e) { return false; }
  }
  function track(name, props) {
    if (privacyOn()) return false;
    var detail = { event: name, props: props || {}, page: location.pathname, t: Date.now() };
    try { document.dispatchEvent(new CustomEvent('kk:track', { detail: detail })); } catch (e) { /* old browser */ }
    return true;
  }
  window.KKTrack = track;
  function initTracking() {
    document.addEventListener('click', function (e) {
      var a = e.target.closest && e.target.closest('a[href]'); if (!a) return;
      var href = a.getAttribute('href') || '', key = a.getAttribute('data-loc') || locKey(a), ev = a.getAttribute('data-track'), mode = a.getAttribute('data-mode') || '';
      if (!ev) {
        if (a.getAttribute('data-href') === 'order') ev = 'order_click';
        else if (/^tel:/.test(href)) ev = 'call_click';
        else if (/google\.com\/maps\/reserve/.test(href)) ev = 'reserve_click';
        else if (/maps\.app\.goo\.gl|google\.com\/maps/.test(href)) ev = 'directions_click';
      }
      if (!ev) return;
      var src = a.closest('.mbar') ? 'mobile_bar' : a.closest('.site-header') ? 'header' : a.closest('.site-footer') ? 'footer' : (a.closest('[data-src]') ? a.closest('[data-src]').getAttribute('data-src') : (document.body.getAttribute('data-page') || 'page'));
      var props = { location: key, source: src };
      if (ev === 'order_click') props.mode = mode;
      track(ev, props);
    }, true);
  }
  function init() {
    initChoosers(); initNav(); initCopy(); initSignature(); initTicker(); initPlates(); initBar(); initTracking();
    // a visit to a location page remembers that location
    var page = document.body.getAttribute('data-page-loc'); if (page && LOCS[page]) store.set('kk-loc', page);
  }
  if (document.readyState === 'complete') init(); else document.addEventListener('DOMContentLoaded', init);
})();
