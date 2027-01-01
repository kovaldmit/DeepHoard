"""python -m unittest discover -s tests"""
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("DEEPHOARD_OUT", tempfile.mkdtemp(prefix="deephoard-test-"))
from deephoard import app  # noqa: E402
from deephoard import overview as OV  # noqa: E402


def write(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


class Agent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name)
        run = out / "q" / "run"
        finds, plan, prog, marks = [], [], [], {}
        for b, place, year, st in (("b1", "Желудок", "1865", "yes"), ("b2", "Новый Двор", "1889", ""), ("b3", "", "", "doubt")):
            res = run / b / "a1" / "out"
            (res / "Корко_crops").mkdir(parents=True)
            (res / "panels" / b).mkdir(parents=True)
            (res / "Корко_crops" / "000.jpg").write_bytes(b"x")
            (res / "panels" / b / "1_R.jpg").write_bytes(b"x")
            (res / "Корко.jsonl").write_text(json.dumps({"image": "1_R.jpg", "bbox": [1, 2, 3, 4], "mark": [0, 5]}), encoding="utf-8")
            plan.append({"batch": b, "model": "ru", "place": place, "year": year})
            prog.append({"batch": b, "status": "готово", "inputs": "1", "read": "1", "seconds": "10"})
            r = {"batch": b, "surname": "Корко", "score": "9", "frame": "1", "half": "1_R.jpg", "bbox": "1 2 3 4", "span": "",
                 "text": "Корко", "noise": "", "url": "", "report": str(res / "Корко.html")}
            finds.append(r)
            if st:
                marks[app.mark_key(OV.outside_id(f"run/{b}"), "Корко", OV.outside_key(r))] = OV.checked({}, st, "n", 100)
        for name, rows in (("finds", finds), ("plan", plan), ("progress", prog)):
            write(run / f"{name}.csv", rows)
        jobs = SimpleNamespace(jobs={})
        jobs.image = lambda *a: app.Jobs.image(jobs, *a)
        for k, v in (("OUT", out), ("_MARKS", marks), ("JOBS", jobs), ("BOOKS", SimpleNamespace(items={}))):
            p = mock.patch.object(app, k, v, create=True)
            p.start()
            self.addCleanup(p.stop)

    def call(self, name, **a):
        r = app.mcp_handle({"id": 1, "method": "tools/call", "params": {"name": name, "arguments": a}})["result"]
        return json.loads(r["content"][0]["text"]), r["isError"]

    def books(self, **a):
        d, err = self.call("review_finds", **a)
        self.assertFalse(err, d)
        return "".join(sorted(f["book"][-1] for f in d["finds"]))

    def test_choice(self):
        self.assertEqual(self.books(), "123")
        self.assertEqual(self.books(parish="Желудок"), "1")
        self.assertEqual(self.books(parish=""), "3")
        self.assertEqual(self.books(year_from=1880), "23")             # a book with no year stays unless asked
        self.assertEqual(self.books(year_from=1880, undated=False), "2")
        self.assertEqual([self.books(check=c) for c in ("unchecked", "confirmed", "doubtful", "rejected")], ["2", "1", "3", ""])
        self.assertEqual(self.books(book="run/b2", surname="корко"), "2")
        self.assertEqual(self.books(surname="Лотко"), "")

    def test_a_find(self):
        f = self.call("review_finds", check="confirmed")[0]["finds"][0]
        self.assertEqual((f["surname"], f["parish"], f["year"], f["note"], f["level"]), ("Корко", "Желудок", "1865", "n", "sure"))
        self.assertEqual([h["check"] for h in f["history"]], ["confirmed"])
        self.assertTrue(Path(f["crop_file"]).is_file() and Path(f["page_file"]).is_file())

    def test_pages_of_the_list(self):
        d = self.call("review_finds", limit=2, offset=2)[0]
        self.assertEqual((d["total"], len(d["finds"])), (3, 1))

    def test_overview(self):
        d, err = self.call("overview")
        s = d["surnames"][0]
        self.assertFalse(err)
        self.assertEqual((d["books_shown"], d["pages_read"], len(d["parishes"])), (3, 3, 3))
        self.assertEqual((s["sure"], s["confirmed"], s["doubtful"], s["rejected"], s["unchecked"]), (3, 1, 1, 0, 1))
        self.assertEqual([b["book"] for b in self.call("overview", parish="Новый Двор")[0]["books"]], ["run/b2"])

    def test_set_mark(self):
        app.JOBS.jobs["j1"] = {"queries": ["Корко"]}
        app.JOBS.has_find = lambda jid, q, img: (jid, q, img) == ("j1", "Корко", "1_R.jpg")
        a = {"id": "j1", "surname": "корко", "image": "1_R.jpg"}
        with mock.patch.object(app, "write_private"), mock.patch.object(app, "export_soon"), mock.patch.object(app, "_BOOK_KEYS", None):
            self.assertEqual(self.call("set_mark", **a, status="doubt")[0]["mark"], "doubt")
            d, err = self.call("set_mark", **a, note="unreadable")
            self.assertEqual((err, d["mark"], d["note"]), (False, "doubt", "unreadable"))
            self.assertEqual([h["status"] for h in app.get_mark("j1", "Корко", "1_R.jpg")["log"]], ["doubt", "doubt"])
            for bad in ({**a, "status": "maybe"}, a, {**a, "status": "yes", "image": "2_R.jpg"}):
                self.assertTrue(self.call("set_mark", **bad)[1], bad)

    def test_wrong_arguments(self):
        for name, a in (("review_finds", {"check": "yes"}), ("overview", {"book": "run/none"}), ("overview", {"year_from": 65})):
            self.assertTrue(self.call(name, **a)[1], a)


if __name__ == "__main__":
    unittest.main()
