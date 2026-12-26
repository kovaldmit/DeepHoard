"""python -m unittest discover -s tests"""
import csv
import datetime
import json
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


class Current(unittest.TestCase):
    OLD = [item("done", 100, 100, timed=(1000, 100), key="r1/a", run="r1", batch="a")]

    def test_only_the_running_queue_counts(self):
        d = OV.current(self.OLD + [item("done", 10, 10, timed=(50, 10), key="r2/a", run="r2", batch="a"),
                                   item("running", 10, 5, eta=25, key="r2/b", run="r2", batch="b"), item("queued", 20, key="r2/c", run="r2", batch="c")])
        self.assertEqual([(c["name"], c["read"], c["pages"], c["books"]["all"], c["eta_s"]) for c in d], [("r2", 15, 40, 3, 216)])
        self.assertEqual((d[0]["now"], d[0]["active"]), ({"name": "b", "read": 5, "total": 10}, True))

    def test_no_longer_than_everything_together(self):
        items = self.OLD + [item("done", 10, 10, timed=(500, 10), key="r2/a", run="r2", batch="a"), item("running", 10, 5, eta=25, key="r2/b", run="r2", batch="b"),
                            item("queued", 20, key="r2/c", run="r2", batch="c")]
        self.assertEqual(OV.current(items)[0]["eta_s"], OV.progress(items)["eta_s"])

    def test_new_queue_takes_the_speed_of_earlier_ones(self):
        d = OV.current(self.OLD + [item("running", 10, 0, elapsed=20, key="r2/a", run="r2", batch="a")])
        self.assertEqual((d[0]["eta_s"], d[0]["unknown"]), (80, 0))

    def test_queue_that_waits_is_shown_only_when_nothing_runs(self):
        wait = [item("queued", 10, key="r3/a", run="r3", batch="a")]
        self.assertEqual([(c["name"], c["active"], c["now"]) for c in OV.current(self.OLD + wait)], [("r3", False, None)])
        self.assertEqual([c["name"] for c in OV.current(wait + [item("running", key="j1")])], ["n"])

    def test_nothing_to_show(self):
        self.assertEqual(OV.current([]), [])
        self.assertEqual(OV.current(self.OLD + [item("queued", key="j1")]), [])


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


class Checks(unittest.TestCase):
    def test_history(self):
        a = OV.checked({}, "doubt", None, 10)
        b = OV.checked(a, "doubt", None, 20)                           # nothing changed: nothing is written down
        c = OV.checked(OV.checked(b, None, "see 1865", 30), "", None, 40)
        self.assertEqual(a, b)
        self.assertEqual((c["status"], c["note"]), ("", "see 1865"))
        self.assertEqual([(x["t"], x["status"], x["note"]) for x in c["log"]],
                         [(10, "doubt", ""), (30, "doubt", "see 1865"), (40, "", "see 1865")])
        self.assertEqual(OV.checked({}, "", None, 5), {"status": "", "note": ""})

    def test_mark_older_than_the_history(self):
        d = OV.checked({"status": "yes", "note": ""}, "no", None, 7)
        self.assertEqual([(x["t"], x["status"]) for x in d["log"]], [(0, "yes"), (7, "no")])

    def test_cards_of_an_outside_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "q" / "run"
            res = run / "b1" / "a2" / "out"
            find = {"batch": "b1", "surname": "Корко", "score": "2", "frame": "7", "half": "1_R.jpg", "bbox": "1 2 3 4", "span": "",
                    "text": "Корко Иван", "noise": "", "url": "https://x/1", "report": "/elsewhere/q/run/b1/a2/out/Корка.html"}
            write(run / "plan.csv", [{"batch": "b1", "model": "ru"}])
            write(run / "finds.csv", [find, {**find, "bbox": "5 6 7 8", "noise": "place"}, {**find, "report": "/run/b1/../../x.html"}])
            (res / "Корка_crops").mkdir(parents=True)
            (res / "Корка_crops" / "001.jpg").write_bytes(b"x")
            lines = [{"image": "1_L.jpg", "bbox": [1, 2, 3, 4]}, {"image": "1_R.jpg", "bbox": [1, 2, 3, 4], "mark": [0, 5]}]
            (res / "Корка.jsonl").write_text("\n".join(map(json.dumps, lines)), encoding="utf-8")
            xid = OV.outside_id("run/b1")
            mark = lambda j, q, k: {"status": "yes"} if (j, q, k) == (xid, "Корко", "1_R.jpg#1 2 3 4") else {}
            rows = OV.outside_rows(Path(tmp), "корко".title(), {"run/b1"}, {"": (1.5, 0.5)}, mark)
            self.assertEqual([(r["crop"], r["mark"], r["mark_st"], r["job"]) for r in rows], [("Корка_crops/001.jpg", [0, 5], "yes", xid)])
            self.assertEqual(OV.outside_batch(Path(tmp), xid), res)
            self.assertIsNone(OV.outside_batch(Path(tmp), "x0"))
            self.assertEqual(OV.outside_rows(Path(tmp), "Корко", set(), {"": (1.5, 0.5)}, mark), [])


class Notices(unittest.TestCase):
    def run_through(self, *looks):
        n = OV.Notices()
        for t, look in enumerate(looks):
            n.look([(k, k.upper(), s) for k, s in look.items()], t)
        return [{k: v for k, v in x.items() if k != "id"} for x in n.list], n

    def test_end_and_error(self):
        said, n = self.run_through({"a": "running", "b": "queued"}, {"a": "done", "b": "running"}, {"a": "done", "b": "error"},
                                   {"a": "done", "b": "error"}, {"a": "done", "b": "error"})
        self.assertEqual(said, [{"kind": "error", "name": "B"}, {"kind": "end", "done": 1, "failed": 1}])
        self.assertLess(n.list[0]["id"], n.list[1]["id"])

    def test_start_of_the_program_is_no_news(self):
        self.assertEqual(self.run_through(*[{"a": "done", "b": "error"}] * 4)[0], [])

    def test_a_gap_between_two_books_is_not_the_end(self):
        said = self.run_through({"a": "running"}, {"a": "done"}, {"a": "done", "b": "running"}, {"a": "done", "b": "done"}, {"a": "done", "b": "done"})[0]
        self.assertEqual(said, [{"kind": "end", "done": 2, "failed": 0}])

    def test_stopped_by_the_person(self):
        self.assertEqual(self.run_through({"a": "running"}, *[{"a": "stopped"}] * 3)[0], [])

    def test_a_book_faster_than_the_looks_and_a_second_queue(self):
        said = self.run_through({}, *[{"a": "done"}] * 3, {"a": "running"}, *[{"a": "done"}] * 3)[0]
        self.assertEqual(said, [{"kind": "end", "done": 1, "failed": 0}] * 2)

    def test_read_again_after_an_error(self):
        said = self.run_through({"a": "running"}, {"a": "error"}, {"a": "running"}, *[{"a": "done"}] * 2)[0]
        self.assertEqual(said[-1], {"kind": "end", "done": 1, "failed": 0})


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
