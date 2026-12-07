"""Tests for the documentary system (no internet needed): python docu/tests/test_docu.py"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assets  # noqa: E402
import finance  # noqa: E402
import package  # noqa: E402
import research  # noqa: E402
import script  # noqa: E402
import subtitles  # noqa: E402


def base_script(**kw):
    s = {"title": "T", "category": "finance", "format": "short", "description": "d",
         "sources": {"a": {"url": "https://example.org/a", "title": "A", "publisher": "P", "accessed": "2026-12-06"}},
         "claims": {"c1": {"text": "x", "sources": ["a"], "kind": "fact"}},
         "assumptions": ["6% a year, compounded monthly"],
         "calcs": {"k1": {"fn": "fv_monthly", "args": {"pmt": 200, "annual_rate": 0.06, "years": 40}}},
         "scenes": [{"id": "s01", "section": "hook", "narration": "Two hundred dollars a month can grow a lot. " * 2,
                     "numbers": [{"say": "$398,298", "calc": "k1"}], "visual": {"type": "title", "title": "Hi"}},
                    {"id": "s02", "section": "story", "narration": "word " * 40, "claims": ["c1"],
                     "visual": {"type": "text", "items": ["a"]}},
                    {"id": "s03", "section": "conclusion", "narration": "Start early and stay steady. " * 2,
                     "visual": {"type": "title", "title": "End"}}]}
    s.update(kw)
    return s


class Finance(unittest.TestCase):
    def test_compound(self):
        # 200 * ((1 + 0.005)^480 - 1) / 0.005, worked by hand: about 398,298
        self.assertAlmostEqual(finance.fv_monthly(200, 0.06, 40), 398298.15, delta=0.5)
        self.assertEqual(finance.contributed(200, 40), 96000)
        self.assertAlmostEqual(finance.growth_monthly(200, 0.06, 40), 302298.15, delta=0.5)
        self.assertAlmostEqual(finance.fv_monthly(200, 0.0, 10), 24000)
        self.assertAlmostEqual(finance.fv_monthly(100, 0.12, 1, "start"), 100 * ((1.01 ** 12 - 1) / 0.01) * 1.01)

    def test_doubling(self):
        self.assertAlmostEqual(finance.years_to_double(0.06), 11.896, places=2)
        self.assertEqual(finance.rule_of_72(0.06), 12)

    def test_tfsa(self):
        self.assertEqual(finance.tfsa_limit(2015), 10000)
        self.assertEqual(finance.tfsa_room(2009, 2026), 109000)     # CRA cumulative room for 2026
        with self.assertRaises(KeyError):
            finance.tfsa_limit(2031)
        self.assertEqual(finance.tfsa_next_room(6000, 4000, 2026), 17000)   # CRA's own worked example
        self.assertAlmostEqual(finance.tfsa_excess_tax(4000, 3), 120)

    def test_amounts(self):
        self.assertEqual(finance.parse_amount("$398,298"), 398298)
        self.assertEqual(finance.parse_amount("398 298 $"), 398298)
        self.assertEqual(finance.parse_amount("6,5 %"), 6.5)
        self.assertEqual(finance.parse_amount("1.5 million"), 1.5e6)
        self.assertEqual(finance.fmt_amount(398298.15, 1000), "$398,000")
        self.assertEqual(finance.fmt_amount(398298.15, 1, "$", "fr"), "398 298 $")
        ok, *_ = finance.check_number({"say": "$398,000", "calc": "k1", "round": 1000}, base_script()["calcs"])
        self.assertTrue(ok)
        ok, *_ = finance.check_number({"say": "$400,000", "calc": "k1", "round": 1000}, base_script()["calcs"])
        self.assertFalse(ok)


class Script(unittest.TestCase):
    def errors(self, s):
        return script.validate(s)[0]

    def test_good(self):
        self.assertEqual(self.errors(base_script()), [])

    def test_wrong_number(self):
        s = base_script()
        s["scenes"][0]["numbers"] = [{"say": "$500,000", "calc": "k1"}]
        self.assertTrue(any("calculation gives" in e for e in self.errors(s)))

    def test_number_without_source(self):
        s = base_script()
        s["scenes"][1]["narration"] = "In 1942 something happened."
        s["scenes"][1]["claims"] = []
        self.assertTrue(any("no claim or calc" in e for e in self.errors(s)))

    def test_claim_needs_source(self):
        s = base_script(claims={"c1": {"text": "x", "sources": [], "kind": "fact"}})
        self.assertTrue(any("no source" in e for e in self.errors(s)))

    def test_welcome_back(self):
        s = base_script()
        s["scenes"][0]["narration"] = "Welcome back to the channel! " + s["scenes"][0]["narration"]
        self.assertTrue(any("welcome back" in e for e in self.errors(s)))

    def test_hook_and_conclusion(self):
        s = base_script()
        s["scenes"] = s["scenes"][1:]
        self.assertTrue(any("hook" in e for e in self.errors(s)))

    def test_assumptions_required(self):
        s = base_script(assumptions=[])
        self.assertTrue(any("assumptions" in e for e in self.errors(s)))

    def test_quote_scene_needs_claim_quote(self):
        s = base_script()
        s["scenes"][1]["visual"] = {"type": "quote"}
        self.assertTrue(any("quote scene" in e for e in self.errors(s)))

    def test_document_needs_real_asset(self):
        s = base_script()
        s["scenes"][1]["visual"] = {"type": "document"}
        self.assertTrue(any("archival document" in e for e in self.errors(s)))

    def test_retention_gap(self):
        s = base_script(format="standard")
        s["scenes"][1]["narration"] = "word " * 200
        W = script.validate(s)[1]
        self.assertTrue(any("retention" in w for w in W))


class Quotes(unittest.TestCase):
    def test_quote_must_be_in_source(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "research"))
            with open(os.path.join(d, "research", "a.txt"), "w", encoding="utf8") as f:
                f.write("https://example.org/a\nHe said “not one step back” to them.")
            s = base_script()
            s["claims"]["c1"]["quote"] = "Not one step back"
            E, W, _ = research.check(s, d, online=False)
            self.assertEqual(E, [])
            s["claims"]["c1"]["quote"] = "Never retreat"
            E, W, _ = research.check(s, d, online=False)
            self.assertTrue(any("not in its source" in e for e in E))


class Licences(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(assets.licence_kind("pd")[0], "pd")
        self.assertEqual(assets.licence_kind("cc0")[0], "cc0")
        self.assertEqual(assets.licence_kind("cc-by-4.0")[0], "cc-by")
        self.assertEqual(assets.licence_kind("cc-by-sa-3.0-de")[0], "cc-by-sa")
        for bad in ("cc-by-nc-4.0", "cc-by-nc-sa-2.0", "cc-by-nd-4.0", "gfdl", "", "fair use"):
            self.assertIsNone(assets.licence_kind(bad)[0], bad)


class Packaging(unittest.TestCase):
    def tl(self, starts, total):
        return {"total": total, "scenes": [{"start": t, "chapter": "C%d" % i} for i, t in enumerate(starts)]}

    def test_chapters(self):
        s = {"format": "standard"}
        lines, warn = package.chapters(s, self.tl([0, 40, 100], 300), "en")
        self.assertEqual(lines, ["0:00 C0", "0:40 C1", "1:40 C2"])
        lines, warn = package.chapters(s, self.tl([0, 40], 300), "en")
        self.assertEqual(lines, [])                     # fewer than 3
        lines, warn = package.chapters(s, self.tl([0, 5, 100], 300), "en")
        self.assertEqual(lines, [])                     # one under 10 s
        lines, warn = package.chapters(s, self.tl([12, 60, 120], 300), "en")
        self.assertEqual(lines[0], "0:00 Intro")        # first always 0:00

    def test_disclaimer(self):
        s = base_script()
        desc, _ = package.description(s, {"total": 40, "scenes": [], "music": "generated pad"}, {}, "en")
        self.assertIn("not financial", desc)
        self.assertIn("https://example.org/a", desc)


class Subs(unittest.TestCase):
    def test_align_and_srt(self):
        words = [{"w": "In", "start": 0.1, "end": 0.3}, {"w": "August 1942", "start": 0.3, "end": 1.8},
                 {"w": "it", "start": 2.0, "end": 2.2}, {"w": "began", "start": 2.2, "end": 2.6}]
        toks = subtitles.align("In August 1942, it began.", words)
        self.assertEqual([t["w"] for t in toks], ["In", "August", "1942,", "it", "began."])
        self.assertAlmostEqual(toks[2]["start"], 1.05)
        srt = subtitles.srt(subtitles.cues(toks))
        self.assertIn("00:00:00,100 --> ", srt)
        self.assertIn("In August 1942, it began.", srt)


if __name__ == "__main__":
    unittest.main(verbosity=1)
