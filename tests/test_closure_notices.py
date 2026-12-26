import unittest

from mensa.closure_notices import parse_closures


def banner(message, kind="general"):
    return f'<aside id="infoleiste-{kind}" data-lang="de">{message}</aside>'


class ClosureNoticeTests(unittest.TestCase):
    def test_official_christmas_banner_preserves_inclusive_cross_year_dates(self):
        html = banner("""
            <div class="infoleiste-content-general">
                <button><span aria-hidden="true">&times;</span></button>
                Liebe Gäste, unsere Mensen sind vom 23.12.2026 bis zum 03.01.2027
                wegen der Weihnachtsferien geschlossen. Wir wünschen Ihnen allen frohe Weihnachten
                und einen guten Rutsch ins neue Jahr!
            </div>""")
        self.assertEqual(parse_closures(html), [
            {"start": "2026-12-23", "end": "2027-01-03", "reason": "christmas"},
        ])

    def test_saarbruecken_range_and_one_day_notices(self):
        html = banner("Wegen Sanierungsarbeiten bleibt die Mensa in Saarbrücken "
                      "vom <b>2.8.2030</b> bis einschließlich 15.8.2030 geschlossen.", "fachbereich")
        html += banner("Am 29.02.2032 bleiben alle Mensen geschlossen!")
        self.assertEqual(parse_closures(html), [
            {"start": "2030-08-02", "end": "2030-08-15", "reason": "renovation"},
            {"start": "2032-02-29", "end": "2032-02-29", "reason": "special"},
        ])

    def test_same_notice_in_both_banners_is_returned_once(self):
        text = "Die UdS-Mensa ist wegen der Semesterferien vom 1.3.2031&nbsp;– 5.3.2031 geschlossen."
        self.assertEqual(parse_closures(banner(text) + banner(text, "fachbereich")), [
            {"start": "2031-03-01", "end": "2031-03-05", "reason": "break"},
        ])

    def test_only_official_german_banners_provide_dates(self):
        text = "Die Mensa Saarbrücken bleibt am 01.06.2029 geschlossen."
        self.assertEqual(parse_closures(banner(text)), [
            {"start": "2029-06-01", "end": "2029-06-01", "reason": "special"},
        ])
        for html in (text, banner(text, "other"), banner(text).replace('lang="de"', 'lang="en"'),
                     banner(f"<script>{text}</script>"), banner(f"<button>{text}</button>"),
                     banner(text).removesuffix("</aside>")):
            with self.subTest(html=html):
                self.assertEqual(parse_closures(html), [])

    def test_no_inference_from_missing_data_other_sites_or_partial_closures(self):
        for text in (
            "Für die nächsten 2 Wochen liegen keine Daten vor.",
            "Die Mensa in Homburg bleibt am 01.06.2029 geschlossen.",
            "Die Mensa der htw saar ist am 01.06.2029 geschlossen.",
            "Die Cafeteria der Mensa Saarbrücken bleibt am 01.06.2029 geschlossen.",
            "Einige unserer Mensen sind am 01.06.2029 geschlossen.",
            "Alle Mensen außer der Mensa Saarbrücken sind am 01.06.2029 geschlossen.",
            "Die Mensa ist am 01.06.2029 ab 13:00 Uhr geschlossen.",
            "Am 01.06.2029 ist die Mensa nur abends geschlossen.",
            "Die Mensa ist am 01.06.2029 nicht geschlossen.",
            "Unsere Mensen sind am 01.06.2029 geschlossen, außer in Saarbrücken.",
            "Die Mensa ist am 01.06.2029 geöffnet. Die Cafeteria bleibt geschlossen.",
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_closures(banner(text)), [])

    def test_ambiguous_or_invalid_dates_never_become_single_days(self):
        for dates in ("vom 03.05.2030 bis 01.05.2030", "am 29.02.2030",
                      "vom 02.05.2030 bis 31.02.2030", "vom 02.05. bis zum 03.05.",
                      "ab 02.05.2030", "bis 03.05.2030", "am 02.05.2030 und 06.05.2030"):
            with self.subTest(dates=dates):
                self.assertEqual(parse_closures(banner(f"Alle Mensen sind {dates} geschlossen.")), [])

    def test_exceptions_in_adjacent_sentences_prevent_full_day_closure(self):
        closed = "Alle Mensen sind am 04.01.2027 geschlossen."
        for note in ("Ausgenommen ist die Mensa Saarbrücken.", "Dies gilt nur für den Abend.",
                     "Die Mensa Saarbrücken öffnet um 11 Uhr.", "Ausnahme: Campus D4.1."):
            with self.subTest(note=note):
                self.assertEqual(parse_closures(banner(f"{closed} {note}")), [])
                self.assertEqual(parse_closures(banner(f"{note} {closed}")), [])


if __name__ == "__main__":
    unittest.main()
