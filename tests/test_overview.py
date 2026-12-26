"""python -m unittest discover -s tests"""
import csv
import datetime
import tempfile
import unittest
from pathlib import Path

from deephoard import overview as OV


def item(status, total=10, read=0, lang="", **kw):
    return {"id": "x", "name": "n", "status": status, "lang": lang, "total": total, "read": read, "error": "", **kw}


def find(q, score, x, y=(0, 40), **kw):
    return {"q": q, "book": "b", "page": "p", "score": score, "sure": score > 1, "mark": "", "x": list(x), "y": list(y), **kw}


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


class Progress(unittest.TestCase):
    def test_empty(self):
        d = OV.progress([])
        self.assertEqual((d["pct"], d["eta_s"], d["books"]["all"]), (0, 0, 0))

    def test_time_left_by_kind_of_book(self):
        d = OV.progress([item("done", 10, 10, timed=(100, 10)), item("queued", 20), item("queued", 5, lang="pl"),
                         item("running", 10, 5, eta=33)])
        self.assertEqual((d["eta_s"], d["unknown"]), (233, 1))         # no Polish book was timed yet
        self.assertEqual((d["pages"], d["read"]), (45, 15))

    def test_stopped_and_failed_are_not_in_the_time_left(self):
        d = OV.progress([item("done", 10, 10, timed=(100, 10)), item("stopped", 10, 4), {**item("error", 10), "error": "boom"}])
        self.assertEqual((d["eta_s"], d["unknown"], d["read"]), (0, 0, 14))
        self.assertEqual([e["error"] for e in d["errors"]], ["boom"])

    def test_running_outside_batch_never_negative(self):
        d = OV.progress([item("done", 10, 10, timed=(100, 10)), item("running", 10, elapsed=500)])
        self.assertEqual(d["eta_s"], 0)


def book(name, place="", year=""):
    return item("done", name=name, key=name, place=place, year=year)


class Shelves(unittest.TestCase):
    BOOKS = [book("a", "Желудок", "1862-1877"), book("b", "Желудок,  Василишки", "1816"), book("c", "", "1889"),
             book("d", "Желудок"), book("e"), book("f", "желудок", "1801")]

    def names(self, *a, **kw):
        return "".join(x["name"] for x in OV.chosen(self.BOOKS, *a, **kw))

    def test_years_in_a_text(self):
        for text, want in (("1862–1877", "1862-1877"), ("1921 или 1923", "1921-1923"), ("XX век", ""), ("", ""),
                           ("ф. 1884, 7765996", "1884"), ("Крещения 1865", "1865")):
            self.assertEqual(OV.year_label(text), want)

    def test_filter_keeps_books_with_no_year(self):
        self.assertEqual(self.names(), "abcdef")
        self.assertEqual(self.names("Желудок"), "abdf")                # one of two parishes is enough, case ignored
        self.assertEqual(self.names(""), "ce")                         # books with no parish
        self.assertEqual(self.names(None, 1870, 1880), "ade")          # a range that only touches the years
        self.assertEqual(self.names(None, 1870, 1880, undated=False), "a")
        self.assertEqual(self.names(None, 0, 1816), "bdef")
        self.assertEqual(self.names(None, undated=False), "abcf")

    def test_unknown_at_the_end(self):
        s = OV.shelves(self.BOOKS)
        self.assertEqual([(x["place"], "".join(b["name"] for b in x["books"])) for x in s],
                         [("Желудок", "fad"), ("Желудок, Василишки", "b"), ("", "ce")])
        self.assertEqual(OV.places(self.BOOKS), [["Василишки", 1], ["Желудок", 4], ["", 2]])


class Surnames(unittest.TestCase):
    def test_one_word_two_surnames(self):
        d = OV.surnames([find("Станкевич", 3, (100, 200)), find("Маркевич", 0.5, (105, 210)), find("Корко", 2, (400, 500))], ["Лотко"])
        r = {x["q"]: x for x in d["rows"]}
        self.assertEqual(d["words"], 2)
        self.assertEqual((r["Маркевич"]["rival"], r["Маркевич"]["rivals"]), (1, ["Станкевич"]))
        self.assertEqual((r["Станкевич"]["rival"], r["Корко"]["rival"], r["Лотко"]["sure"]), (0, 0, 0))

    def test_marks(self):
        d = OV.surnames([find("А", 3, (0, 100), mark="no"), find("Б", 0.5, (0, 100), mark="yes"), find("В", 2, (0, 100))], [])
        r = {x["q"]: x for x in d["rows"]}
        self.assertEqual((r["А"]["no"], r["А"]["sure"], r["А"]["maybe"]), (1, 0, 0))
        self.assertEqual((r["Б"]["sure"], r["Б"]["yes"], r["Б"]["rival"]), (1, 1, 0))
        self.assertEqual(r["В"]["rivals"], ["Б"])                       # the confirmed one wins over a higher score

    def test_other_page_and_other_line(self):
        d = OV.surnames([find("А", 3, (0, 100)), find("Б", 2, (0, 100), page="p2"), find("В", 2, (0, 100), (50, 90))], [])
        self.assertEqual(d["words"], 3)


class Outside(unittest.TestCase):
    def test_read(self):
        with tempfile.TemporaryDirectory() as t:
            run = Path(t) / "case" / "run1"
            write(run / "plan.csv", [{"batch": "a", "model": "ru"}, {"batch": "b", "model": "pl"}])
            write(run / "progress.csv", [
                {"batch": "a", "status": "готово", "inputs": 2, "read": 2, "seconds": 80, "started": "", "error": ""},
                {"batch": "b", "status": "ошибка", "inputs": 3, "read": "", "seconds": "", "started": "", "error": "boom"}])
            write(run / "finds.csv", [
                {"batch": "a", "surname": "Корко", "score": 1.0, "half": "1_L.jpg", "bbox": "0 0 900 40", "span": "10 90", "noise": ""},
                {"batch": "a", "surname": "Корко", "score": 9, "half": "1_L.jpg", "bbox": "0 0 900 40", "span": "", "noise": "place"},
                {"batch": "b", "surname": "Корко", "score": 1.0, "half": "1_L.jpg", "bbox": "0 0 900 40", "span": "", "noise": ""},
                {"batch": "b", "surname": "Корко", "score": "?", "half": "1_L.jpg", "bbox": "", "span": "", "noise": ""}])
            x = OV.outside(Path(t), 0)
            self.assertEqual([(i["status"], i["lang"], i["read"]) for i in x], [("done", "", 2), ("error", "pl", 0)])
            write(run / "progress.csv", [{"batch": "a", "status": "идёт", "attempt": "a2", "inputs": 50, "read": "", "seconds": "",
                                          "started": "2026-01-01T00:00:00", "error": ""}])
            runs = run / "a" / "a2" / "out" / "runs"
            runs.mkdir(parents=True)
            (runs / "a.jsonl").write_text("{}\n" * 10 + '{"half', encoding="utf-8")      # the last line is being written
            (runs / "timing.jsonl").write_text("{}\n", encoding="utf-8")
            t0 = datetime.datetime.fromisoformat("2026-01-01T00:00:00").timestamp()
            d = OV.progress(OV.outside(Path(t), t0 + 200))
            self.assertEqual((d["read"], d["eta_s"]), (10, 800))
            f = OV.outside_finds(Path(t), {"": 1.5, "pl": -1.1})
            self.assertEqual([(r["sure"], r["x"]) for r in f], [(False, [10, 90]), (True, [0, 900])])


if __name__ == "__main__":
    unittest.main()
