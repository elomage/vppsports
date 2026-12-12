"""XDK -> GNSS piesaiste pēc pogu spiedienu atstarpēm (import_folder.match)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from positioning import import_folder as imp  # noqa: E402
from sync_button import Press  # noqa: E402

T0 = 1_800_000_000.0


def gnss(name, pico_ts, span=2000.0):
    g = imp.Gnss(Path(name), None, [Press(i + 1, t, 0) for i, t in enumerate(pico_ts)])
    g.pico_to_utc, g.t0, g.t1 = T0, T0, T0 + span
    g.span1 = g.t1
    return g


def xdk(name, press_ts, dur):
    return imp.Xdk(Path(name), None, [Press(i + 1, t, 0) for i, t in enumerate(press_ts)], 0.4, dur)


class MatchTest(unittest.TestCase):
    def test_greedy_assignment_and_windows(self):
        # GNSS: XDK A sākas 20 s (spiedieni 33.3, 33.6, 63.5), XDK B sākas 650 s (658.8, 686.0); trešais GNSS ieraksts
        # ar diviem spiedieniem, kuru atstarpe ~ sakrīt ar B (27.2 s), bet laikā pārklājas ar C (3 spiedieni).
        g1 = gnss("LOG00001.BIN", [33.3, 33.6, 63.5, 658.8, 686.0])
        g3 = gnss("LOG00003.BIN", [29.7, 56.95, 1110.1])
        a = xdk("LOG_001.CSV", [13.3, 13.6, 43.5], 600)
        b = xdk("LOG_002.CSV", [8.8, 36.0], 400)
        c = xdk("LOG_009.CSV", [20.0, 1100.4], 1170)
        links, left = imp.match([g1, g3], [a, b, c])
        got = {l["xdk"].log.name: l["gnss"].bin.name for l in links}
        self.assertEqual(got, {"LOG_001.CSV": "LOG00001.BIN", "LOG_002.CSV": "LOG00001.BIN", "LOG_009.CSV": "LOG00003.BIN"})
        self.assertEqual(left, [])
        la = next(l for l in links if l["xdk"] is a)
        self.assertAlmostEqual(la["clock0"], T0 + 20.0, places=3)
        # A un B logi vienā ierakstā nepārklājas
        lb = next(l for l in links if l["xdk"] is b)
        self.assertLessEqual(la["hi"], lb["lo"] + imp.WINDOW_SLACK_S)

    def test_no_pairs_leaves_unmatched(self):
        g = gnss("LOG00001.BIN", [10.0, 300.0])
        x = xdk("LOG_001.CSV", [1.0, 50.0], 100)
        links, left = imp.match([g], [x])
        self.assertEqual(links, [])
        self.assertEqual(left, [x])


if __name__ == "__main__":
    unittest.main()
