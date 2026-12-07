"""A photo of each watched hotel (owner, 2026-12-07: "pull them from the easiest place"). TripAdvisor's listing,
read through Xotelo's free `list` call (the same call the catalog uses), carries each hotel's main photo. Only the
photo's address is stored, in data/photos.csv (pid, photo, source, status, checked_at); the website shows it from
TripAdvisor's server. A hotel is looked at again after photos.refresh_days, or after photos.retry_days when its city
listing didn't show it. Rolling and time-boxed (settings photos, tripadvisor).

    python -m hotel_scraper.photos [--max-minutes 15] [--max-requests 300]
    python -m hotel_scraper.photos --fixture tests/fixtures/xotelo_list_trieste.json   # offline
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

from . import catalog as cat
from . import config
from .ta_refresh import ids, list_all
from .xotelo import Result, Xotelo

FIELDS = ["pid", "photo", "source", "status", "checked_at"]


def city(pid: str) -> str | None:
    """TripAdvisor city key of a watched hotel: ta:g187813-d203235 -> g187813 (its city's listing)."""
    if not pid.startswith("ta:g") or "-d" not in pid:
        return None
    return pid[3:].split("-")[0]


def photo_of(item: dict, hosts: list[str]) -> str:
    url = (item.get("image") or "").strip()
    return url if url.startswith("https://") and any(url.split("/")[2].endswith(h) for h in hosts) else ""


def due(watch: list[dict], known: dict, today: date, pc: dict) -> list[str]:
    """Watched hotels to look at: never looked at, or older than refresh_days (retry_days when not found)."""
    out = []
    for w in watch:
        pid = w["pid"]
        if not city(pid):
            continue
        k = known.get(pid)
        if not k:
            out.append(pid)
            continue
        age = (today - date.fromisoformat(k["checked_at"][:10])).days
        if age >= (pc["refresh_days"] if k.get("status") == "ok" else pc["retry_days"]):
            out.append(pid)
    return out


def run(cfg: dict, x: Xotelo, watch: list[dict], known: dict, today: date, max_minutes: float,
        clock=time.monotonic, now=None) -> dict:
    pc, t = cfg["photos"], cfg["tripadvisor"]
    started, stamp = clock(), now or datetime.now(timezone.utc).isoformat(timespec="seconds")
    budget = lambda: x.requests < pc["max_requests_per_run"] and clock() - started < max_minutes * 60  # noqa: E731
    todo = due(watch, known, today, pc)
    by_city = defaultdict(list)
    for pid in todo:
        by_city[city(pid)].append(pid)
    stats = {"due": len(todo), "cities": len(by_city), "found": 0, "no_photo": 0, "not_listed": 0, "cities_read": 0,
             "errors": 0, "requests": 0}
    for key in sorted(by_city, key=lambda k: -len(by_city[k])):    # cities with the most hotels to look at first
        if not budget():
            break
        items, complete, err = list_all(x, key, t["max_pages_per_city"], t["page_size"], t["sort"], budget)
        if err and not items:
            stats["errors"] += 1
            continue
        stats["cities_read"] += 1
        listed = {}
        for it in items:
            k = ids(it)
            if k:
                listed[f"ta:{k[1]}"] = it
        for pid in by_city[key]:
            it = listed.get(pid)
            if it is None and not complete:
                continue                         # the listing stopped early: look again next run
            photo = photo_of(it, pc["hosts"]) if it else ""
            status = "ok" if photo else ("no_photo" if it else "not_listed")
            stats["found" if photo else status] += 1
            keep = known.get(pid, {}).get("photo", "") if not photo else photo   # a photo found before stays
            known[pid] = {"pid": pid, "photo": keep, "source": "tripadvisor" if keep else "", "status": status,
                          "checked_at": stamp}
    stats["requests"] = x.requests
    stats["with_photo"] = sum(1 for w in watch if known.get(w["pid"], {}).get("photo"))
    stats["watched"] = len(watch)
    return stats


def summary_md(s: dict) -> str:
    return (f"## Hotel photos (TripAdvisor listing)\n\n"
            f"{s['with_photo']} of {s['watched']} watched hotels have a photo. This run: {s['due']} to look at in "
            f"{s['cities']} cities; {s['cities_read']} cities read ({s['requests']} requests), {s['found']} photos "
            f"found, {s['no_photo']} listed without a photo, {s['not_listed']} not in their city's listing, "
            f"{s['errors']} cities failed.\n")


class FixtureX:
    """Offline: every city answers with one saved listing."""
    def __init__(self, path):
        self.doc, self.requests = json.loads(Path(path).read_text()), 0

    def list(self, *a, **k) -> Result:
        self.requests += 1
        return Result(True, self.doc.get("result", self.doc))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(config.DEFAULT_PATH))
    ap.add_argument("--max-minutes", type=float)
    ap.add_argument("--max-requests", type=int, help="this run only (first fill: more than photos.max_requests_per_run)")
    ap.add_argument("--fixture")
    args = ap.parse_args(argv)
    cfg = config.load(args.config)
    if args.max_requests:
        cfg["photos"]["max_requests_per_run"] = args.max_requests
    p, t = cfg["paths"], cfg["tripadvisor"]
    x = FixtureX(args.fixture) if args.fixture else Xotelo(t["base_url"], user_agent=t["user_agent"],
                                                          pause_seconds=tuple(t["pause_seconds"]))
    known = {r["pid"]: r for r in cat.read(p["photos"])}
    watch = cat.read(p["watchlist"])
    res = run(cfg, x, watch, known, date.today(), args.max_minutes or cfg["photos"]["max_minutes"])
    path = Path(p["photos"])
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(known.values(), key=lambda r: r["pid"]))
    md = summary_md(res)
    out = Path(p["out_dir"])
    out.mkdir(parents=True, exist_ok=True)
    (out / "photos_summary.md").write_text(md, encoding="utf-8")
    print(json.dumps(res))
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
