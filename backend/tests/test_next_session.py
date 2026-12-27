"""Yahoo answers normally, but the session is over and it has already moved on to the next one (night, weekend,
holiday): it then compares the price with the close of its own day, about 0%. Real figures of Christmas 2026."""
import json
import time
from datetime import datetime, timezone

import pytest

from app.core.context import get_cache
from app.core.http import UpstreamError
from app.providers import yahoo
from app.services import alerts, equity, history, insights, market
from app.services import portfolio as svc
from tests.test_futures_contract import calm, chart

UTC = timezone.utc


def at(day: int, hour: int, minute: int = 0, month: int = 12) -> int:
    return int(datetime(2026, month, day, hour, minute, tzinfo=UTC).timestamp())


class Yahoo:
    """What Yahoo answers at a given time, and the price histories it is asked for."""

    def __init__(self):
        self.now, self.quotes, self.charts, self.asked = 0, {}, {}, []

    def sees(self, symbol, h, price, start, when, now, **more):
        """At ``now``: a quote of ``when`` whose change starts from ``start``, and the history ``h``."""
        self.now, self.charts[symbol] = now, h
        self.quotes[symbol] = {
            "symbol": symbol, "shortName": symbol, "quoteType": h["instrument_type"], "regularMarketPrice": price,
            "regularMarketChange": price - start, "regularMarketChangePercent": (price / start - 1) * 100,
            "regularMarketTime": when, "regularMarketPreviousClose": start} | more


@pytest.fixture
def web(monkeypatch):
    y = Yahoo()

    async def quotes(symbols):
        return [yahoo.normalize_quote(y.quotes[s]) for s in symbols if s in y.quotes]

    async def one_chart(symbol, *_):
        y.asked.append(symbol)
        if symbol not in y.charts:
            raise UpstreamError("yahoo", f"no chart for {symbol}")
        return y.charts[symbol]

    async def no_page(*_):
        raise UpstreamError("yahoo", "HTTP 429", 429)

    monkeypatch.setattr(yahoo, "quotes", quotes)
    monkeypatch.setattr(yahoo, "chart", one_chart)
    monkeypatch.setattr(yahoo, "quote_summary", no_page)
    monkeypatch.setattr(market, "now", lambda: y.now, raising=False)
    return y


def later(*keep):
    """Half a minute later: the quotes are asked again. ``keep``: histories that are not read again (30 minutes)."""
    cache = get_cache()
    kept = {k: v for k, v in cache._mem.items() if k.startswith("ypc:") or any(k == f"yc:{s}:2y:1d" for s in keep)}
    for prefix in ("yq:", "yqs:", "yc:"):
        cache.invalidate(prefix)
    for k, (value, _) in kept.items():
        cache.put(k, value)


async def quote(symbol):
    return (await market.get_quotes([symbol]))[0][symbol]


def day_change(q):
    return None if q["change_pct"] is None else round(q["change_pct"], 2)


# ------------------------------------------------------------------------------------------------------ indices
VIX = {"2026-12-22": 17.35, "2026-12-23": 15.68, "2026-12-24": 14.82}


def vix(day=24, closes=VIX, before=0):
    """History of the VIX while Yahoo describes the session of ``day``."""
    h = chart("^VIX", closes, closes[max(closes)], max(closes), 0.0, typ="INDEX", before=before)
    return h | {"utc_offset": -6 * 3600, "market_time": at(24, 18, 15), "session": [at(day, 8), at(day, 21, 15)],
                "bars": [b | {"t": b["t"] + 3 * 3600} for b in h["bars"]]}  # Chicago: a session starts at 08:00 UTC


MONDAY = VIX | {"2026-12-28": 15.4}
MOMENTS = {  # history, price, close Yahoo starts from, time of the price, time now, change expected
    "session": (vix(closes=VIX | {"2026-12-24": 15.1}), 15.0, 15.68, at(24, 15), at(24, 15, 15), -4.34),
    "just_after_the_close": (vix(), 14.82, 15.68, at(24, 18, 15), at(24, 21, 30), -5.48),
    "holiday": (vix(25), 14.82, 14.82, at(24, 18, 15), at(25, 14), -5.48),
    "weekend": (vix(25), 14.82, 14.82, at(24, 18, 15), at(27, 12), -5.48),
    "night_before_the_reopening": (vix(28), 14.82, 14.82, at(24, 18, 15), at(28, 6), -5.48),
    "just_reopened": (vix(28, MONDAY), 15.5, 14.82, at(28, 8, 5), at(28, 8, 20), 4.59),
}


@pytest.mark.parametrize("moment", MOMENTS)
async def test_the_vix_has_the_change_of_its_last_session_at_any_time(web, moment):
    h, price, start, when, now, expected = MOMENTS[moment]
    web.sees("^VIX", h, price, start, when, now)
    q = await quote("^VIX")
    assert (q["price"], day_change(q)) == (price, expected)
    assert q["price"] - q["change"] == pytest.approx(q["previous_close"])
    assert q.get("change_source") is None


async def test_a_history_read_before_yahoo_moved_on_is_enough(web):
    """It is kept 30 minutes and still describes the old session: the close the change starts from gives it away."""
    web.sees("^VIX", vix(24), 14.82, 14.82, at(24, 18, 15), at(25, 6))
    assert day_change(await quote("^VIX")) == -5.48


@pytest.mark.parametrize("h", [vix(28), vix(25), vix(24)], ids=["read_at_night", "weekend", "last_session"])
async def test_a_history_read_before_the_opening_leaves_the_right_change_alone(web, h):
    web.sees("^VIX", h, 15.5, 14.82, at(28, 8, 5), at(28, 8, 20))
    q = await quote("^VIX")
    assert day_change(q) == 4.59 and q["previous_close"] == 14.82


async def test_a_price_dated_from_the_holiday_is_that_of_the_last_session(web):
    web.sees("^VIX", vix(28), 14.82, 14.82, at(25, 18), at(27, 12))
    assert day_change(await quote("^VIX")) == -5.48


async def test_a_flat_day_stays_flat(web):
    web.sees("^VIX", vix(28, VIX | {"2026-12-24": 15.68}), 15.68, 15.68, at(24, 18, 15), at(27, 12))
    assert day_change(await quote("^VIX")) == 0


async def test_an_index_without_an_earlier_close_shows_nothing_rather_than_zero(web):
    """Some indices have a history of a single day (Tadawul)."""
    web.sees("^VIX", vix(28, {"2026-12-24": 14.82}), 14.82, 14.82, at(24, 18, 15), at(27, 12))
    q = await quote("^VIX")
    assert (q["previous_close"], q["change"], q["change_pct"], q.get("change_source")) == (None, None, None, "withheld")


async def test_an_index_opened_before_its_official_hours_keeps_its_change(web):
    """Some indices are computed a few minutes before the session Yahoo describes."""
    web.sees("^VIX", vix(28), 15.0, 14.82, at(28, 7, 55), at(28, 7, 58))
    assert day_change(await quote("^VIX")) == 1.21


async def test_the_correction_of_the_euro_stoxx_is_the_same_as_before(web):
    closes = {"2026-12-21": 6160.2598, "2026-12-22": 6173.0298, "2026-12-23": 6241.5, "2026-12-24": 6257.1899}
    for session in (23, 24, 28):
        h = chart("^STOXX50E", closes, 6257.19, "2026-12-24", 1.363, typ="INDEX") | {
            "utc_offset": 3600, "market_time": at(24, 17), "session": [at(session, 8), at(session, 16, 30)]}
        web.sees("^STOXX50E", h, 6257.19, 6173.03, at(24, 17), at(27, 12))
        later()
        assert day_change(await quote("^STOXX50E")) == 0.25


# -------------------------------------------------------------------------------------- commodities and currencies
GOLD = {"2026-12-22": 3607.3, "2026-12-23": 3618.6, "2026-12-24": 3651.5}
GAS = {"2026-12-22": 3.579, "2026-12-23": 3.543, "2026-12-24": 3.126}  # the last but one is that of another contract


def future(symbol, closes, start, day=24, seen=None):
    """History while Yahoo describes the session of ``day``; ``seen``: time of its price; ``start``: Yahoo's close."""
    price = closes[max(closes)]
    return chart(symbol, closes, price, max(closes), round((price / start - 1) * 100, 3)) | {
        "market_time": seen or at(24, 18, 44), "session": [at(day, 5), at(day, 5) + 86340]}


def contract(code):
    return {"underlyingExchangeSymbol": code}


def thursday(web, symbol="GC=F", closes=GOLD, price=3640.0, start=3618.6, code="GCG27.CMX"):
    web.sees(symbol, future(symbol, closes, start, seen=at(24, 15)), price, start, at(24, 15), at(24, 15, 10),
             **contract(code))


def weekend(web, symbol="GC=F", closes=GOLD, price=3651.5, start=3646.7, code="GCG27.CMX", now=at(27, 12), day=27):
    web.sees(symbol, future(symbol, closes, start, day), price, start, at(24, 18, 44), now, **contract(code))


NOTHING = (None, None, None, "withheld")


def shown(q):
    return q["previous_close"], q["change"], day_change(q), q.get("change_source")


async def test_a_commodity_keeps_yahoos_change_during_the_session(web):
    thursday(web)
    assert day_change(await quote("GC=F")) == 0.59


@pytest.mark.parametrize("now", [at(25, 5, 10), at(25, 14), at(27, 12)], ids=["night", "holiday", "weekend"])
async def test_a_commodity_never_seen_during_its_session_has_no_change(web, now):
    """+0.13% on the 27th: the price against the settlement of its own day. The closes prove no contract."""
    weekend(web, now=now)
    assert shown(await quote("GC=F")) == NOTHING


@pytest.mark.parametrize("symbol, closes, price, start, reset, code, expected", [
    ("GC=F", GOLD, 3651.5, 3618.6, 3646.7, "GCG27.CMX", 0.91),
    ("NG=F", GAS, 3.126, 3.182, 3.125, "NGG27.NYM", -1.76)])  # -11.8% with the closes
async def test_the_close_yahoo_gave_for_this_contract_during_the_session_is_kept(web, symbol, closes, price, start,
                                                                                  reset, code, expected):
    thursday(web, symbol, closes, price * 1.001, start, code)
    await quote(symbol)
    for now in (at(25, 5, 10), at(25, 14), at(27, 12)):
        later()
        weekend(web, symbol, closes, price, reset, code, now)
        q = await quote(symbol)
        assert (q["previous_close"], day_change(q), q.get("change_source")) == (start, expected, None)


@pytest.mark.parametrize("code", ["GCJ27.CMX", "GC=F", None], ids=["next_contract", "without_month", "unknown"])
async def test_the_close_of_another_contract_is_not_used(web, code):
    thursday(web)
    await quote("GC=F")
    later()
    weekend(web, code=code)
    assert shown(await quote("GC=F")) == NOTHING


async def test_a_contract_without_name_is_never_remembered(web):
    thursday(web, code=None)
    await quote("GC=F")
    later()
    weekend(web, code=None)
    assert shown(await quote("GC=F")) == NOTHING


async def test_the_close_of_an_older_session_is_not_used(web):
    web.sees("GC=F", future("GC=F", GOLD, 3607.3, 23, at(23, 15)), 3610.0, 3607.3, at(23, 15), at(23, 15, 10),
             **contract("GCG27.CMX"))
    await quote("GC=F")
    later()
    weekend(web)
    assert shown(await quote("GC=F")) == NOTHING


@pytest.mark.parametrize("seen_before", [True, False])
async def test_a_commodity_with_a_history_read_just_before_yahoo_moved_on(web, seen_before):
    """The old copy still describes the session of the price: +0.13% would pass for a good change for half an hour."""
    if seen_before:
        thursday(web)
        await quote("GC=F")
    web.charts["GC=F"] = future("GC=F", GOLD, 3618.6)
    later()
    await market.get_history("GC=F")
    web.sees("GC=F", web.charts["GC=F"], 3651.5, 3646.7, at(24, 18, 44), at(25, 5, 10), **contract("GCG27.CMX"))
    q = await quote("GC=F")
    assert shown(q)[2:] == ((0.91, None) if seen_before else (None, "withheld"))


async def test_the_close_seen_during_the_session_wins_over_a_later_one(web):
    """Even if Yahoo started again from the close of the day before it changed the session it describes."""
    thursday(web)
    await quote("GC=F")
    later()
    weekend(web, day=24, now=at(25, 5, 10))
    assert day_change(await quote("GC=F")) == 0.91


async def test_a_session_that_yahoo_still_describes_after_its_end_is_right(web):
    web.sees("GC=F", future("GC=F", GOLD, 3618.6), 3651.5, 3618.6, at(24, 18, 44), at(25, 5, 10),
             **contract("GCG27.CMX"))
    assert day_change(await quote("GC=F")) == 0.91


@pytest.mark.parametrize("old", [future("GC=F", GOLD, 3646.7, 27), future("GC=F", GOLD, 3618.6)],
                         ids=["read_on_sunday_before_the_opening", "read_on_thursday"])
async def test_a_history_read_before_the_opening_does_not_erase_the_change_of_a_commodity(web, old):
    web.sees("GC=F", old, 3660.0, 3646.7, at(27, 23, 4), at(27, 23, 14), **contract("GCG27.CMX"))
    assert day_change(await quote("GC=F")) == 0.36


async def test_a_contract_that_changes_during_the_session_keeps_yahoos_change(web):
    thursday(web, "NG=F", GAS, 3.5, 3.543, "NGF27.NYM")
    await quote("NG=F")
    later("NG=F")
    web.sees("NG=F", web.charts["NG=F"], 3.13, 3.182, at(24, 16), at(24, 16, 10), **contract("NGG27.NYM"))
    assert day_change(await quote("NG=F")) == -1.63
    later()
    weekend(web, "NG=F", GAS, 3.126, 3.125, "NGG27.NYM")
    assert day_change(await quote("NG=F")) == -1.76


async def test_a_close_that_yahoo_corrects_during_the_session_is_followed(web):
    for start, expected in ((3618.6, 0.59), (3620.0, 0.55)):
        thursday(web, start=start)
        assert day_change(await quote("GC=F")) == expected
        later()
    weekend(web)
    assert (await quote("GC=F"))["previous_close"] == 3620.0


async def test_the_next_session_replaces_the_close_that_was_kept(web):
    thursday(web)
    await quote("GC=F")
    later()
    web.sees("GC=F", future("GC=F", GOLD, 3646.7, 28, at(28, 15)), 3700.0, 3646.7, at(28, 15), at(28, 15, 10),
             **contract("GCG27.CMX"))
    await quote("GC=F")
    later()
    web.sees("GC=F", future("GC=F", GOLD, 3700.0, 29, at(28, 21)), 3700.0, 3699.0, at(28, 21), at(29, 5, 10),
             **contract("GCG27.CMX"))
    assert (await quote("GC=F"))["previous_close"] == 3646.7


def currency(symbol, day, price, start, seen):
    return chart(symbol, {"2026-12-23": price * 1.01, "2026-12-24": price * 1.02}, price, "2026-12-24",
                 round((price / start - 1) * 100, 4), typ="CURRENCY") | {
        "utc_offset": 0, "market_time": seen, "session": [at(day, 0), at(day, 23, 59)]}


def pair(web, symbol, day, price, start, when, now, low=None, high=None, old=None):
    web.sees(symbol, old or currency(symbol, day, price, start, when), price, start, when, now,
             regularMarketDayLow=low, regularMarketDayHigh=high)


async def test_a_currency_whose_price_is_that_of_fridays_session_keeps_its_change_all_weekend(web):
    pair(web, "EURUSD=X", 25, 1.0704346, 1.0699764, at(25, 22, 29), at(27, 12), 1.0697, 1.0716)
    q = await quote("EURUSD=X")
    assert (day_change(q), q.get("change_source")) == (0.04, None)


async def test_a_currency_whose_last_price_is_only_dated_again_keeps_its_change(web):
    """Pound: one price since the close of Friday, the same."""
    pair(web, "GBPUSD=X", 25, 1.2796396, 1.279984, at(27, 2, 34), at(27, 12), 1.2796396, 1.2796396)
    assert day_change(await quote("GBPUSD=X")) == -0.03


async def test_a_currency_that_moved_since_the_session_described_has_no_change(web):
    """Yuan: +0.17% on Sunday, from the close of Thursday; +0.03% for the session of Friday."""
    pair(web, "USDCNY=X", 25, 6.6808, 6.6693, at(27, 3, 30), at(27, 12), 6.6713, 6.6808)
    assert shown(await quote("USDCNY=X")) == NOTHING


@pytest.mark.parametrize("seen_before", [True, False])
async def test_a_currency_that_does_not_trade_at_night(web, seen_before):
    """Rupee: after midnight in London, Yahoo is in the new session, the price still in the old one."""
    if seen_before:
        pair(web, "USDINR=X", 24, 92.8, 92.7, at(24, 9), at(24, 9, 1))
        await quote("USDINR=X")
        later()
    pair(web, "USDINR=X", 25, 92.827, 92.827, at(24, 16), at(25, 1))
    q = await quote("USDINR=X")
    assert shown(q)[2:] == ((0.14, None) if seen_before else (None, "withheld"))


@pytest.mark.parametrize("old", [currency("EURUSD=X", 24, 1.0699764, 1.0675, at(24, 23, 50)),
                                 currency("EURUSD=X", 25, 1.0704, 1.0699764, at(27, 23, 50))],
                         ids=["every_midnight", "sunday_evening"])
async def test_a_history_read_before_midnight_does_not_erase_the_change_of_a_currency(web, old):
    pair(web, "EURUSD=X", 28, 1.0725, 1.0704346, at(28, 0, 5), at(28, 0, 6), 1.0701, 1.0730, old=old)
    assert day_change(await quote("EURUSD=X")) == 0.19


async def test_a_pegged_currency_keeps_its_change_after_midnight(web):
    """The same close two days in a row: only the date tells that the history was read the day before."""
    old = currency("USDCNY=X", 24, 6.71, 6.7052, at(24, 23, 50))
    pair(web, "USDCNY=X", 25, 6.72, 6.7052, at(25, 0, 5), at(25, 0, 6), 6.71, 6.72, old=old)
    assert day_change(await quote("USDCNY=X")) == 0.22


# ------------------------------------------------------------------------------------------- what is left alone
async def test_a_right_change_is_not_computed_again(web):
    """FTSE MIB: Yahoo rounds the closes of its history, the change of its quote is more precise."""
    closes = {"2026-12-22": 50635.0, "2026-12-23": 51193.0}
    h = chart("FTSEMIB.MI", closes, 51192.94, "2026-12-23", 1.101, typ="INDEX", session=5)
    web.sees("FTSEMIB.MI", h, 51192.94, 50635.397, at(23, 16, 35), at(28, 6))
    assert (await quote("FTSEMIB.MI"))["change"] == pytest.approx(557.543)


@pytest.mark.parametrize("typ", ["EQUITY", "ETF", "CRYPTOCURRENCY"])
async def test_shares_funds_and_crypto_are_not_touched_and_cost_nothing(web, typ):
    h = chart("X", GOLD, 3651.5, "2026-12-24", 0.13, typ=typ, session=1)
    web.sees("X", h, 3651.5, 3646.7, at(24, 18), at(27, 12))
    assert day_change(await quote("X")) == 0.13 and web.asked == []


async def test_without_history_the_quote_is_left_as_it_is(web):
    weekend(web)
    web.charts.clear()
    assert day_change(await quote("GC=F")) == 0.13


async def test_a_currency_that_yahoo_answers_under_its_short_name_is_recognised(web, monkeypatch):
    """USDNOK=X comes back as NOK=X from time to time: it is not missing, and needs no other request."""
    async def answer(url, params, **_):
        assert params["symbols"] == "AAPL,NOK=X,USDCNY=X,USDNOK=X" or params["symbols"] == "USDNOK=X"
        full = {"USDNOK=X": "NOK=X", "NOK=X": "NOK=X"}
        return {"quoteResponse": {"result": [{"symbol": full.get(s, s)} for s in params["symbols"].split(",")]}}

    monkeypatch.undo()
    monkeypatch.setattr(yahoo, "_get_json", answer)
    assert [q["symbol"] for q in await yahoo.quotes(["USDNOK=X"])] == ["USDNOK=X"]
    asked = ["AAPL", "NOK=X", "USDCNY=X", "USDNOK=X"]  # both names asked: nothing can tell them apart
    assert [q["symbol"] for q in await yahoo.quotes(asked)] == ["AAPL", "NOK=X", "USDCNY=X", "NOK=X"]


async def test_no_request_is_added_at_each_refresh(web):
    """The tables already read this history, every half hour: it serves for the check."""
    thursday(web)
    pair(web, "EURUSD=X", 24, 1.0704, 1.0699764, at(24, 15), at(24, 15, 10))
    web.sees("^VIX", *MOMENTS["session"][:5])
    symbols = ["GC=F", "EURUSD=X", "^VIX"]
    for _ in range(10):
        await market.build_rows([(s, {}) for s in symbols])
        await market.quotes_env(symbols)
        get_cache().invalidate("yq:")
    assert sorted(web.asked) == sorted(symbols)


# --------------------------------------------------------------------------------------------- the same everywhere
@pytest.fixture
def sunday(web):
    """Sunday noon. The VIX fell on Thursday; gold was seen that day, oil was not."""
    calm(web.charts)
    for s, h in list(web.charts.items()):
        # the prices of an open market: nothing to correct
        web.sees(s, h, 100.2, 100.1, h["market_time"], at(27, 12), regularMarketDayLow=100, regularMarketDayHigh=101)
    web.sees("^VIX", vix(25, before=300), 14.82, 14.82, at(24, 18, 15), at(27, 12))
    for symbol, closes, price, start, code in (("GC=F", GOLD, 3651.5, 3646.7, "GCG27.CMX"),
                                               ("CL=F", {"2026-12-23": 81.29, "2026-12-24": 80.63}, 80.63, 80.93,
                                                "CLG27.NYM")):
        h = chart(symbol, closes, price, "2026-12-24", 0.1, before=300) | {"session": [at(27, 5), at(28, 4, 59)]}
        web.sees(symbol, h, price, start, at(24, 18, 44), at(27, 12), **contract(code))
    get_cache().put("ypc:GC=F", {"contract": "GCG27.CMX", "session": [at(24, 5), at(25, 4, 59)], "close": 3618.6})
    return web


EXPECTED = {"^VIX": -5.48, "GC=F": 0.91, "CL=F": None}


async def test_tables_ticker_tape_and_watchlist(sunday):
    for group, symbols in (("indices", ["^VIX"]), ("commodities", ["GC=F", "CL=F"])):
        rows = {r["symbol"]: r for r in (await market.monitor(group))["data"]}
        listed = {r["symbol"]: r for r in (await market.quotes_env(symbols))["data"]}
        for s in symbols:
            assert day_change(rows[s]) == day_change(listed[s]) == EXPECTED[s]
            assert (rows[s]["change"] is None) == (EXPECTED[s] is None)
            assert rows[s]["change_source"] == listed[s].get("change_source") == (None if EXPECTED[s] else "withheld")


async def test_briefing_and_unusual_moves(sunday):
    data = (await insights.briefing())["data"]
    assert {k["symbol"]: day_change(k) for k in data["key"] if k["symbol"] in EXPECTED} == EXPECTED
    assert [u["symbol"] for u in data["unusual"]] == ["^VIX", "GC=F"]
    said = " ".join(s["text"] for s in data["statements"])
    assert "-5.48% in the latest session" in said and "Gold: +0.91% in the latest session" in said
    assert "Oil WTI: +" not in said and "-0.37%" not in said and "+0.13%" not in said


async def test_alerts(sunday):
    for symbol, kind, pct in (("^VIX", "change_below", -5), ("GC=F", "change_above", 0.5),
                              ("CL=F", "change_below", -0.3)):
        alerts.create_alert(kind, symbol, {"pct": pct}, None, False)
    assert await alerts.evaluate_all() == 2
    assert sorted(e["symbol"] for e in alerts.events()) == ["GC=F", "^VIX"]


def page(symbol, web):
    """The page of an instrument has its own answer of Yahoo, with the same figures."""
    q = web.quotes[symbol]
    price = {k: {"raw": q[k]} for k in ("regularMarketPrice", "regularMarketChange", "regularMarketTime")}
    return {"price": price | {"regularMarketChangePercent": {"raw": q["regularMarketChangePercent"] / 100},
                              "symbol": symbol, "shortName": symbol, "quoteType": q["quoteType"], "currency": "USD",
                              "underlyingSymbol": q.get("underlyingExchangeSymbol")},
            "summaryDetail": {"dayLow": {"raw": q.get("regularMarketDayLow")},
                              "dayHigh": {"raw": q.get("regularMarketDayHigh")}}}


@pytest.mark.parametrize("own_page", [True, False], ids=["page", "page_refused"])
@pytest.mark.parametrize("symbol", EXPECTED)
async def test_page_and_signals(sunday, monkeypatch, symbol, own_page):
    async def summary(s, *_):
        return page(s, sunday)

    if own_page:
        monkeypatch.setattr(yahoo, "quote_summary", summary)
    d = (await equity.profile(symbol))["data"]
    assert day_change(d) == EXPECTED[symbol] and d.get("change_source") == (None if EXPECTED[symbol] else "withheld")
    said = [s["text"] for s in (await insights.security(symbol))["data"]["statements"] if "latest session" in s["text"]]
    assert len(said) == (1 if EXPECTED[symbol] else 0)
    assert not said or f"{EXPECTED[symbol]:+.2f}% in the latest session" in said[0]


async def test_the_signals_of_an_index_give_the_change_of_the_tables(web):
    """Dollar index: its last bar is not its last price."""
    closes = {"2026-12-22": 106.11, "2026-12-23": 106.37, "2026-12-24": 106.06}
    h = chart("DX-Y.NYB", closes, 106.124, "2026-12-24", 0.057, typ="INDEX", session=3)
    web.sees("DX-Y.NYB", h, 106.124, 106.064, at(24, 23, 4), at(27, 12))
    assert day_change(await quote("DX-Y.NYB")) == -0.23
    said = " ".join(s["text"] for s in (await insights.security("DX-Y.NYB"))["data"]["statements"])
    assert "-0.23% in the latest session" in said


async def test_an_old_page_given_a_recent_price_says_why_its_change_is_empty(sunday, monkeypatch):
    async def older(s, *_):
        d = page(s, sunday)
        d["price"]["regularMarketTime"]["raw"] -= 86400
        return d

    refuse = yahoo.quote_summary
    monkeypatch.setattr(yahoo, "quote_summary", older)
    await equity.profile("CL=F")
    monkeypatch.setattr(yahoo, "quote_summary", refuse)
    monkeypatch.setattr("app.core.cache.time.time", lambda real=time.time: real() + 3000)
    d = (await equity.profile("CL=F"))["data"]
    assert (d["market_time"], d["price"], d["change_pct"]) == (at(24, 18, 44), 80.63, None)
    assert d["change_source"] == "withheld"


async def test_the_page_of_a_currency_dated_again_during_the_weekend(web, monkeypatch):
    async def summary(s, *_):
        return page(s, web)

    monkeypatch.setattr(yahoo, "quote_summary", summary)
    pair(web, "GBPUSD=X", 25, 1.2796396, 1.279984, at(27, 2, 34), at(27, 12), 1.2796396, 1.2796396)
    assert day_change((await equity.profile("GBPUSD=X"))["data"]) == -0.03


async def test_the_matrix_of_currencies(web):
    pair(web, "USDEUR=X", 25, 0.934, 0.9345, at(25, 22), at(27, 12))
    pair(web, "USDCNY=X", 25, 6.6808, 6.6693, at(27, 3, 30), at(27, 12), 6.6713, 6.6808)
    d = (await market.fx_matrix())["data"]
    assert d["change_pct"]["USD"]["EUR"] == pytest.approx(-0.0535, abs=1e-3)
    assert d["change_pct"]["USD"]["CNY"] is None and d["matrix"]["USD"]["CNY"] == 6.6808
    assert d["change_source"] == "withheld"


async def test_the_day_result_of_a_portfolio(sunday):
    pid = svc.create_portfolio("T", "USD")["id"]
    svc.add_transactions(pid, [dict(date="2026-01-05", symbol=s, type="BUY", quantity=1, price=10, fees=0,
                                    currency="USD") for s in ("GC=F", "CL=F")])
    v = await svc.valuation(pid)
    assert v["data"]["summary"]["day_pnl"] == pytest.approx(3651.5 - 3618.6)
    assert {p["symbol"]: day_change(p) for p in v["data"]["positions"]} == {"GC=F": 0.91, "CL=F": None}
    assert "CL=F: no day change - excluded from the day result" in v["errors"]


async def test_a_snapshot_records_it_and_the_saved_ones_do_not_change(sunday):
    from app.core.db import get_db

    old = json.dumps({"prices": [{"group": "indices", "symbol": "^VIX", "price": 14.82, "change_pct": 0.0}]})
    get_db().execute("INSERT INTO daily_snapshots(day, taken_at, data) VALUES(?,?,?)",
                     ("2026-12-26", "2026-12-26T20:00:00+00:00", old))
    snap = (await history.take(lambda: datetime(2026, 12, 27, 12, tzinfo=UTC)))[2]
    saved = {p["symbol"]: p for p in snap["prices"]}
    assert day_change(saved["^VIX"]) == -5.48 and day_change(saved["GC=F"]) == 0.91
    assert "change_pct" not in saved["CL=F"] and saved["CL=F"]["change_source"] == "withheld"
    assert get_db().one("SELECT data FROM daily_snapshots WHERE day='2026-12-26'")["data"] == old
