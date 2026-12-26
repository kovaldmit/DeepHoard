"""The Overview tab: progress over all books together, and finds counted per surname. Pure functions over plain data,
standard library only; app.py collects the data.

Besides the books of the program it understands queues run from outside of it (a script that calls deephoard.search batch
after batch): any <out>/<folder>/<run>/ with plan.csv, progress.csv and finds.csv."""
from __future__ import annotations

import csv
import datetime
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
            {k: x[k] for k in ("id", "key", "name", "status", "total", "error")} | {"read": int(x["read"]), "year": x["year"]})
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
            x = {"id": "", "key": f"{f.parent.name}/{r['batch']}", "name": f"{f.parent.name} / {r['batch']}",
                 "place": p.get("place") or "", "year": year_label(p.get("year") or ""), "status": st, "lang": "" if model == "ru" else model,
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


def progress(items: list[dict]) -> dict:
    """All books as one: pages read, time left, books with errors.
    An item: id, name, status, lang, total, read (pages; may be a fraction), error; optional: eta (seconds left, measured
    by the program), elapsed (seconds since the start), timed (seconds, pages) of a finished whole run.
    The time left covers what runs and waits; stopped books and books with errors are not going to run by themselves.
    Pages of a kind of book never timed yet are counted in `unknown` and are not in the estimate."""
    spent: dict[str, list[float]] = {}
    for x in items:
        s, n = x.get("timed") or (0, 0)
        if s > 0 and n > 0:
            t = spent.setdefault(x["lang"], [0.0, 0])
            t[0] += s
            t[1] += n
    speed = {k: s / n for k, (s, n) in spent.items()}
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


def cross(a: list[float], b: list[float]) -> bool:
    """Do two spans share more than half of the shorter one."""
    return min(a[1], b[1]) - max(a[0], b[0]) > 0.5 * max(1, min(a[1] - a[0], b[1] - b[0]))


def same_place(a: dict, b: dict) -> bool:
    return cross(a["x"], b["x"]) and cross(a["y"], b["y"])


def place(bbox: list, span: list | None) -> dict:
    """Where a find is on the page: the word itself when its span is known, else its whole line."""
    return {"x": list(span or (bbox[0], bbox[2])), "y": [bbox[1], bbox[3]]}


def outside_finds(out: Path, sure: dict[str, float]) -> list[dict]:
    """The finds of outside queues, as rows for surnames(). `sure`: the threshold of a sure find per kind of book."""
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
                row = {"q": r["surname"], "book": f"{f.parent.name}/{r['batch']}", "page": r["half"], "score": score, "mark": "",
                       "sure": score >= sure["" if p["model"] == "ru" else p["model"]], **place(box, span or None)}
            except (KeyError, TypeError, ValueError, IndexError, AttributeError):
                continue
            res.append(row)
    return res


def blank(q: str) -> dict:
    return {"q": q, "sure": 0, "maybe": 0, "yes": 0, "no": 0, "rival": 0, "books": set(), "won": {}}


def surnames(rows: list[dict], names: list[str]) -> dict:
    """The finds per surname. A row: q, book, page, score, sure, mark ("yes", "no", ""), x, y.
    Several surnames of the list often fire at one word (Маркевич at Марцинкевич): the word is counted in `rival` of
    every surname but the best one there, `rivals` says who won. A find the person rejected competes for nothing."""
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
        s["sure" if r["sure"] or r["mark"] == "yes" else "maybe"] += 1
        s["books"].add(r["book"])
        pages.setdefault((r["book"], r["page"]), []).append(r)
    words = 0
    for here in pages.values():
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
    res = []
    for s in out.values():
        won = s.pop("won")
        res.append({**s, "books": len(s["books"]), "rivals": sorted(won, key=lambda q: -won[q])[:3]})
    res.sort(key=lambda s: (-s["sure"], -s["maybe"], s["q"].lower()))
    return {"words": words, "rows": res}
