/* Karmma & Kocktails menu pages (W2c). The menu is plain HTML written by the build; this script
   draws nothing. It only hides and shows existing nodes and writes text with textContent:
   - search (whole words, case-insensitive, item name and description only; momo = momos,
     chili = chilli) and the Vegetarian filter, with a polite live count and a "No dishes found"
     message with a reset button;
   - ?type=drinks and ?type=happy-hour scroll to those sections;
   - the category bar follows the scroll position (desktop rail: the current link is scrolled into
     view inside the rail, and a bottom fade shows while the rail has more links below);
   - /menu/print/?location=<loc> goes to that menu. */
(function () {
  'use strict';

  var ALIASES = { momos: 'momo', chilli: 'chili' };

  function norm(s) {
    s = String(s || '').toLowerCase();
    if (s.normalize) s = s.normalize('NFD').replace(/[\u0300-\u036f]/g, '');   // combining accents
    return s.replace(/[\u2019']/g, '');
  }
  function words(s) {
    var out = norm(s).split(/[^a-z0-9]+/), list = [];
    for (var i = 0; i < out.length; i++) if (out[i]) list.push(ALIASES[out[i]] || out[i]);
    return list;
  }
  function param(name) {
    try { return new URLSearchParams(window.location.search).get(name); } catch (e) { return null; }
  }
  function each(list, fn) { Array.prototype.forEach.call(list, fn); }

  /* ---------------------------------------------------------------- /menu/print/ */
  function printPage() {
    var box = document.querySelector('[data-menu-print]');
    if (!box) return false;
    var want = param('location');
    if (!want) return true;
    each(box.querySelectorAll('a[data-menu-print-loc]'), function (a) {
      if (a.getAttribute('data-menu-print-loc') === want) window.location.replace(a.getAttribute('href'));
    });
    return true;
  }

  /* ---------------------------------------------------------------- location menu */
  function menuPage() {
    var body = document.querySelector('[data-menu]');
    if (!body) return;
    var search = document.getElementById('menu-search');
    var vegBtn = document.querySelector('button[data-veg]');   // menu items carry data-veg too
    var count = document.querySelector('[data-menu-count]');
    var empty = document.querySelector('[data-menu-empty]');
    var emptyText = document.querySelector('[data-menu-empty-text]');
    var reset = document.querySelector('[data-menu-reset]');
    var catbar = document.querySelector('.catbar');
    var catList = document.querySelector('[data-catbar]');
    var locName = count ? count.getAttribute('data-loc-name') : '';
    var initialCount = count ? count.textContent : '';

    var sections = [];
    each(body.querySelectorAll('[data-menu-cat]'), function (sec) {
      var items = [];
      each(sec.querySelectorAll('.mi[data-item-id]'), function (li) {
        var n = li.querySelector('.mi__n'), d = li.querySelector('.mi__d');
        items.push({ el: li, veg: li.hasAttribute('data-veg'),
          words: words((n ? n.textContent : '') + ' ' + (d ? d.textContent : '')) });
      });
      var link = catList ? catList.querySelector('a[href="#' + sec.id + '"]') : null;
      sections.push({ el: sec, items: items, link: link ? link.parentNode : null });
    });

    function matches(item, q) {
      for (var i = 0; i < q.length; i++) if (item.words.indexOf(q[i]) === -1) return false;
      return true;
    }

    var state = { q: '', veg: false };
    function apply() {
      var q = words(state.q), filtering = q.length > 0 || state.veg, shown = 0;
      sections.forEach(function (s) {
        var n = 0;
        s.items.forEach(function (it) {
          var ok = (!state.veg || it.veg) && (!q.length || matches(it, q));
          it.el.hidden = !ok;
          if (ok) n++;
        });
        var hide = filtering && n === 0;
        s.el.hidden = hide;
        if (s.link) s.link.hidden = hide;
        shown += n;
      });
      body.classList.toggle('is-filtered', filtering);
      if (empty) empty.hidden = !filtering || shown > 0;
      if (emptyText) {
        emptyText.textContent = (q.length ? 'Nothing on the ' + locName + ' menu matches “' + state.q.trim() + '”' : 'Nothing matches') +
          (state.veg ? ' with the Vegetarian filter on.' : '.') + ' Try another word.';
      }
      if (count) {
        if (!filtering) count.textContent = initialCount;
        else count.textContent = shown + (shown === 1 ? ' dish' : ' dishes') + (state.veg ? ', vegetarian only' : '') +
          (q.length ? ' matching “' + state.q.trim() + '”' : '') + ' in ' + locName + '.';
      }
      current = null; spy(); fade();
    }

    var timer;
    if (search) {
      search.addEventListener('input', function () {
        clearTimeout(timer);
        timer = setTimeout(function () { state.q = search.value; apply(); }, 150);
      });
      search.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { e.preventDefault(); clearTimeout(timer); state.q = search.value; apply(); }
      });
    }
    if (vegBtn) vegBtn.addEventListener('click', function () {
      state.veg = !state.veg;
      vegBtn.setAttribute('aria-pressed', state.veg ? 'true' : 'false');
      apply();
    });
    if (reset) reset.addEventListener('click', function () {
      state.q = ''; state.veg = false;
      if (search) search.value = '';
      if (vegBtn) vegBtn.setAttribute('aria-pressed', 'false');
      apply();
      if (search) search.focus();
    });

    /* category bar: scroll spy; a clicked link stays current until the visitor scrolls by hand */
    var railMq = window.matchMedia ? window.matchMedia('(min-width: 64em)') : null;
    var locked = null, current = null, ticking = false;
    function railMode() { return !!(railMq && railMq.matches); }
    // R1 (WCAG 2.4.11): while keyboard focus is on a category link, the spy never scrolls the bar itself,
    // so the browser's scroll to the focused link is not undone (the current link is still marked)
    function focusInBar() { return !!(catbar && document.activeElement && catbar.contains(document.activeElement)); }
    function mark(id) {
      if (id === current || !catList) return;
      current = id;
      var keep = focusInBar();
      if (!id && railMode() && !keep) catbar.scrollTop = 0;
      each(catList.querySelectorAll('a'), function (a) {
        if (a.getAttribute('href') !== '#' + id) { a.removeAttribute('aria-current'); return; }
        a.setAttribute('aria-current', 'true');
        if (keep) return;
        var r = a.getBoundingClientRect();
        if (railMode()) {
          // keep the current link inside the rail's own scroll box (never scrolls the page)
          var top = r.top - catbar.getBoundingClientRect().top + catbar.scrollTop, bottom = top + r.height;
          if (top < catbar.scrollTop + 40) catbar.scrollTop = Math.max(0, top - 40);
          else if (bottom > catbar.scrollTop + catbar.clientHeight - 56) catbar.scrollTop = bottom - catbar.clientHeight + 56;
        } else {
          var left = r.left - catList.getBoundingClientRect().left + catList.scrollLeft - catList.clientWidth / 2 + r.width / 2;
          if (catList.scrollTo) catList.scrollTo({ left: left, behavior: 'auto' }); else catList.scrollLeft = left;
        }
      });
    }
    function spy() {
      ticking = false;
      if (!catbar) return;
      if (locked) { mark(locked); return; }
      var hdr = document.querySelector('.site-header');
      var hb = hdr ? hdr.getBoundingClientRect().bottom : 0;
      var line = railMode() ? hb + 140 : catbar.getBoundingClientRect().bottom + 24, id = null;
      sections.forEach(function (s) { if (!s.el.hidden && s.el.getBoundingClientRect().top <= line) id = s.el.id; });
      mark(id);
    }
    function fade() {
      if (!catbar) return;
      var more = railMode() && catbar.scrollHeight - catbar.clientHeight - catbar.scrollTop > 4;
      catbar.classList.toggle('is-more', more);
    }
    function onScroll() { if (!ticking) { ticking = true; requestAnimationFrame(spy); } }
    window.addEventListener('scroll', onScroll, { passive: true });
    ['wheel', 'touchstart', 'keydown'].forEach(function (ev) {
      window.addEventListener(ev, function (e) {
        if (!e.target.closest || !e.target.closest('.catbar')) { locked = null; onScroll(); }
      }, { passive: true });
    });
    if (catbar) {
      catbar.addEventListener('click', function (e) {
        var a = e.target.closest ? e.target.closest('a') : null;
        if (!a) return;
        locked = a.getAttribute('href').slice(1); current = null; mark(locked);
      });
      catbar.addEventListener('scroll', fade, { passive: true });
      // R1: a focused link is scrolled fully into view inside the bar (the bar's own scroll box only, like
      // scrollIntoView with inline/block 'nearest'; the page itself never moves)
      catbar.addEventListener('focusin', function (e) {
        var a = e.target.closest ? e.target.closest('a') : null;
        if (!a || !catList) return;
        var box = railMode() ? catbar : catList, r = a.getBoundingClientRect(), b = box.getBoundingClientRect(), pad = 8;
        if (railMode()) {
          if (r.top < b.top) box.scrollTop -= b.top - r.top + pad;
          else if (r.bottom > b.bottom) box.scrollTop += r.bottom - b.bottom + pad;
        } else if (r.left < b.left) box.scrollLeft -= b.left - r.left + pad;
        else if (r.right > b.right) box.scrollLeft += r.right - b.right + pad;
      });
    }
    function setH() {
      // R1: a bar that is not sticky (short screens, max-height 30em) takes no room at the top
      var sticky = catbar && getComputedStyle(catbar).position === 'sticky';
      document.documentElement.style.setProperty('--catbar-h', (sticky && !railMode() ? catbar.offsetHeight : 0) + 'px');
      fade();
    }
    setH();
    window.addEventListener('resize', function () { setH(); current = null; spy(); });

    /* ?type=drinks / ?type=happy-hour */
    var type = param('type');
    if (type && /^[a-z-]{1,30}$/.test(type)) {
      var target = body.querySelector('[data-menu-type~="' + type + '"]');
      if (target) {
        locked = target.id;
        setTimeout(function () { target.scrollIntoView({ behavior: 'instant', block: 'start' }); mark(target.id); }, 0);
      }
    }
    spy();
  }

  /* ---------------------------------------------------------------- /menu/ (G3) */
  /* With a chosen restaurant (html[data-kk-loc]) the chooser page forwards to that menu; without a
     choice (or without scripts) the two links are the page. A choice made in the gateway dialog on
     this page (document event kk:loc) forwards too. */
  function choosePage() {
    var box = document.querySelector('[data-menu-choose]');
    if (!box) return false;
    function go(k) {
      if (!k) return;
      each(box.querySelectorAll('a[data-menu-choose-loc]'), function (a) {
        if (a.getAttribute('data-menu-choose-loc') === k) window.location.replace(a.getAttribute('href'));
      });
    }
    go(document.documentElement.getAttribute('data-kk-loc'));
    document.addEventListener('kk:loc', function (e) { go(e.detail || document.documentElement.getAttribute('data-kk-loc')); });
    return true;
  }

  function start() { if (!choosePage() && !printPage()) menuPage(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
