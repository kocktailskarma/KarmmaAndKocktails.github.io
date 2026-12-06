"""Hours helper: past-midnight closing, grouping, the neutral line and the launch gate (W2b, SCOPE 26d).

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_hours.py"
"""
import copy
import sys
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))

from kk import hours  # noqa: E402
from kk.marks import Marks  # noqa: E402


def week(mon_thu=("11:00", "00:00", True), fri_sat=("11:00", "02:00", True), sun=("12:00", "00:00", True)):
    rows = []
    for d in hours.DAYS:
        o, c, n = sun if d == "sun" else fri_sat if d in ("fri", "sat") else mon_thu
        rows.append({"day": d, "closed": False, "open": o, "close": c, "closes_next_day": n})
    return rows


def data(gate=True, accept=False, gv_confirmed=False, dl_confirmed=True):
    return {
        "site": {"release": {"mode": "preview", "hours_launch_gate": gate, "accept_unconfirmed_hours": accept,
                             "story_approved": False}},
        "locations": {
            "grapevine": {"short": "Grapevine", "phone": "(682) 223-1123", "tel": "tel:+16822231123"},
            "dallas": {"short": "Dallas", "phone": "(469) 722-1100", "tel": "tel:+14697221100"},
        },
        "hours": {
            "grapevine": {"confirmed": gv_confirmed, "week": week(), "special_days": [], "happy_hour": {}},
            "dallas": {"confirmed": dl_confirmed, "week": week(), "special_days": [], "happy_hour": {}},
        },
    }


class TimeFormat(unittest.TestCase):
    def test_short_and_long(self):
        self.assertEqual(hours.fmt_short("11:00"), "11 AM")
        self.assertEqual(hours.fmt_short("00:00"), "12 AM")
        self.assertEqual(hours.fmt_short("12:00"), "12 PM")
        self.assertEqual(hours.fmt_short("16:30"), "4:30 PM")
        self.assertEqual(hours.fmt_long("02:00"), "2:00 AM")

    def test_past_midnight(self):
        row = {"day": "fri", "closed": False, "open": "11:00", "close": "02:00", "closes_next_day": True}
        self.assertEqual(hours.span(row), (660, 1560))           # 2 AM the next day = 26:00
        self.assertEqual(hours.day_short(row), "11 AM–2 AM")
        self.assertEqual(hours.day_long(row), "11:00 AM to 2:00 AM")
        same_day = {"day": "mon", "closed": False, "open": "11:00", "close": "22:00", "closes_next_day": False}
        self.assertEqual(hours.span(same_day), (660, 1320))
        self.assertIsNone(hours.span({"day": "mon", "closed": True}))

    def test_grouping_monday_first(self):
        self.assertEqual(hours.grouped(week()), [("Mon–Thu", "11 AM–12 AM"), ("Fri–Sat", "11 AM–2 AM"),
                                                 ("Sun", "12 PM–12 AM")])

    def test_js_week_sunday_first(self):
        js = hours.js_week(week())
        self.assertEqual(js[0], {"open": 720, "close": 1440})
        self.assertEqual(js[5], {"open": 660, "close": 1560})


class HoursRule(unittest.TestCase):
    """SCOPE check 26d (build part): gate off, Grapevine unconfirmed, Dallas confirmed."""

    def test_gate_off_raises_nothing(self):
        self.assertEqual(hours.gate_problems(data(gate=False)), [])

    def test_gate_on_reports_grapevine(self):
        probs = hours.gate_problems(data(gate=True))
        self.assertEqual(len(probs), 1)
        self.assertIn("Grapevine", probs[0])

    def test_gate_on_but_accepted(self):
        self.assertEqual(hours.gate_problems(data(gate=True, accept=True)), [])

    def test_production_neutral_line_for_unconfirmed(self):
        d = data(gate=False)
        r = hours.HoursRenderer(d, "production", Marks("production"))
        for style in ("list", "table", "rows"):
            gv = str(r.block("grapevine", style))
            self.assertIn("Hours being confirmed. Call", gv)
            self.assertIn('href="tel:+16822231123"', gv)
            self.assertNotIn("11 AM", gv)
            self.assertNotIn("11:00 AM", gv)
            self.assertNotIn("kk-mark", gv)
            dl = str(r.block("dallas", style))
            self.assertNotIn("Hours being confirmed", dl)
            self.assertNotIn("kk-mark", dl)
            self.assertTrue("11 AM" in dl or "11:00 AM" in dl)

    def test_production_accepted_shows_times_without_mark(self):
        r = hours.HoursRenderer(data(accept=True), "production", Marks("production"))
        out = str(r.block("grapevine", "list"))
        self.assertIn("11 AM", out)
        self.assertNotIn("kk-mark", out)

    def test_preview_times_with_mark(self):
        r = hours.HoursRenderer(data(), "preview", Marks("preview"))
        gv = str(r.block("grapevine", "list"))
        self.assertIn("11 AM", gv)
        self.assertIn("kk-mark kk-mark--hours", gv)
        self.assertIn('data-loc="grapevine"', gv)
        self.assertNotIn("kk-mark", str(r.block("dallas", "list")))

    def test_status_is_always_neutral(self):
        for mode in ("preview", "production"):
            r = hours.HoursRenderer(data(dl_confirmed=True), mode, Marks(mode))
            for loc in ("grapevine", "dallas"):
                s = str(r.status(loc))
                self.assertTrue(s.startswith("Hours being confirmed. Call <a href=\"tel:"))
                self.assertNotIn("Open", s)
                self.assertNotIn("Closed", s)

    def test_closed_day(self):
        d = data(dl_confirmed=True)
        d["hours"]["dallas"]["week"][1] = {"day": "mon", "closed": True}
        out = str(hours.HoursRenderer(d, "production", Marks("production")).block("dallas", "list"))
        self.assertIn("<span>Mon</span> Closed", out)

    def test_unknown_style(self):
        with self.assertRaises(ValueError):
            hours.HoursRenderer(data(), "preview", Marks("preview")).block("dallas", "fancy")


CASES_FILE = Path(__file__).resolve().parent / "test_status_cases.json"


class LiveStatusCases(unittest.TestCase):
    """W1a, SCOPE 26b/26c/26d (status part): the shared table that status.js must also pass
    (test_status_browser.py). Unconfirmed hours give the neutral line in every mode and with any
    release flags; confirmed hours give the computed status."""

    @classmethod
    def setUpClass(cls):
        import json
        cls.doc = json.loads(CASES_FILE.read_text(encoding="utf-8"))

    def case_data(self, row):
        fx = self.doc["fixture"]
        d = {"site": {"time_zone": self.doc["time_zone"],
                      "release": {"mode": row["mode"], "hours_launch_gate": row["hours_launch_gate"],
                                  "accept_unconfirmed_hours": row["accept_unconfirmed_hours"], "story_approved": False}},
             "locations": copy.deepcopy(fx["locations"]), "hours": {}}
        for loc, H in fx["hours"].items():
            d["hours"][loc] = dict(copy.deepcopy(H), confirmed=(row["confirmed"] if loc == row["loc"] else False),
                                   happy_hour={"placeholder": "test", "blocks_launch": False})
        return d

    def test_table_shape(self):
        rows = self.doc["cases"]
        ids = [r["id"] for r in rows]
        self.assertEqual(len(ids), len(set(ids)), "case ids must be unique")
        for loc in ("grapevine", "dallas"):
            un = [r for r in rows if r["loc"] == loc and not r["confirmed"]]
            # at least one unconfirmed row inside the listed hours (Sat 01:30) and one outside (Tue 09:00)
            self.assertTrue(any(r["central"].startswith("2026-12-05T01:30") for r in un), loc)
            self.assertTrue(any(r["central"].startswith("2026-12-08T09:00") for r in un), loc)
        prod = [r for r in rows if r["mode"] == "production"]
        self.assertTrue(any(r["accept_unconfirmed_hours"] and not r["confirmed"] for r in prod))
        self.assertTrue(any(not r["hours_launch_gate"] and not r["confirmed"] for r in prod))
        self.assertTrue(any(r["confirmed"] for r in prod))

    def test_local_and_central_are_one_instant(self):
        from datetime import datetime
        try:
            from zoneinfo import ZoneInfo
            ZoneInfo("America/Chicago")
        except Exception:   # no tz database on this Python (Windows without tzdata): offsets checked only
            ZoneInfo = None
        for r in self.doc["cases"]:
            loc_dt, ct = datetime.fromisoformat(r["local"]), datetime.fromisoformat(r["central"])
            self.assertEqual(loc_dt, ct, r["id"])
            if ZoneInfo:
                self.assertEqual(loc_dt.utcoffset(), loc_dt.astimezone(ZoneInfo(r["zone"])).utcoffset(), r["id"])
                self.assertEqual(ct.utcoffset(), ct.astimezone(ZoneInfo("America/Chicago")).utcoffset(), r["id"])

    def test_fixture_phones_match_the_site_data(self):
        import json
        real = json.loads((TOOLS.parent / "src" / "data" / "locations.json").read_text(encoding="utf-8"))
        for loc, L in self.doc["fixture"]["locations"].items():
            self.assertEqual((L["phone"], L["tel"]), (real[loc]["phone"], real[loc]["tel"]), loc)

    def test_every_case(self):
        from datetime import datetime
        for r in self.doc["cases"]:
            with self.subTest(r["id"]):
                d = self.case_data(r)
                got = hours.live_status(d, r["loc"], datetime.fromisoformat(r["central"]))
                self.assertEqual(got["text"], r["expected"])
                if r["confirmed"]:
                    self.assertNotEqual(got["state"], "neutral")
                    self.assertNotIn("tel", got)
                else:
                    self.assertEqual(got["state"], "neutral")
                    self.assertEqual(got["tel"], r["tel"])
                    for word in ("Open", "Closed", "Closing"):
                        self.assertNotIn(word, got["text"])
                # the static line written by the build is neutral whatever the row says
                s = str(hours.HoursRenderer(d, r["mode"], Marks(r["mode"])).status(r["loc"]))
                self.assertIn('Hours being confirmed. Call <a href="tel:', s)

    def test_release_flags_never_change_the_status(self):
        from datetime import datetime
        base = next(r for r in self.doc["cases"] if r["id"] == "unconf-sat-0130-gv")
        for mode in ("preview", "production"):
            for gate in (True, False):
                for accept in (True, False):
                    r = dict(base, mode=mode, hours_launch_gate=gate, accept_unconfirmed_hours=accept)
                    got = hours.live_status(self.case_data(r), "grapevine", datetime.fromisoformat(r["central"]))
                    self.assertEqual(got["text"], "Hours being confirmed. Call (682) 223-1123.")
                    r["confirmed"] = True
                    got = hours.live_status(self.case_data(r), "grapevine", datetime.fromisoformat(r["central"]))
                    self.assertEqual(got["text"], "Closing soon · closes at 2:00 AM")

    def test_fmt_min_matches_fmt_long(self):
        for hhmm in ("00:00", "02:00", "11:00", "12:00", "18:30", "23:59"):
            self.assertEqual(hours.fmt_min(hours.minutes(hhmm)), hours.fmt_long(hhmm))
        self.assertEqual(hours.fmt_min(1560), "2:00 AM")


if __name__ == "__main__":
    unittest.main()
