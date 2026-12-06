/* G3 restaurant gateway. The early inline script in <head> already set html[data-kk-loc] (a choice exists)
   or html.kk-ask (no choice: the dialog shows by CSS). This file: page behind inert, focus trapped, no
   Escape / outside close while a choice is required; the header switcher reopens it (Escape cancels then).
   Choosing stores sessionStorage kk-loc (storage may be blocked: then the choice lives for this page only),
   sets data-kk-loc, focuses the page h1 and fires document event "kk:loc" (detail = the key). */
(function () {
  'use strict';
  var html = document.documentElement;
  var gate = document.querySelector('[data-kk-gate]');
  if (!gate) return;
  var cancelBtn = gate.querySelector('[data-kk-cancel]');
  var opts = Array.prototype.slice.call(gate.querySelectorAll('[data-kk-choose]'));
  var KEYS = { grapevine: 1, dallas: 1 };
  var inerted = [];
  var opener = null;
  var required = false;

  function focusables() {
    return Array.prototype.slice.call(gate.querySelectorAll('button')).filter(function (b) { return !b.hidden; });
  }

  function setInert(on) {
    if (on) {
      inerted = Array.prototype.filter.call(document.body.children, function (el) {
        return el !== gate && el.tagName !== 'SCRIPT' && !el.inert;
      });
      inerted.forEach(function (el) { el.inert = true; });
    } else {
      inerted.forEach(function (el) { el.inert = false; });
      inerted = [];
    }
  }

  function open(isRequired) {
    required = isRequired;
    if (cancelBtn) cancelBtn.hidden = required;
    html.classList.add('kk-gate-open');
    setInert(true);
    var cur = html.getAttribute('data-kk-loc');
    var first = opts[0];
    opts.forEach(function (b) {
      var on = b.getAttribute('data-kk-choose') === cur;
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (on) first = b;
    });
    if (first) first.focus();
  }

  function close(focusTarget) {
    html.classList.remove('kk-gate-open', 'kk-ask');
    setInert(false);
    if (focusTarget && !focusTarget.getClientRects().length) {
      focusTarget = document.querySelector('main h1') || document.getElementById('main');
    }
    if (focusTarget) {
      if (!focusTarget.hasAttribute('tabindex') && !/^(A|BUTTON|INPUT|SELECT|TEXTAREA)$/.test(focusTarget.tagName)) {
        focusTarget.setAttribute('tabindex', '-1');
      }
      focusTarget.focus();
    }
  }

  /* /dallas/ <-> /grapevine/, /menu/dallas/ <-> /menu/grapevine/: a page of one restaurant follows the choice */
  function counterpart(key) {
    var own = document.body.getAttribute('data-page-loc');
    if (!own || own === key) return '';
    var re = new RegExp('(^|/)' + own + '(?=/|$)');
    return re.test(location.pathname) ? location.pathname.replace(re, '$1' + key) : '';
  }

  function choose(key) {
    if (!KEYS[key]) return;
    try { window.sessionStorage.setItem('kk-loc', key); } catch (e) { /* storage blocked: this page only */ }
    var next = counterpart(key);
    if (next) { location.assign(next + location.hash); return; }
    if (/[?&]loc=/.test(location.search) && window.history && history.replaceState) {
      var q = location.search.replace(/([?&])loc=[^&]*&?/, '$1').replace(/[?&]$/, '');
      try { history.replaceState(history.state, '', location.pathname + q + location.hash); } catch (e) { /* ignore */ }
    }
    html.setAttribute('data-kk-loc', key);
    close(document.querySelector('main h1') || document.getElementById('main'));
    var ev;
    try { ev = new CustomEvent('kk:loc', { detail: key }); } catch (e) { ev = document.createEvent('CustomEvent'); ev.initCustomEvent('kk:loc', false, false, key); }
    document.dispatchEvent(ev);
  }

  opts.forEach(function (b) { b.addEventListener('click', function () { choose(b.getAttribute('data-kk-choose')); }); });
  if (cancelBtn) cancelBtn.addEventListener('click', function () { if (!required) close(opener); });

  gate.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      if (!required) close(opener);
      return;
    }
    if (e.key !== 'Tab') return;
    var f = focusables();
    if (!f.length) return;
    var i = f.indexOf(document.activeElement);
    if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
  });
  /* focus that escapes (e.g. from the browser bar back into the page) returns to the dialog */
  document.addEventListener('focusin', function (e) {
    if (html.classList.contains('kk-gate-open') && !gate.contains(e.target)) {
      var f = focusables(); if (f[0]) f[0].focus();
    }
  });

  document.querySelectorAll('[data-kk-switch]').forEach(function (b) {
    b.addEventListener('click', function () {
      opener = b;
      var nav = document.querySelector('[data-nav-toggle][aria-expanded="true"]');
      if (nav) nav.click();
      open(false);
    });
  });

  if (html.classList.contains('kk-ask')) open(true);
})();
