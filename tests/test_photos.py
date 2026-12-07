"""Hotel photos (hotel_scraper/photos.py; owner, 2026-12-07): the main photo from TripAdvisor's listing, on a real
captured Xotelo list response (tests/fixtures/xotelo_list_trieste.json)."""
import json
from datetime import date
from pathlib import Path

from hotel_scraper import config, photos
from hotel_scraper.xotelo import Result

FIX = Path(__file__).parent / "fixtures" / "xotelo_list_trieste.json"
DOC = json.loads(FIX.read_text())
ITEMS = DOC.get("result", DOC)["list"]


class FakeX:
    def __init__(self, answers=None):
        self.requests, self.answers, self.keys = 0, answers, []

    def list(self, key, offset=0, limit=100, sort="best_value"):
        self.requests += 1
        self.keys.append((key, offset))
        if self.answers is not None:
            return self.answers.pop(0)
        return Result(True, {"list": ITEMS, "total_count": len(ITEMS)})


def cfg(**pc):
    c = config.load()
    c["photos"] = {**c["photos"], **pc}
    return c


def pid_of(item):
    return f"ta:{photos.ids(item)[1]}"


def test_main_photo_from_the_listing():
    first, second = ITEMS[0], ITEMS[1]
    watch = [{"pid": pid_of(first)}, {"pid": pid_of(second)}, {"pid": "ta:g187813-d999999999"}, {"pid": "osm:n1"}]
    known, x = {}, FakeX()
    s = photos.run(cfg(), x, watch, known, date(2026, 12, 7), 10, now="2026-12-07T10:00:00+00:00")
    assert known[pid_of(first)] == {"pid": pid_of(first), "photo": first["image"], "source": "tripadvisor",
                                    "status": "ok", "checked_at": "2026-12-07T10:00:00+00:00"}
    assert first["image"].startswith("https://dynamic-media-cdn.tripadvisor.com/")
    assert known["ta:g187813-d999999999"]["status"] == "not_listed" and "osm:n1" not in known
    assert x.keys == [("g187813", 0)]                    # one city listing for all three
    assert s["found"] == 2 and s["not_listed"] == 1 and s["with_photo"] == 2


def test_looked_at_again_only_when_due():
    pc = config.load()["photos"]
    known = {"ta:g1-d1": {"status": "ok", "checked_at": "2026-11-01T00:00:00+00:00"},
             "ta:g1-d2": {"status": "not_listed", "checked_at": "2026-11-30T00:00:00+00:00"},
             "ta:g1-d3": {"status": "not_listed", "checked_at": "2026-11-01T00:00:00+00:00"}}
    watch = [{"pid": p} for p in ("ta:g1-d1", "ta:g1-d2", "ta:g1-d3", "ta:g1-d4")]
    assert photos.due(watch, known, date(2026, 12, 7), pc) == ["ta:g1-d3", "ta:g1-d4"]


def test_a_photo_found_before_stays_and_an_unfinished_listing_waits():
    first = ITEMS[0]
    known = {pid_of(first): {"pid": pid_of(first), "photo": "https://media-cdn.tripadvisor.com/old.jpg",
                             "status": "ok", "checked_at": "2026-01-01T00:00:00+00:00"},
             "ta:g187813-d777": {"pid": "ta:g187813-d777", "photo": "", "status": "not_listed",
                                 "checked_at": "2026-01-01T00:00:00+00:00"}}
    page = [dict(first, image="")]                      # listed now without a photo
    x = FakeX([Result(True, {"list": page, "total_count": 500}), Result(False, error="HTTP 429")])
    photos.run(cfg(), x, [{"pid": pid_of(first)}, {"pid": "ta:g187813-d777"}], known, date(2026, 12, 7), 10)
    assert known[pid_of(first)]["photo"] == "https://media-cdn.tripadvisor.com/old.jpg"
    assert known[pid_of(first)]["status"] == "no_photo"
    assert known["ta:g187813-d777"]["checked_at"].startswith("2026-01-01")   # not judged on a partial listing


def test_only_photo_server_addresses():
    hosts = ["tripadvisor.com"]
    assert photos.photo_of({"image": "https://dynamic-media-cdn.tripadvisor.com/a.jpg"}, hosts)
    assert photos.photo_of({"image": "http://dynamic-media-cdn.tripadvisor.com/a.jpg"}, hosts) == ""
    assert photos.photo_of({"image": "https://evil.example/tripadvisor.com.jpg"}, hosts) == ""
    assert photos.city("ta:g187813-d203235") == "g187813" and photos.city("bk:it/x") is None


def test_budget_stops_between_cities():
    watch = [{"pid": f"ta:g{c}-d{i}"} for c in (1, 2) for i in range(2)]
    x = FakeX()
    s = photos.run(cfg(max_requests_per_run=1), x, watch, {}, date(2026, 12, 7), 10)
    assert s["cities_read"] == 1 and x.requests == 1
