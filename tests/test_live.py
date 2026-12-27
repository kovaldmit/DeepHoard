"""python -m unittest discover -s tests

The finds of a book that is still being read (search.py --live), in the list of the book and in the overview."""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("DEEPHOARD_OUT", tempfile.mkdtemp(prefix="deephoard-test-"))
from deephoard import app  # noqa: E402
from deephoard import overview as OV  # noqa: E402


def row(frame, score):
    return {"frame": frame, "image": frame + ".jpg", "bbox": [0, 0, 100, 20], "span_x": [10, 60], "score": score, "text": "x",
            "mark": [0, 1], "crop": f"{frame}.jpg"}


def queries(*names):
    return {"threshold_5pct": 1.0, "queries": [{"query": q, "per_book": {app.KEY: {"frames": 1, "above_5pct": 1, "above_2pct": 1}}} for q in names]}


class Live(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name) / "job"
        self.d.mkdir()
        self.j = {"id": "live-test", "name": "Book", "pages": tmp.name, "queries": ["Корко", "Сыруть"]}
        jobs = object.__new__(app.Jobs)              # without the worker of the queue
        jobs.jobs, jobs.fcache, jobs.vcache, jobs.rcache, jobs.rlock = {"live-test": self.j}, {}, {}, {}, threading.Lock()
        jobs.dir = lambda j: self.d
        for p in (mock.patch.object(app, "JOBS", jobs, create=True),
                  mock.patch.object(app, "origin", lambda j, frame: None),
                  mock.patch.object(app, "OUT", Path(tmp.name)), mock.patch.object(app, "overview_books", lambda: []),
                  mock.patch.object(app, "marks_rev", lambda jid: 0), mock.patch.object(app, "get_mark", lambda *a: {"status": ""}),
                  mock.patch.object(OV, "owner", lambda books: lambda book, page: (book, page)),
                  mock.patch.dict(app._PLACES, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def put(self, name, q, live, *rows):
        (self.d / f"{app.safe_name(q)}{'.live' if live else ''}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        (self.d / name).write_text(json.dumps(queries(q)), encoding="utf-8")

    def overview(self):
        return {r["q"]: r["sure"] + r["maybe"] for r in app.overview_finds({})["rows"]}

    def test_first_reading(self):
        self.put("live.json", "Корко", True, row("1", 5), row("2", 4))
        self.assertEqual([r["frame"] for r in app.JOBS.rows("live-test", "Корко")], ["1", "2"])
        self.assertEqual(self.overview()["Корко"], 2)

    def test_new_surname_in_a_read_book(self):
        """The final report of one surname and the finds so far of another: the overview shows both."""
        self.put("summary.json", "Корко", False, row("1", 5))
        self.put("live.json", "Сыруть", True, row("3", 5))
        got = self.overview()
        self.assertEqual((got["Корко"], got["Сыруть"]), (1, 1))

    def test_new_finds_are_seen(self):
        self.put("live.json", "Корко", True, row("1", 5))
        self.assertEqual(self.overview()["Корко"], 1)
        self.put("live.json", "Корко", True, row("1", 5), row("2", 5))
        os.utime(self.d / "live.json", (1, 1))
        self.assertEqual(self.overview()["Корко"], 2)

    def test_final_report_wins(self):
        self.put("live.json", "Корко", True, row("1", 5), row("2", 5))
        self.put("summary.json", "Корко", False, row("1", 5))
        self.assertEqual(self.overview()["Корко"], 1)


if __name__ == "__main__":
    unittest.main()
