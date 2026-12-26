"""The Overview tab: progress over all books together, and finds counted per surname. Pure functions over plain data,
standard library only; app.py collects the data.

Besides the books of the program it understands queues run from outside of it (a script that calls deephoard.search batch
after batch): any <out>/<folder>/<run>/ with plan.csv, progress.csv and finds.csv. An optional books.csv there
(batch, file, scan, place, year, title) says which book every scan is from: a batch may hold a part of a book or several."""
from __future__ import annotations

import csv
import datetime
import hashlib
import json
import re
from pathlib import Path

STATES = {"ожидает": "queued", "идёт": "running", "готово": "done", "ошибка": "error"}


def table(path: Path) -> list[dict]:
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except (OSError, UnicodeDecodeError, csv.Error):
        return []


def number(v, kind=float):
    try:
        return kind(v)
    except (TypeError, ValueError):
        return kind(0)


YEAR = re.compile(r"(?<!\d)(1[5-9]\d\d|20[0-2]\d)(?!\d)")


def years(text: str) -> tuple[int, int] | None:
    """First and last year written in a text ("1862-1877", "1921 or 1923"), None when there is none."""
    ys = [int(y) for y in YEAR.findall(text or "")]
    return (min(ys), max(ys)) if ys else None


def year_label(text: str) -> str:
    y = years(text)
    return "" if not y else str(y[0]) if y[0] == y[1] else f"{y[0]}-{y[1]}"


def parishes(text: str) -> list[str]:
    """The parishes of a book: several are written with commas."""
    return list(dict.fromkeys(p for p in (re.sub(r"\s+", " ", p).strip() for p in re.split(r"[,;]", text or "")) if p))


def chosen(items: list[dict], place: str | None = None, first: int = 0, last: int = 0, undated: bool = True) -> list[dict]:
    """The books of a parish ("" = books with no parish, None = all) that touch the years first..last (0 = open end).
    Books with no known year stay in unless undated is False: a missing year is no reason to lose a book."""
    res = []
    for x in items:
        own = [p.lower() for p in parishes(x["place"])]
        if place is not None and (place.lower() not in own if place else own):
            continue
        y = years(x["year"])
        if not (undated if y is None else y[1] >= first and y[0] <= (last or 9999)):
            continue
        res.append(x)
    return res


def shelves(items: list[dict]) -> list[dict]:
    """The books by parish, inside a parish by year; no year goes after the years, no parish after the parishes."""
    by: dict[str, dict] = {}
    for x in items:
        name = ", ".join(parishes(x["place"]))
        by.setdefault(name.lower(), {"place": name, "books": []})["books"].append(
            {k: x[k] for k in ("id", "key", "name", "status", "total")} | {"read": int(x["read"]), "year": x["year"]})
    res = sorted(by.values(), key=lambda s: (not s["place"], s["place"].lower()))
    for s in res:
        s["books"].sort(key=lambda b: (years(b["year"]) or (9999, 9999), b["name"].lower()))
    return res


def places(items: list[dict]) -> list[list]:
    """Every parish with its number of books, for the filter; "" = books with no parish."""
    n: dict[str, list] = {}
    for x in items:
        for p in parishes(x["place"]) or [""]:
            n.setdefault(p.lower(), [p, 0])[1] += 1
    return sorted(n.values(), key=lambda p: (not p[0], p[0].lower()))


def batch_books(out: Path) -> dict[str, dict[str, dict]]:
    """Batch of an outside queue -> its scans by file name without the extension -> their rows of books.csv."""
    res: dict[str, dict[str, dict]] = {}
    for f in out.glob("*/*/books.csv"):
        for r in table(f):
            if r.get("batch") and r.get("file") and r.get("scan") and r.get("title"):
                res.setdefault(f"{f.parent.name}/{r['batch']}", {})[Path(r["file"]).stem] = r
    return res


def scans_done(out: Path, x: dict) -> set[str]:
    """The scans a running batch has read so far, by file name without the extension."""
    done = set()
    for f in out.glob(f"*/{x['run']}/{x['batch']}/{x['attempt'] or '-'}/out/runs/*.jsonl"):
        if f.name != "timing.jsonl":
            try:
                with f.open("rb") as h:
                    done |= {m[1].decode("utf-8", "replace") for line in h if line.endswith(b"\n")
                             and (m := re.match(rb'\{"frame": "([^"]+)"', line))}
            except OSError:
                pass
    return done


def books(out: Path, items: list[dict]) -> list[dict]:
    """The books themselves, put together from the entries of outside() and of the program. A scan read by several
    batches counts once. status: done, running, error, partial (some scans read, nothing goes on), new. `parts`:
    the batches the book is in -> its scans there (file name without the extension -> the scan), None = the whole batch."""
    known, res, real = batch_books(out), [], {}
    for x in items:
        scans = known.get(x["key"]) if x.get("run") else None
        if not scans:
            st = {"stopping": "running"}.get(x["status"], x["status"])
            res.append({**x, "status": st if st in ("done", "running", "error") else "partial" if x["read"] >= 1 else "new",
                        "parts": {x["key"]: None}})
            continue
        done = set(scans) if x["status"] == "done" else scans_done(out, x) if x["status"] == "running" else set()
        for stem, r in scans.items():
            k = tuple(" ".join((r.get(c) or "").split()) for c in ("place", "year", "title"))
            low = "|".join(k).lower()
            b = real.get(low)
            if b is None:
                b = real[low] = {"id": "", "key": "book/" + hashlib.sha1(low.encode("utf-8")).hexdigest()[:12], "name": k[2], "place": k[0],
                                 "year": year_label(k[1]), "parts": {}, "scans": {}}
                res.append(b)
            b["parts"].setdefault(x["key"], {})[stem] = r["scan"]
            b["scans"].setdefault(r["scan"], set()).add("done" if stem in done else x["status"])
    for b in real.values():
        seen = b.pop("scans").values()
        left = [s for s in seen if "done" not in s]
        b.update(total=len(seen), read=len(seen) - len(left),
                 status="done" if not left else next((s for s in ("running", "error") if any(s in x for x in left)),
                                                     "partial" if len(left) < len(seen) else "new"))
    return res


def owner(some: list[dict]):
    """A function (batch, page image) -> (key of its book, the page by its scan) for these books, None for the others."""
    at: dict[str, dict | str] = {}
    for b in some:
        for batch, scans in b["parts"].items():
            if scans is None:
                at[batch] = b["key"]
            else:
                at.setdefault(batch, {}).update((stem, (b["key"], scan)) for stem, scan in scans.items())

    def find(batch: str, page: str) -> tuple[str, str] | None:
        own = at.get(batch)
        if own is None:
            return None
        if isinstance(own, str):
            return own, page
        stem = Path(page).stem
        side = stem[-2:] if stem[-2:] in ("_L", "_R") else ""
        hit = own.get(stem[:-2] if side else stem)
        return (hit[0], hit[1] + side) if hit else None
    return find


def state(some: list[dict]) -> dict:
    """How far these books are read, all together."""
    n = dict.fromkeys(("all", "done", "running", "partial", "new", "error"), 0)
    for b in some:
        n["all"] += 1
        n[b["status"]] += 1
    pages, read = sum(b["total"] for b in some), sum(min(b["read"], b["total"]) for b in some)
    return {"books": n, "pages": int(pages), "read": int(read), "pct": round(100 * read / pages, 1) if pages else 0}


def lines_done(run: Path, r: dict) -> int:
    """Frames a running batch has read so far: a line each in <run>/<batch>/<attempt>/out/runs/*.jsonl."""
    n = 0
    for f in (run / (r.get("batch") or "-") / (r.get("attempt") or "-") / "out" / "runs").glob("*.jsonl"):
        if f.name != "timing.jsonl":
            try:
                with f.open("rb") as h:
                    n += sum(1 for line in h if line.endswith(b"\n"))
            except OSError:
                pass
    return n


def outside(out: Path, now: float) -> list[dict]:
    """The batches of outside queues, as entries for progress()."""
    res = []
    for f in sorted(out.glob("*/*/progress.csv")):
        plan = {p.get("batch"): p for p in table(f.with_name("plan.csv"))}
        for r in table(f):
            p = plan.get(r.get("batch")) or {}
            st, model = STATES.get(r.get("status") or ""), p.get("model")
            if not st or not model:
                continue
            total = number(r.get("inputs"), int)
            x = {"id": "", "run": f.parent.name, "batch": r["batch"], "key": f"{f.parent.name}/{r['batch']}", "name": f"{f.parent.name} / {r['batch']}",
                 "place": p.get("place") or "", "year": year_label(p.get("year") or ""), "status": st, "attempt": r.get("attempt") or "", "lang": "" if model == "ru" else model,
                 "total": total, "read": total if st == "done" else 0, "error": r.get("error") or "" if st == "error" else ""}
            if st == "done":
                x["timed"] = (number(r.get("seconds")), number(r.get("read"), int))
            if st == "running":
                x["read"] = min(total, lines_done(f.parent, r))
                try:
                    x["elapsed"] = max(0.0, now - datetime.datetime.fromisoformat(r["started"]).timestamp())
                    if x["read"] >= 3:               # its own speed; before that, the speed of earlier batches
                        x["eta"] = x["elapsed"] / x["read"] * (total - x["read"])
                except (KeyError, TypeError, ValueError):
                    pass
            res.append(x)
    return res


def speeds(items: list[dict]) -> dict[str, float]:
    """Seconds per page of every kind of book, from the finished whole runs."""
    spent: dict[str, list[float]] = {}
    for x in items:
        s, n = x.get("timed") or (0, 0)
        if s > 0 and n > 0:
            t = spent.setdefault(x["lang"], [0.0, 0])
            t[0] += s
            t[1] += n
    return {k: s / n for k, (s, n) in spent.items()}


def progress(items: list[dict], known: dict[str, float] | None = None) -> dict:
    """All books as one: pages read, time left, books with errors.
    An item: id, name, status, lang, total, read (pages; may be a fraction), error; optional: eta (seconds left, measured
    by the program), elapsed (seconds since the start), timed (seconds, pages) of a finished whole run.
    The time left covers what runs and waits; stopped books and books with errors are not going to run by themselves.
    Pages of a kind of book never timed yet are counted in `unknown` and are not in the estimate.
    `known`: the speeds to use instead of those of these books, so that a part never takes longer than the whole."""
    speed = speeds(items) if known is None else known
    books = dict.fromkeys(("all", "done", "running", "queued", "stopped", "error"), 0)
    pages = read = eta = 0.0
    unknown = 0
    for x in items:
        st = {"stopping": "running", "new": "queued"}.get(x["status"], x["status"])
        books["all"] += 1
        books[st] += 1
        pages += x["total"]
        read += min(x["read"], x["total"])
        if st not in ("running", "queued"):
            continue
        left = max(0, x["total"] - x["read"])
        if x.get("eta") is not None:
            eta += x["eta"]
        elif not x["total"]:                         # still being downloaded: the number of pages is not known
            unknown += 1
        elif x["lang"] in speed:
            eta += max(0.0, x["total"] * speed[x["lang"]] - x["elapsed"] if "elapsed" in x else left * speed[x["lang"]])
        elif left:
            unknown += 1
    return {"books": books, "pages": int(pages), "read": int(read), "pct": round(100 * read / pages, 1) if pages else 0,
            "eta_s": round(eta), "unknown": unknown,
            "errors": [{"id": x["id"], "name": x["name"], "error": x["error"]} for x in items if x["status"] == "error"]}


def current(items: list[dict]) -> list[dict]:
    """The searches going on now, each with its own progress: a queue run from outside as a whole, with the batch being
    read; a book of the program by itself. With nothing running, the outside queues that still have batches to read."""
    runs: dict[str, list[dict]] = {}
    for x in items:
        runs.setdefault(f"run {x['run']}" if x.get("run") else x["key"], []).append(x)
    on = [r for r in runs.values() if any(x["status"] in ("running", "stopping") for x in r)]
    on = on or [r for r in runs.values() if r[0].get("run") and any(x["status"] == "queued" for x in r)]
    known, res = speeds(items), []
    for r in on:
        now = next((x for x in r if x["status"] in ("running", "stopping")), None)
        res.append({**progress(r, known), "name": r[0].get("run") or r[0]["name"], "queue": bool(r[0].get("run")),
                    "now": {"name": now["batch"], "read": int(now["read"]), "total": now["total"]} if now and now.get("run") else None,
                    "active": now is not None})
    return res


def cross(a: list[float], b: list[float]) -> bool:
    """Do two spans share more than half of the shorter one."""
    return min(a[1], b[1]) - max(a[0], b[0]) > 0.5 * max(1, min(a[1] - a[0], b[1] - b[0]))


def same_place(a: dict, b: dict) -> bool:
    return cross(a["x"], b["x"]) and cross(a["y"], b["y"])


def place(bbox: list, span: list | None) -> dict:
    """Where a find is on the page: the word itself when its span is known, else its whole line."""
    return {"x": list(span or (bbox[0], bbox[2])), "y": [bbox[1], bbox[3]]}


def outside_id(key: str) -> str:
    """The id of a batch of an outside queue in marks and addresses: the program's own ids are never like it."""
    return "x" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def outside_key(r: dict) -> str:
    """One find of a batch for its mark: the side of the page and the place on it, the same after a new reading."""
    return f"{r['half']}#{r['bbox']}"


def outside_base(f: Path, r: dict) -> Path:
    """The folder with the results of a find's batch. The queue may write paths of another machine or container: only
    the part inside the folder of its run is taken."""
    parts = Path(r["report"]).parts
    at = [i for i, p in enumerate(parts) if p == r["batch"] and i and parts[i - 1] == f.parent.name]
    if not at or ".." in parts:
        raise ValueError(r["report"])
    return f.parent.joinpath(*parts[at[-1]:-1])


_BATCHES: dict[str, tuple] = {}          # id of a batch -> (its finds.csv, the time of the file, results folder)


def outside_batch(out: Path, xid: str) -> Path | None:
    """The results folder of a batch by its id; asked for every picture, so it is kept until the queue writes again."""
    hit = _BATCHES.get(xid)
    try:
        if hit and hit[0].stat().st_mtime_ns == hit[1] and hit[0].is_relative_to(out):
            return hit[2]
    except OSError:
        pass
    for f in out.glob("*/*/finds.csv"):
        for r in table(f):
            if outside_id(f"{f.parent.name}/{r.get('batch')}") == xid:
                try:
                    _BATCHES[xid] = (f, f.stat().st_mtime_ns, outside_base(f, r))
                except (KeyError, TypeError, ValueError, OSError):
                    return None
                return _BATCHES[xid][2]
    return None


def outside_rows(out: Path, q: str | None, keys: set[str], thr: dict[str, tuple[float, float]], mark) -> list[dict]:
    """The finds of one surname (None: of all) in outside batches, as cards for the page. `keys`: the batches wanted; `thr`: thresholds
    (sure, maybe) per kind of book; `mark(id, q, key)`: what the person said about a find."""
    res, files = [], {}
    for f in sorted(out.glob("*/*/finds.csv")):
        plan = {p.get("batch"): p for p in table(f.with_name("plan.csv"))}
        for r in table(f):
            book = f"{f.parent.name}/{r.get('batch')}"
            if book not in keys or r.get("noise") or not r.get("surname") or q is not None and r["surname"].lower() != q.lower():
                continue
            try:
                base, name, score = outside_base(f, r), Path(r["report"]).stem, float(r["score"])
                sure, maybe = thr["" if plan[r["batch"]]["model"] == "ru" else plan[r["batch"]]["model"]]
                if (base, name) not in files:         # the lines of the surname: the number of a line is its picture's
                    with (base / f"{name}.jsonl").open(encoding="utf-8") as fh:
                        files[base, name] = [json.loads(line) for line in fh]
            except (KeyError, TypeError, ValueError, OSError):
                continue
            k, line = next(((k, x) for k, x in enumerate(files[base, name])
                            if x["image"] == r["half"] and " ".join(map(str, x["bbox"])) == r["bbox"]), (0, {}))
            crop, m = f"{name}_crops/{k:03d}.jpg", mark(outside_id(book), r["surname"], outside_key(r))
            res.append({"q": r["surname"], "score": score, "frame": r["frame"], "image": r["half"], "key": outside_key(r), "text": r["text"],
                        "url": r["url"] if (r.get("url") or "").startswith("https://") else "", "origin": False,
                        "mark": list(line.get("mark") or (0, 0)), "split": line.get("top") == "split", "trap": False,
                        "crop": crop if line and (base / crop).is_file() else "", "job": outside_id(book), "src": book, "book": f"{f.parent.name} / {r['batch']}",
                        "thr2": sure, "thr5": min(maybe, score), "mark_st": m.get("status", ""), "note": m.get("note", ""), "log": m.get("log", [])})
    return res


LOG_KEPT = 50                            # changes kept per find


def checked(old: dict, status: str | None, note: str | None, now: float) -> dict:
    """The mark of a find after a change, with the history of its changes. A mark made before there was a history
    begins it, without a time."""
    new = {"status": old.get("status", "") if status is None else status, "note": old.get("note", "") if note is None else note}
    was = {k: old.get(k, "") for k in new}
    log = list(old.get("log") or ([{"t": 0, **was}] if any(was.values()) else []))
    if new != was:
        log.append({"t": int(now), **new})
    return {**new, "log": log[-LOG_KEPT:]} if log else new


def outside_finds(out: Path, sure: dict[str, float], mark=lambda *a: {}) -> list[dict]:
    """The finds of outside queues, as rows for surnames(). `sure`: the threshold of a sure find per kind of book;
    `mark` as in outside_rows()."""
    res = []
    for f in sorted(out.glob("*/*/finds.csv")):
        plan = {p.get("batch"): p for p in table(f.with_name("plan.csv"))}
        for r in table(f):
            if r.get("noise"):                        # known not to be the surname (a place name and the like)
                continue
            p = plan.get(r.get("batch"))
            try:
                box = [int(v) for v in r["bbox"].split()]
                span = [int(v) for v in (r.get("span") or "").split()]
                score = float(r["score"])
                book = f"{f.parent.name}/{r['batch']}"
                row = {"q": r["surname"], "book": book, "page": r["half"], "score": score,
                       "mark": mark(outside_id(book), r["surname"], outside_key(r)).get("status", ""),
                       "sure": score >= sure["" if p["model"] == "ru" else p["model"]], **place(box, span or None)}
            except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                continue
            res.append(row)
    return res


def blank(q: str) -> dict:
    return {"q": q, "sure": 0, "maybe": 0, "yes": 0, "no": 0, "doubt": 0, "rival": 0, "books": set(), "won": {}}


def surnames(rows: list[dict], names: list[str]) -> dict:
    """The finds per surname. A row: q, book, page, score, sure, mark ("yes", "no", "doubt", ""), x, y.
    Several surnames of the list often fire at one word (Маркевич at Марцинкевич): the word is counted in `rival` of
    every surname but the best one there, `rivals` says who won. A find the person rejected competes for nothing.
    `books`: per book its words with finds, and how many of them the person has not checked."""
    out: dict[str, dict] = {}
    for n in names:
        out.setdefault(n.lower(), blank(n))
    pages: dict[tuple, list[dict]] = {}
    for r in rows:
        s = out.setdefault(r["q"].lower(), blank(r["q"]))
        if r["mark"] == "no":
            s["no"] += 1
            continue
        s["yes"] += r["mark"] == "yes"
        s["doubt"] += r["mark"] == "doubt"
        s["sure" if r["sure"] or r["mark"] == "yes" else "maybe"] += 1
        s["books"].add(r["book"])
        pages.setdefault((r["book"], r["page"]), []).append(r)
    words, per = 0, {}
    for (book, _page), here in pages.items():
        best: list[dict] = []
        for r in sorted(here, key=lambda r: (r["mark"] != "yes", -r["score"])):
            top = next((b for b in best if same_place(b, r)), None)
            if top is None:
                best.append(r)
            elif top["q"].lower() != r["q"].lower() and r["mark"] != "yes":
                s = out[r["q"].lower()]
                s["rival"] += 1
                s["won"][top["q"]] = s["won"].get(top["q"], 0) + 1
        words += len(best)
        n = per.setdefault(book, [0, 0])
        n[0] += len(best)                             # a word is checked when any surname at it is confirmed or doubted
        n[1] += sum(not any(r["mark"] and same_place(b, r) for r in here) for b in best)
    res = []
    for s in out.values():
        won = s.pop("won")
        res.append({**s, "books": len(s["books"]), "rivals": sorted(won, key=lambda q: -won[q])[:3]})
    res.sort(key=lambda s: (-s["sure"], -s["maybe"], s["q"].lower()))
    return {"words": words, "rows": res, "books": per}


class Notices:
    """What the person is told about: a book that ended with an error, and the end of the queue. Fed with the books and
    their statuses from time to time; the first look only learns how things are."""
    KEPT = 20
    ON = ("running", "stopping", "queued")

    def __init__(self):
        self.was: dict[str, str] | None = None
        self.list: list[dict] = []
        self.busy, self.idle, self.done, self.failed = False, 0, set(), set()

    def add(self, now: float, **kw) -> None:
        # the id is a time: it grows also over a restart of the program, and the page remembers the last one it told
        self.list.append({"id": max(int(now * 1000), self.list[-1]["id"] + 1 if self.list else 0), **kw})
        del self.list[:-self.KEPT]

    def look(self, books: list[tuple[str, str, str]], now: float) -> None:
        """books: (key, name, status)."""
        st, old = {k: s for k, _, s in books}, self.was
        self.was = st
        on = any(s in self.ON for s in st.values())
        if old is None:
            self.busy = on
            return
        for k, name, s in books:
            if s == old.get(k):
                continue
            if s in self.ON:                          # read again: its earlier end no longer counts
                self.done.discard(k)
                self.failed.discard(k)
            elif s == "done":
                self.done.add(k)
            elif s == "error":
                self.failed.add(k)
                self.add(now, kind="error", name=name)
        if on or self.done or self.failed:
            self.busy = True
        # twice in a row: between a download and its search, or two batches, nothing may be waiting for a moment
        self.idle = 0 if on else self.idle + 1
        if self.busy and self.idle >= 2:
            if self.done or self.failed:              # everything stopped by the person is no news
                self.add(now, kind="end", done=len(self.done), failed=len(self.failed))
            self.busy, self.done, self.failed = False, set(), set()
