"""Security, 2026-12-22: a visitor's path never reaches the disk outside web/. On Windows a `C:` or
`\\\\host\\share` path replaced WEB_DIR in the join, and resolving a share makes the box offer its
password hash to that host."""

import unittest
from pathlib import Path
from unittest import mock

from folio import WEB_DIR
from folio.serve import static_file


class StaticPath(unittest.TestCase):
    def test_a_web_path_never_reaches_the_disk_outside_web(self):
        touched = []
        real = Path.resolve

        def spy(self, *a, **k):
            touched.append(str(self))
            return real(self, *a, **k)

        bad = ["\\\\evil\\share\\x", "\\index.html", "C:/Windows/win.ini",
               "C:/Development/Folio/web/index.html", "../folio/serve.py", "a/../../x", "//evil/share"]
        with mock.patch.object(Path, "resolve", spy):
            for rel in bad:
                self.assertIsNone(static_file(rel), rel)
        self.assertEqual(touched, [])
        self.assertEqual(static_file("index.html"), (WEB_DIR / "index.html").resolve())


if __name__ == "__main__":
    unittest.main()
