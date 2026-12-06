"""Story text loader (W3c): src/content/story.html -> heading and paragraphs, escaped again.

    site/.venv/Scripts/python.exe -m unittest discover -s site/tools/tests -p "test_story.py"
"""
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
SITE = TOOLS.parent
sys.path.insert(0, str(TOOLS))

from kk import pages  # noqa: E402

FORBIDDEN_WORDS = ("halal", "gluten", "award", "since 19", "since 20", "family", "review", "hookah", "karma fusion")


class LoadStory(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "story.html"
            p.write_text(text, encoding="utf-8")
            return pages.load_story(p)

    def test_real_story(self):
        s = pages.load_story(SITE / "src" / "content" / "story.html")
        self.assertIn("<em>", str(s["heading"]))
        self.assertGreaterEqual(len(s["paras"]), 1)
        self.assertEqual(s["lede"], s["paras"][0])
        self.assertLessEqual(s["words"], 150)                 # card W3c: 80 to 150 words, never padded
        text = " ".join(str(x) for x in s["paras"]).lower() + str(s["heading"]).lower()
        for w in FORBIDDEN_WORDS:
            self.assertNotIn(w, text, w)

    def test_text_is_escaped(self):
        s = self.load("<!-- c --><h2>A &amp; B</h2><p>x &lt;b&gt; <em>y</em></p>")
        self.assertEqual(str(s["heading"]), "A &amp; B")
        self.assertEqual(str(s["paras"][0]), "x &lt;b&gt; <em>y</em>")

    def test_rejects(self):
        bad = ["<p>no heading</p>",
               "<h2>a</h2>",
               "<h2>a</h2><h2>b</h2><p>c</p>",
               '<h2>a</h2><p class="x">c</p>',
               '<h2>a</h2><p>c <a href="/">d</a></p>',
               "<h2>a</h2><script>x()</script><p>c</p>",
               "<h2>a</h2>loose text<p>c</p>",
               "<h2>a</h2><p>c"]
        for text in bad:
            with self.assertRaises(pages.PagesError, msg=text):
                self.load(text)

    def test_missing_file(self):
        with self.assertRaises(pages.PagesError):
            pages.load_story(Path(tempfile.gettempdir()) / "no-such-story-file.html")


if __name__ == "__main__":
    unittest.main()
