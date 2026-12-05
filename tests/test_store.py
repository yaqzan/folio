"""save_layout is the one path that rewrites every placement: it must never drop, duplicate or
clobber a book. Also the list parser (format edge cases)."""

import tempfile
import unittest
from pathlib import Path

from folio import store
from folio.__main__ import parse_line


class SaveLayout(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = store.connect(Path(self.tmp.name) / "t.sqlite")
        store.add_books(self.c, [("Kokoro", "Natsume Soseki"), ("Stoner", "John Williams"), ("Hunger", "Knut Hamsun")])
        self.c.commit()
        self.ids = store.layout(self.c)[store.POOL]

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def lay(self, **kw):
        out = {t: [] for t in "SABCD"}
        out[store.POOL] = []
        out.update(kw)
        return out

    def test_save_moves_and_bumps_rev(self):
        a, b, c = self.ids
        r0 = store.rev(self.c)
        r1 = store.save_layout(self.c, r0, self.lay(S=[b, a], pool=[c]))
        self.assertEqual(r1, r0 + 1)
        self.assertEqual(store.layout(self.c)["S"], [b, a])
        self.assertEqual(store.layout(self.c)[store.POOL], [c])

    def test_stale_rev_is_refused_and_changes_nothing(self):
        a, b, c = self.ids
        r0 = store.rev(self.c)
        store.save_layout(self.c, r0, self.lay(S=[a], pool=[b, c]))
        with self.assertRaises(store.Conflict):
            store.save_layout(self.c, r0, self.lay(D=[a, b, c]))
        self.assertEqual(store.layout(self.c)["S"], [a])

    def test_missing_duplicate_unknown_refused(self):
        a, b, c = self.ids
        r0 = store.rev(self.c)
        for bad in (self.lay(S=[a, b]),                 # c dropped
                    self.lay(S=[a, b, c], A=[a]),       # a twice
                    self.lay(S=[a, b, c, 999]),         # unknown book
                    {**self.lay(pool=[a, b, c]), "Z": []},  # unknown tier
                    self.lay(S=[a, b, str(c)])):        # not an id
            with self.assertRaises(store.Invalid):
                store.save_layout(self.c, r0, bad)
        self.assertEqual(store.layout(self.c)[store.POOL], self.ids)
        self.assertEqual(store.rev(self.c), r0)

    def test_reimport_keeps_tiers(self):
        a, b, c = self.ids
        store.save_layout(self.c, store.rev(self.c), self.lay(S=[a, b, c]))
        added, held = store.add_books(self.c, [("kokoro", "Natsume Sōseki"), ("Heaven", "Mieko Kawakami")])
        self.assertEqual(len(held), 1)
        lay = store.layout(self.c)
        self.assertEqual(lay["S"], [a, b, c])
        self.assertEqual(len(lay[store.POOL]), 1)


class RetireTier(unittest.TestCase):
    def test_books_in_a_retired_tier_go_to_the_tray(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "t.sqlite"
            c = store.connect(path)
            store.add_books(c, [("Kokoro", ""), ("Stoner", ""), ("Hunger", "")])
            c.commit()
            a, b, x = store.layout(c)[store.POOL]
            c.execute("INSERT INTO tier(id, label, color, sort) VALUES ('F','F','#000',9)")
            c.execute("UPDATE placement SET tier_id='F' WHERE book_id IN (?,?)", (a, b))
            c.execute("UPDATE placement SET pos=0 WHERE book_id=?", (x,))
            c.commit(); c.close()
            c = store.connect(path)  # reconnecting runs the retirement
            lay = store.layout(c)
            c.close()
        self.assertNotIn("F", lay)
        self.assertEqual(sorted(lay[store.POOL]), sorted([a, b, x]))


class ParseLine(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(parse_line("Kokoro | Natsume Soseki"), ("Kokoro", "Natsume Soseki"))
        self.assertEqual(parse_line("12. Hunger - Knut Hamsun"), ("Hunger", "Knut Hamsun"))
        self.assertEqual(parse_line("Stoner by John Williams"), ("Stoner", "John Williams"))
        self.assertEqual(parse_line("Self-Portraits - Osamu Dazai"), ("Self-Portraits", "Osamu Dazai"))
        self.assertEqual(parse_line("The Iliad"), ("The Iliad", ""))
        self.assertIsNone(parse_line("# comment"))


if __name__ == "__main__":
    unittest.main()
