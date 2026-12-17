/* WebMCP: lets an AI agent in the browser ask for restaurant facts, search the menu and open a page of
   this site. It only reads /agent-data.json (written by tools/build.py) and follows this site's own links;
   it sends nothing and fills in no form. Does nothing in browsers without the WebMCP API. */
(function () {
  "use strict";
  var mc = document.modelContext || navigator.modelContext;
  if (!mc) { return; }

  var loaded = null;
  function data() {
    if (!loaded) {
      loaded = fetch("/agent-data.json", { credentials: "omit" }).then(function (r) {
        if (!r.ok) { throw new Error("HTTP " + r.status); }
        return r.json();
      }).catch(function (e) { loaded = null; throw e; });
    }
    return loaded;
  }

  var RESTAURANT = { type: "string", enum: ["grapevine", "dallas"], description: "Which restaurant." };
  var PAGES = {
    restaurant: function (k) { return "/" + k + "/"; },
    menu: function (k) { return "/menu/" + k + "/"; },
    order: function () { return "/order/"; },
    reserve: function () { return "/reserve/"; },
    contact: function () { return "/contact/"; },
    catering: function () { return "/catering/"; }
  };

  function answer(value) { return JSON.stringify(value); }
  function has(obj, key) { return Object.prototype.hasOwnProperty.call(obj, key); }
  function plain(text) { return String(text).toLowerCase().replace(/[éè]/g, "e"); }

  function info(input) {
    var key = input && input.restaurant;
    return data().then(function (d) {
      var rows = {};
      Object.keys(d.restaurants).forEach(function (k) {
        if (key && k !== key) { return; }
        var row = {};
        Object.keys(d.restaurants[k]).forEach(function (f) { if (f !== "menu") { row[f] = d.restaurants[k][f]; } });
        rows[k] = row;
      });
      return answer({ name: d.name, website: d.website, cuisine: d.cuisine, updated: d.updated, restaurants: rows });
    });
  }

  function search(input) {
    var key = input && input.restaurant;
    var words = plain((input && input.query) || "").split(/\s+/).filter(Boolean).slice(0, 8);
    return data().then(function (d) {
      if (!has(d.restaurants, key)) { return answer({ error: "Say which restaurant: grapevine or dallas." }); }
      var row = d.restaurants[key];
      if (!words.length) {
        return answer({ restaurant: key, full_menu: row.links.menu, sections: row.menu.map(function (s) {
          return { section: s.category, items: s.items.length };
        }) });
      }
      var found = [];
      row.menu.forEach(function (s) {
        s.items.forEach(function (i) {
          var hay = plain([s.category, i.name, i.description || "", i.price, i.vegetarian ? "vegetarian" : ""].join(" "));
          if (words.every(function (w) { return hay.indexOf(w) !== -1; })) {
            found.push({ section: s.category, name: i.name, price: i.price, description: i.description || "" });
          }
        });
      });
      return answer({ restaurant: key, matches: found.length, items: found.slice(0, 40), full_menu: row.links.menu });
    });
  }

  function open(input) {
    var key = input && input.restaurant;
    var page = input && input.page;
    if (!has(PAGES, page) || (key !== "grapevine" && key !== "dallas")) {
      return Promise.resolve(answer({ error: "Give a restaurant (grapevine or dallas) and a page." }));
    }
    var url = PAGES[page](key) + "?loc=" + key;
    window.setTimeout(function () { window.location.assign(url); }, 50);
    return Promise.resolve(answer({ opening: url }));
  }

  var tools = [
    {
      name: "get_restaurant_info",
      description: "Address, phone, opening hours, happy hour, common questions and order, reservation and " +
        "directions links for Karmma & Kocktails in Grapevine or Dallas (both when none is given).",
      inputSchema: { type: "object", properties: { restaurant: RESTAURANT } },
      annotations: { readOnlyHint: true },
      execute: info
    },
    {
      name: "search_menu",
      description: "Dishes and drinks with prices from one restaurant menu, for words such as momo or " +
        "chicken biryani. Without words it lists the menu sections.",
      inputSchema: {
        type: "object",
        properties: { restaurant: RESTAURANT, query: { type: "string", description: "Words to look for." } },
        required: ["restaurant"]
      },
      annotations: { readOnlyHint: true },
      execute: search
    },
    {
      name: "open_page",
      description: "Open a page of this website for one restaurant: its own page, menu, online ordering, " +
        "reservations, contact or catering.",
      inputSchema: {
        type: "object",
        properties: { restaurant: RESTAURANT, page: { type: "string", enum: Object.keys(PAGES) } },
        required: ["restaurant", "page"]
      },
      execute: open
    }
  ];

  var abort = typeof AbortController === "function" ? new AbortController() : null;
  if (mc.registerTool) {
    tools.forEach(function (tool) {
      try {
        var done = mc.registerTool(tool, abort ? { signal: abort.signal } : undefined);
        if (done && done.catch) { done.catch(function () {}); }
      } catch (e) { /* a browser with another version of the API: the site works without the tool */ }
    });
  } else if (mc.provideContext) {
    try { mc.provideContext({ tools: tools }); } catch (e) { /* as above */ }
  }
  if (abort) {
    window.addEventListener("pagehide", function (e) { if (!e.persisted) { abort.abort(); } });
  }
}());
