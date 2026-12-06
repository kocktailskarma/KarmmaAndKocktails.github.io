/* Order page (W4, BUILD-PLAN 8). The page works fully without this file: build.py writes one card per
   location, each with its direct Toast link from the order partial.
   This file ONLY remembers the last chosen location (sessionStorage 'kk-loc' via window.KKStore, the same
   key site.js sets on a location page) and moves that card to the top of the list.
   It never builds, reads or changes a URL, never adds steps, and never touches the status lines
   (status.js owns those; window.KKStatus is an object since W1a and is not used here).

   W7b, no layout shift: order.html loads this file WITHOUT defer, just BEFORE the card list. Step 1 runs at
   once, before the list exists (so before it can be painted): it writes the stored key on <html> as
   data-kk-first, and order.css gives that card `order: -1`, so the list is first painted in the remembered
   order. Step 2 (when the page is parsed) moves the card in the DOM too, so the reading and Tab order match
   what is seen; the picture does not change, so nothing shifts. */
(function () {
  'use strict';
  var KEY = 'kk-loc';
  function read(k) { try { return window.sessionStorage.getItem(k || KEY); } catch (e) { return null; } }

  /* Step 1: before the list is parsed. Only a plain location key is written (letters, digits, dashes). */
  var early = read();
  if (early && /^[a-z0-9-]{1,40}$/.test(early)) document.documentElement.setAttribute('data-kk-first', early);

  /* Step 2: after parsing. */
  function start() {
    var list = document.querySelector('[data-order-list]'); if (!list) return;
    var store = window.KKStore || {
      get: function (k) { return read(k); },   /* W7c: uses its key argument, like window.KKStore.get */
      set: function (k, v) { try { window.sessionStorage.setItem(k, v); } catch (e) { /* storage blocked */ } }
    };
    var cards = Array.prototype.slice.call(list.children);
    var keys = cards.map(function (c) { return c.getAttribute('data-loc'); });

    var last = store.get(KEY);
    if (last && keys.indexOf(last) > 0) list.insertBefore(cards[keys.indexOf(last)], list.firstElementChild);

    list.addEventListener('click', function (e) {
      var a = e.target.closest ? e.target.closest('a[data-href="order"]') : null; if (!a) return;
      var k = a.getAttribute('data-loc'); if (k && keys.indexOf(k) !== -1) store.set(KEY, k);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
