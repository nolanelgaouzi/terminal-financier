"""A commodity is quoted by futures contracts that follow one another. Yahoo's daily bars change contract without a word,
one session after the price: a day change across two contracts is false. The one shown is the one Yahoo publishes
with the price, when both belong to the same session (rule: test_published_change.py), or none."""
import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from app.core.context import get_cache
from app.core.http import UpstreamError
from app.providers import yahoo
from app.services import alerts, history, insights, market
from app.services import portfolio as svc

UTC = timezone.utc


def ts(day: str, hour: int = 18, minute: int = 44) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour:02}:{minute:02}:00").replace(tzinfo=UTC).timestamp())


def chart(symbol, closes: dict, price, day, change_pct, typ="FUTURE", before: int = 0, session: int = 0):
    """``before``: that many quiet sessions ahead of ``closes``, for the figures that need a long history.
    ``session``: 1 when Yahoo has already moved on to the session after that of the price."""
    opened = ts(day, 5, 0) + session * 86400
    first, start = min(closes), closes[min(closes)]
    quiet = {(datetime.fromisoformat(first) - timedelta(days=i)).date().isoformat():
             start * (1 + 0.004 * math.sin(i)) for i in range(before, 0, -1)}
    return {"symbol": symbol, "name": symbol, "currency": "USD", "exchange": "NY Mercantile", "timezone": None,
            "utc_offset": -5 * 3600, "instrument_type": typ, "price": price, "market_time": ts(day),
            "change_pct": change_pct, "session": [opened, opened + 86340], "previous_close": None,
            "day_high": None, "day_low": None,
            "fifty_two_week_high": None, "fifty_two_week_low": None, "dividends": [],
            "bars": [{"t": ts(d, 5, 0), "o": c, "h": c, "l": c, "c": c, "v": 1, "a": c}
                     for d, c in (quiet | closes).items()]}


# Natural gas, real figures. On December 24 the price is already that of February, the bars are still those of January:
# -11.8% instead of -1.76%. On November 27 the bars have just changed: +6.8% instead of -4.57%.
BEFORE = ("NG=F", {"2026-12-22": 3.579, "2026-12-23": 3.543, "2026-12-24": 3.444}, 3.125, "2026-12-24", -1.76)
AFTER = ("NG=F", {"2026-11-24": 3.323, "2026-11-25": 3.269, "2026-11-27": 3.491}, 3.491, "2026-11-27", -4.57)
EARLIER = ("NG=F", BEFORE[1], 3.444, "2026-12-24", -2.794)  # read just before: price and closes of January agree
GOLD = ("GC=F", {"2026-12-22": 3607.3, "2026-12-23": 3618.6, "2026-12-24": 3646.7}, 3646.7, "2026-12-24", 0.777)


@pytest.fixture
def refused(monkeypatch):
    """Yahoo refuses the quotes; ``charts`` holds what its price history answers."""
    charts: dict[str, dict] = {}

    async def refuse(*_):
        raise UpstreamError("yahoo", "HTTP 429 for query1.finance.yahoo.com", 429)

    async def one_chart(symbol, *_):
        if symbol not in charts:
            raise UpstreamError("yahoo", f"no chart for {symbol}")
        return charts[symbol]

    monkeypatch.setattr(yahoo, "quotes", refuse)
    monkeypatch.setattr(yahoo, "quote_summary", refuse)
    monkeypatch.setattr(yahoo, "chart", one_chart)
    return charts


def answering(monkeypatch, *left_out, **changes):
    """Yahoo answers, except for the symbols it leaves out."""
    async def quotes(symbols):
        return [yahoo.normalize_quote({"symbol": s, "shortName": s, "regularMarketPrice": 5.0, "regularMarketChange": 0.1,
                                       "regularMarketChangePercent": 2.0, "regularMarketTime": ts("2026-12-24"),
                                       **changes.get(s.replace("=", "_"), {})}) for s in symbols if s not in left_out]

    monkeypatch.setattr(yahoo, "quotes", quotes)


# --------------------------------------------------------------------------------------- the day change itself
@pytest.mark.parametrize("case", [BEFORE, AFTER], ids=["price_changed_first", "bars_just_changed"])
async def test_the_day_change_never_goes_across_two_contracts(refused, case):
    refused["NG=F"] = chart(*case)
    q = (await market.get_quotes(["NG=F"]))[0]["NG=F"]
    assert (q["price"], q["market_time"], q["change_pct"]) == (case[2], ts(case[3]), case[4])
    refused["NG=F"] = chart(*case, session=1)
    get_cache().invalidate()
    q = (await market.get_quotes(["NG=F"]))[0]["NG=F"]
    assert (q["price"], q["previous_close"], q["change"], q["change_pct"]) == (case[2], None, None, None)


async def test_day_change_is_kept_within_one_contract(refused):
    refused["GC=F"] = chart(*GOLD)
    assert (await market.get_quotes(["GC=F"]))[0]["GC=F"]["change_pct"] == 0.777


async def test_a_future_without_any_check_has_no_day_change_a_share_keeps_it(refused):
    refused["GC=F"] = chart(*GOLD[:4], None)
    refused["AAPL"] = chart("AAPL", *GOLD[1:4], None, typ="EQUITY")
    q = (await market.get_quotes(["GC=F", "AAPL"]))[0]
    assert q["GC=F"]["change_pct"] is None and q["AAPL"]["change_pct"] == pytest.approx(0.7765, abs=1e-4)


@pytest.mark.parametrize("case", [BEFORE, AFTER], ids=["price_changed_first", "bars_just_changed"])
async def test_the_table_does_not_compute_it_again(refused, case):
    refused["NG=F"] = chart(*case)
    row = next(r for r in (await market.monitor("commodities"))["data"] if r["symbol"] == "NG=F")
    assert (row["price"], row["change_pct"]) == (case[2], case[4])
    refused["NG=F"] = chart(*case, session=1)
    get_cache().invalidate()
    row = next(r for r in (await market.monitor("commodities"))["data"] if r["symbol"] == "NG=F")
    assert (row["price"], row["change"], row["change_pct"]) == (case[2], None, None)


async def test_the_table_ignores_a_long_history_read_just_before_the_change_of_contract(refused, monkeypatch):
    """The table also reads two years of closes, kept 30 minutes: they can still be those of the previous contract."""
    async def by_length(symbol, range_, *_):
        if symbol != "NG=F":
            raise UpstreamError("yahoo", f"no chart for {symbol}")
        return chart(*BEFORE) if range_ == "1mo" else chart(*EARLIER)

    monkeypatch.setattr(yahoo, "chart", by_length)
    row = next(r for r in (await market.monitor("commodities"))["data"] if r["symbol"] == "NG=F")
    assert (row["price"], row["change_pct"]) == (3.125, -1.76)


async def test_a_live_quote_without_change_does_not_borrow_one_for_a_commodity(refused, monkeypatch):
    none = {"regularMarketChange": None, "regularMarketChangePercent": None}
    answering(monkeypatch, NG_F={"regularMarketPrice": 3.125, **none}, AAPL={"regularMarketPrice": 3646.7, **none})
    refused["NG=F"], refused["AAPL"] = chart(*EARLIER), chart("AAPL", *GOLD[1:], typ="EQUITY")
    ng, aapl = (await market.build_rows([("NG=F", {}), ("AAPL", {})]))[0]
    assert (ng["price"], ng["change"], ng["change_pct"]) == (3.125, None, None)
    assert aapl["change_pct"] == pytest.approx(0.7765, abs=1e-4), "a share has a single series of closes"


async def test_a_live_quote_without_change_is_not_compared_with_an_older_history(refused, monkeypatch):
    """The last bar of a history that stops days earlier is not the previous session."""
    answering(monkeypatch, AAPL={"regularMarketPrice": 110.0, "regularMarketChange": None,
                                 "regularMarketChangePercent": None})
    refused["AAPL"] = chart("AAPL", {"2026-12-10": 99.0, "2026-12-11": 100.0}, 100.0, "2026-12-11", 1.0, typ="EQUITY")
    row = (await market.build_rows([("AAPL", {})]))[0][0]
    assert row["price"] == 110.0 and row["change_pct"] is None


# ----------------------------------------------------------------- briefing, unusual moves, alerts, snapshots, signals
def crash(symbol="GC=F"):
    """A false -11.8% on a calm price: it would be the most unusual move of the day. Yahoo's own is not of that day."""
    return chart(symbol, *BEFORE[1:], before=300, session=1)


def calm(refused, *but):
    for group in insights.PRICE_GROUPS:
        for s, _ in market.GROUPS[group]():
            if s not in but:
                refused[s] = chart(s, {"2026-12-22": 100.0, "2026-12-23": 100.1, "2026-12-24": 100.2}, 100.2,
                                   "2026-12-24", 0.0999, before=300,
                                   typ="FUTURE" if s.endswith("=F") else "CURRENCY" if s.endswith("=X") else "INDEX")


async def test_the_briefing_and_its_unusual_moves_never_carry_it(refused):
    calm(refused)
    refused["GC=F"] = crash()
    data = (await insights.briefing())["data"]
    gold = next(k for k in data["key"] if k["symbol"] == "GC=F")
    oil = next(k for k in data["key"] if k["symbol"] == "CL=F")
    assert gold["price"] == 3.125 and gold["change_pct"] is None
    assert oil["change_pct"] == pytest.approx(0.0999, abs=1e-3), "the other commodities keep theirs"
    assert data["unusual"] == []
    assert not [t for s in data["statements"] if "Gold: " in (t := s["text"]) and ("session" in t or "daily move" in t)]


async def test_a_true_move_is_still_unusual(refused):
    calm(refused)
    refused["GC=F"] = chart("GC=F", {"2026-12-22": 100.0, "2026-12-23": 100.0, "2026-12-24": 90.0}, 90.0, "2026-12-24",
                            -10.0, before=300)
    assert [u["symbol"] for u in (await insights.briefing())["data"]["unusual"]] == ["GC=F"]


@pytest.mark.parametrize("case", [BEFORE, AFTER], ids=["price_changed_first", "bars_just_changed"])
async def test_no_change_alert_goes_off_but_price_alerts_do(refused, case):
    refused["NG=F"] = chart(*case)
    alerts.create_alert("change_below", "NG=F", {"pct": -5}, None, False)
    alerts.create_alert("change_above", "NG=F", {"pct": 5}, None, False)
    assert await alerts.evaluate_all() == 0 and alerts.events() == []
    alerts.create_alert("price_below", "NG=F", {"level": 4}, None, False)
    assert await alerts.evaluate_all() == 1


async def test_a_snapshot_never_records_it(refused, monkeypatch):
    """Yahoo gives its quotes but leaves gold out: only its price comes from the history."""
    calm(refused)
    refused["GC=F"] = crash()
    answering(monkeypatch, "GC=F")
    _, _, snap = await history.take(lambda: datetime(2026, 12, 24, 20, tzinfo=UTC))
    gold = next(p for p in snap["prices"] if p["symbol"] == "GC=F")
    assert (gold["price"], gold["price_source"]) == (3.125, "history")
    assert not {"change", "change_pct"} & gold.keys()
    assert "GC=F" not in [u["symbol"] for u in snap["unusual"]]
    assert not [t for s in snap["statements"] if "Gold: " in (t := s["text"]) and ("session" in t or "daily move" in t)]


def snapshot(**contracts):
    prices = [{"group": "commodities", "symbol": s.replace("_", "="), "name": s, "price": p, **({"contract_code": c} if c else {})}
              for s, (p, c) in contracts.items()]
    history.save("2026-12-23", "2026-12-23T09:00:00+01:00", {
        "headline": None, "statements": [], "unusual": [], "key": [p["symbol"] for p in prices], "macro": {}, "events": [],
        "news": [], "missing": [], "prices": prices})


async def test_the_gap_since_a_snapshot_compares_one_contract_with_itself(refused, monkeypatch):
    future = {"quoteType": "FUTURE"}
    answering(monkeypatch, NG_F={"regularMarketPrice": 3.125, "underlyingExchangeSymbol": "NGG27.NYM", **future},
              CL_F={"regularMarketPrice": 80.0, "underlyingExchangeSymbol": "CLG27.NYM", **future},
              GC_F={"regularMarketPrice": 3646.7, "underlyingExchangeSymbol": "GCG27.CMX", **future})
    snapshot(NG_F=(3.543, "NGF27.NYM"), CL_F=(100.0, "CLG27.NYM"), GC_F=(3600.0, None))
    now = (await history.since("2026-12-23"))["data"]
    assert (now["NG=F"]["price"], now["NG=F"]["change_pct"]) == (3.125, None), "January against February"
    assert now["CL=F"]["change_pct"] == -20.0
    assert now["GC=F"]["change_pct"] is None, "older snapshot: its contract is not known"


@pytest.mark.parametrize("code", ["NGF27.NYM", None])
async def test_the_gap_is_left_out_when_the_history_does_not_name_the_contract(refused, code):
    refused["NG=F"] = chart(*BEFORE)
    snapshot(NG_F=(3.543, code))
    now = (await history.since("2026-12-23"))["data"]["NG=F"]
    assert (now["price"], now["change_pct"]) == (3.125, None)


async def test_a_snapshot_records_the_contract(refused, monkeypatch):
    calm(refused)
    answering(monkeypatch, NG_F={"quoteType": "FUTURE", "underlyingExchangeSymbol": "NGG27.NYM"})
    snap = (await history.take(lambda: datetime(2026, 12, 24, 20, tzinfo=UTC)))[2]
    assert next(p for p in snap["prices"] if p["symbol"] == "NG=F")["contract_code"] == "NGG27.NYM"
    assert "contract_code" not in next(p for p in snap["prices"] if p["symbol"] == "^GSPC")
    assert json.dumps(snap)


@pytest.mark.parametrize("case", [BEFORE, AFTER], ids=["price_changed_first", "bars_just_changed"])
async def test_the_signals_of_a_commodity_do_not_carry_it(refused, case):
    refused["NG=F"] = chart(*case, before=300, session=1)
    texts = [s["text"] for s in (await insights.security("NG=F"))["data"]["statements"]]
    assert texts and not [t for t in texts if "latest session" in t or "daily move" in t]


async def test_the_day_result_of_a_portfolio_is_unknown_not_zero(refused):
    pid = svc.create_portfolio("T", "USD")["id"]
    svc.add_transactions(pid, [dict(date="2026-01-05", symbol="NG=F", type="BUY", quantity=10, price=3, fees=0,
                                    currency="USD")])
    refused["NG=F"] = chart(*BEFORE, session=1)
    s = (await svc.valuation(pid))["data"]["summary"]
    assert s["market_value"] == pytest.approx(31.25) and s["day_pnl"] is None


async def test_a_portfolio_says_which_position_its_day_result_leaves_out(refused):
    pid = svc.create_portfolio("T", "USD")["id"]
    svc.add_transactions(pid, [dict(date="2026-01-05", symbol=s, type="BUY", quantity=10, price=3, fees=0, currency="USD")
                               for s in ("NG=F", "GC=F")])
    refused["NG=F"], refused["GC=F"] = chart(*BEFORE, session=1), chart(*GOLD)
    env = await svc.valuation(pid)
    assert env["data"]["summary"]["day_pnl"] == pytest.approx(281.2, abs=0.05)
    assert [e for e in env["errors"] if "day change" in e] == ["NG=F: no day change - excluded from the day result"]


# --------------------------------------------------------------------------------------- what Yahoo sends
def test_the_history_carries_yahoo_s_own_day_change():
    r = {"meta": {"symbol": "NG=F", "regularMarketPrice": 3.125, "regularMarketChangePercent": -1.76}, "timestamp": [],
         "indicators": {"quote": [{}]}}
    assert yahoo.parse_chart(r)["change_pct"] == -1.76


@pytest.mark.parametrize("kind, answer, code", [
    ("FUTURE", {"underlyingSymbol": "NG.NYM", "underlyingExchangeSymbol": "NGG27.NYM"}, "NGG27.NYM"),  # as Yahoo sends it
    ("FUTURE", {"underlyingSymbol": "NG.NYM"}, None),
    ("FUTURE", {"underlyingExchangeSymbol": "NG.NYM"}, None),  # no month: it would be equal from one contract to the next
    ("EQUITY", {"underlyingExchangeSymbol": "NGG27.NYM"}, None)])
def test_a_contract_is_known_only_with_its_month(kind, answer, code):
    assert yahoo.normalize_quote({"quoteType": kind, **answer})["contract_code"] == code
