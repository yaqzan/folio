"""save_layout is the one path that rewrites a person's ranks: it must never drop, duplicate or
clobber a book, or touch someone else's board. claim locks a name to one device for good.
Also the list parser (format edge cases)."""

import json
import tempfile
import unittest
from pathlib import Path

from folio import store
from folio.__main__ import parse_line


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = store.connect(Path(self.tmp.name) / "t.sqlite")
        store.add_person(self.c, "Ana")
        store.add_person(self.c, "Ben")
        store.add_books(self.c, "Ana", [("Kokoro", "Natsume Soseki"), ("Stoner", "John Williams"), ("Hunger", "Knut Hamsun")])
        store.add_books(self.c, "Ben", [("Stoner", "John Williams"), ("Dune", "Frank Herbert")])
        self.c.commit()
        self.ids = store.layout(self.c, "Ana")[store.POOL]

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def lay(self, **kw):
        out = {t: [] for t in "SABCD"}
        out[store.POOL] = []
        out.update(kw)
        return out


class SaveLayout(Base):
    def test_save_moves_and_bumps_rev(self):
        a, b, c = self.ids
        r0 = store.rev(self.c, "Ana")
        r1 = store.save_layout(self.c, "Ana", r0, self.lay(S=[b, a], pool=[c]))
        self.assertEqual(r1, r0 + 1)
        self.assertEqual(store.layout(self.c, "Ana")["S"], [b, a])
        self.assertEqual(store.layout(self.c, "Ana")[store.POOL], [c])

    def test_one_persons_save_leaves_the_others_board_alone(self):
        a, b, c = self.ids
        h0 = store.rev(self.c, "Ben")
        hay = store.layout(self.c, "Ben")[store.POOL]
        store.save_layout(self.c, "Ana", store.rev(self.c, "Ana"), self.lay(S=[a, b, c]))
        self.assertEqual(store.layout(self.c, "Ben")[store.POOL], hay)
        self.assertEqual(store.rev(self.c, "Ben"), h0)

    def test_each_person_ranks_only_their_own_books(self):
        a, b, c = self.ids
        stoner, dune = store.layout(self.c, "Ben")[store.POOL]
        self.assertEqual(stoner, b)  # the shared book is one row
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM book").fetchone()[0], 4)
        with self.assertRaises(store.Invalid):  # Ana's books on Ben's board
            store.save_layout(self.c, "Ben", store.rev(self.c, "Ben"), self.lay(S=[a, b, c]))
        store.save_layout(self.c, "Ben", store.rev(self.c, "Ben"), self.lay(S=[dune], pool=[stoner]))
        self.assertEqual(store.layout(self.c, "Ana")[store.POOL], self.ids)

    def test_stale_rev_is_refused_and_changes_nothing(self):
        a, b, c = self.ids
        r0 = store.rev(self.c, "Ana")
        store.save_layout(self.c, "Ana", r0, self.lay(S=[a], pool=[b, c]))
        with self.assertRaises(store.Conflict):
            store.save_layout(self.c, "Ana", r0, self.lay(D=[a, b, c]))
        self.assertEqual(store.layout(self.c, "Ana")["S"], [a])

    def test_missing_duplicate_unknown_refused(self):
        a, b, c = self.ids
        r0 = store.rev(self.c, "Ana")
        for bad in (self.lay(S=[a, b]),                 # c dropped
                    self.lay(S=[a, b, c], A=[a]),       # a twice
                    self.lay(S=[a, b, c, 999]),         # unknown book
                    {**self.lay(pool=[a, b, c]), "Z": []},  # unknown tier
                    self.lay(S=[a, b, str(c)])):        # not an id
            with self.assertRaises(store.Invalid):
                store.save_layout(self.c, "Ana", r0, bad)
        self.assertEqual(store.layout(self.c, "Ana")[store.POOL], self.ids)
        self.assertEqual(store.rev(self.c, "Ana"), r0)

    def test_reimport_keeps_tiers_and_adds_only_to_that_person(self):
        a, b, c = self.ids
        store.save_layout(self.c, "Ana", store.rev(self.c, "Ana"), self.lay(S=[a, b, c]))
        added, held = store.add_books(self.c, "Ana", [("kokoro", "Natsume Sōseki"), ("Heaven", "Mieko Kawakami")])
        self.assertEqual(len(held), 1)
        self.assertEqual(store.layout(self.c, "Ana")["S"], [a, b, c])
        self.assertEqual(len(store.layout(self.c, "Ana")[store.POOL]), 1)
        self.assertEqual(len(store.layout(self.c, "Ben")[store.POOL]), 2)


class Remove(Base):
    def test_remove_takes_only_that_persons_rank_and_keeps_an_undo(self):
        a, b, c = self.ids
        store.save_layout(self.c, "Ana", store.rev(self.c, "Ana"), self.lay(S=[a, b], pool=[c]))
        before = store.layout(self.c, "Ana")
        removed, missing = store.remove_books(self.c, "Ana", [("Stoner", "John Williams"), ("Dune", "Frank Herbert")])
        self.assertEqual((removed, missing), (["Stoner"], ["Dune"]))
        self.assertEqual(store.layout(self.c, "Ana")["S"], [a])
        self.assertIn(b, store.layout(self.c, "Ben")[store.POOL])  # Ben still has Stoner
        snap = self.c.execute("SELECT layout FROM snapshot WHERE person='Ana' ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertEqual(json.loads(snap), before)
        # the board saves cleanly without the removed book
        store.save_layout(self.c, "Ana", store.rev(self.c, "Ana"), self.lay(S=[a], pool=[c]))


class Claim(Base):
    def test_a_name_locks_to_one_device(self):
        store.claim(self.c, "dev-1", "Ana")
        self.assertEqual(store.person_for(self.c, "dev-1"), "Ana")
        with self.assertRaises(store.ClaimError):
            store.claim(self.c, "dev-2", "Ana")          # taken
        with self.assertRaises(store.ClaimError):
            store.claim(self.c, "dev-1", "Ben")        # device already has a name
        with self.assertRaises(store.ClaimError):
            store.claim(self.c, "dev-3", "Nobody")        # no such person
        with self.assertRaises(store.ClaimError):
            store.claim(self.c, "", "Ben")             # no device id
        self.assertEqual(store.person_for(self.c, "dev-2"), None)
        self.assertEqual([p["claimed"] for p in store.people(self.c)], [True, False])

    def test_release_frees_the_name_and_keeps_the_board(self):
        a, b, c = self.ids
        store.claim(self.c, "dev-1", "Ana")
        store.save_layout(self.c, "Ana", store.rev(self.c, "Ana"), self.lay(S=[a, b, c]))
        self.assertEqual(store.release(self.c, "Ana"), "dev-1")
        store.claim(self.c, "dev-9", "Ana")
        self.assertEqual(store.layout(self.c, "Ana")["S"], [a, b, c])


class Migration(unittest.TestCase):
    def test_take_current_copies_the_old_board_and_its_rev(self):
        with tempfile.TemporaryDirectory() as d:
            c = store.connect(Path(d) / "t.sqlite")
            for n, (t, a) in enumerate([("Kokoro", ""), ("Stoner", ""), ("Hunger", "")]):
                c.execute("INSERT INTO book(title, author, match_key, added_at) VALUES (?,?,?,?)",
                          (t, a, store.match_key(t, a), store.now()))
            c.execute("INSERT INTO placement(book_id, tier_id, pos) VALUES (1,'S',0),(2,'A',0),(3,NULL,0)")
            c.execute("UPDATE meta SET value='149' WHERE key='rev'")
            c.commit()
            store.add_person(c, "Ana", take_current=True)
            store.add_person(c, "Cleo")
            ryan, clare, ryan_rev = store.layout(c, "Ana"), store.layout(c, "Cleo"), store.rev(c, "Ana")
            old = c.execute("SELECT COUNT(*) FROM placement").fetchone()[0]
            c.close()
        self.assertEqual((ryan["S"], ryan["A"], ryan[store.POOL]), ([1], [2], [3]))
        self.assertEqual(ryan_rev, 149)
        self.assertEqual(clare[store.POOL], [])
        self.assertEqual(old, 3)  # the old board is left as it was


class RetireTier(unittest.TestCase):
    def test_books_in_a_retired_tier_go_to_the_tray(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "t.sqlite"
            c = store.connect(path)
            store.add_person(c, "Ana")
            store.add_books(c, "Ana", [("Kokoro", ""), ("Stoner", ""), ("Hunger", "")])
            c.commit()
            a, b, x = store.layout(c, "Ana")[store.POOL]
            c.execute("INSERT INTO tier(id, label, color, sort) VALUES ('F','F','#000',9)")
            c.execute("UPDATE rank SET tier_id='F' WHERE book_id IN (?,?)", (a, b))
            c.execute("UPDATE rank SET pos=0 WHERE book_id=?", (x,))
            c.commit(); c.close()
            c = store.connect(path)  # reconnecting runs the retirement
            lay = store.layout(c, "Ana")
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
