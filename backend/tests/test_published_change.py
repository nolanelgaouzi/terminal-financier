"""Currencies and commodities, when Yahoo refuses its quotes: the day change shown is the one Yahoo publishes in the
price history, and only if it belongs to the session of the price shown. In doubt there is none."""
from datetime import datetime, timezone

import pytest

from app.core.context import get_cache
from app.providers import yahoo
from app.services import alerts, history, insights, market
from app.services import portfolio as svc
from tests.test_futures_contract import BEFORE, answering, calm, chart, refused, ts  # noqa: F401 (refused: fixture)

UTC = timezone.utc
# USD/CNY, real figures: Yahoo publishes +0.03%, its closes would give -0.51%
CLOSES = {"2026-12-22": 6.7052, "2026-12-23": 6.7052, "2026-12-24": 6.7052, "2026-12-25": 6.6713}


def cny(price=6.6713, change=0.03, before=0, **more):
    return chart("USDCNY=X", CLOSES, price, "2026-12-25", change, typ="CURRENCY", before=before) | {
        "utc_offset": 0, "session": [ts("2026-12-25", 0, 0), ts("2026-12-25", 23, 59)]} | more


def ng(**more):
    return chart(*BEFORE) | more


async def quote(symbol):
    return (await market.get_quotes([symbol]))[0][symbol]


async def row_of(group, symbol):
    return next(r for r in (await market.monitor(group))["data"] if r["symbol"] == symbol)


# --------------------------------------------------------------------------------------------- the rule itself
@pytest.mark.parametrize("symbol, h, group, change", [("USDCNY=X", cny(), "fx", 0.03),
                                                      ("NG=F", ng(), "commodities", -1.76)])
async def test_the_change_yahoo_publishes_is_shown_and_the_rest_follows_from_it(refused, symbol, h, group, change):
    refused[symbol] = h
    for r in (await quote(symbol), await row_of(group, symbol)):
        assert (r["price"], r["change_pct"], r["change_source"]) == (h["price"], change, "yahoo")
        start = r["price"] - r["change"]
        assert (r["price"] / start - 1) * 100 == pytest.approx(change)
    assert (await quote(symbol))["previous_close"] == pytest.approx(start)


DAY = 86400
S0, S1 = ts("2026-12-24", 5, 0), ts("2026-12-25", 4, 59)
DOUBTS = {
    "yahoo_already_in_the_next_session": {"session": [S0 + 3 * DAY, S1 + 3 * DAY], "change_pct": 0.032, "price": 3.126},
    "price_later_than_the_session": {"session": [S0 - DAY, S1 - DAY]},
    "one_minute_too_early": {"session": [ts("2026-12-24") + 60, S1]},
    "one_minute_too_late": {"session": [S0, ts("2026-12-24") - 60]},
    "no_change": {"change_pct": None},
    "impossible_change": {"change_pct": -100.0},
    "not_a_number": {"change_pct": float("nan")},
    "session_not_given": {"session": None},
    "price_without_time": {"market_time": None},
    "price_taken_from_the_last_close": {"price": None},
}


@pytest.mark.parametrize("doubt", DOUBTS)
@pytest.mark.parametrize("symbol, h, group", [("USDCNY=X", chart("USDCNY=X", *BEFORE[1:], typ="CURRENCY"), "fx"),
                                              ("NG=F", ng(), "commodities")])
async def test_in_doubt_the_change_stays_empty_and_is_not_computed_from_the_closes(refused, symbol, h, group, doubt):
    refused[symbol] = h | DOUBTS[doubt]
    q, row = await quote(symbol), await row_of(group, symbol)
    assert q["price"] and q["price"] == row["price"]
    assert (q["previous_close"], q["change"], q["change_pct"]) == (None, None, None)
    assert (row["change"], row["change_pct"]) == (None, None)
    assert q["change_source"] == row["change_source"] == "yahoo", "the screen then says why the cell is empty"


@pytest.mark.parametrize("edge", [0, 1])
async def test_the_first_and_the_last_minute_belong_to_the_session(refused, edge):
    h = ng()
    refused["NG=F"] = h | {"market_time": h["session"][edge]}
    assert (await quote("NG=F"))["change_pct"] == -1.76


async def test_a_copy_saved_before_this_rule_has_no_change(refused):
    refused["NG=F"] = {k: v for k, v in ng().items() if k != "session"}
    assert (await quote("NG=F"))["change_pct"] is None


@pytest.mark.parametrize("symbol, typ", [("AAPL", "EQUITY"), ("SPY", "ETF"), ("^VIX", "INDEX"), ("DX-Y.NYB", "INDEX"),
                                         ("BTC-USD", "CRYPTOCURRENCY")])
async def test_the_others_keep_the_change_computed_from_the_closes(refused, symbol, typ):
    """The VIX, real figures: Yahoo publishes 0.00% because it has already moved on to the next session."""
    refused[symbol] = chart(symbol, {"2026-12-22": 16.2, "2026-12-23": 15.68, "2026-12-24": 14.82}, 14.82, "2026-12-24",
                            0.0, typ=typ)
    q, row = await quote(symbol), (await market.build_rows([(symbol, {})]))[0][0]
    for r in (q, row):
        assert r["change_pct"] == pytest.approx(-5.4847, abs=1e-3) and r["change"] == pytest.approx(-0.86)
        assert r.get("change_source") is None
    assert q["previous_close"] == 15.68


async def test_an_index_future_is_not_a_commodity(refused):
    """It keeps the check of its closes: here they agree with Yahoo's figure, whatever the session."""
    refused["ES=F"] = chart("ES=F", {"2026-12-23": 7000.0, "2026-12-24": 7070.0}, 7070.0, "2026-12-24", 1.0, session=1)
    q = await quote("ES=F")
    assert (q["previous_close"], q.get("change_source")) == (7000.0, None) and q["change_pct"] == pytest.approx(1.0)


async def test_live_quotes_are_left_as_they_are(refused, monkeypatch):
    answering(monkeypatch)
    refused["USDCNY=X"] = cny()
    row = await row_of("fx", "USDCNY=X")
    assert (row["price"], row["change"], row["change_pct"], row["change_source"]) == (5.0, 0.1, 2.0, None)


async def test_a_live_quote_without_change_does_not_borrow_one_for_a_currency(refused, monkeypatch):
    answering(monkeypatch, USDCNY_X={"regularMarketPrice": 6.6713, "regularMarketChange": None,
                                     "regularMarketChangePercent": None})
    refused["USDCNY=X"] = cny()
    row = await row_of("fx", "USDCNY=X")
    assert (row["price"], row["change"], row["change_pct"]) == (6.6713, None, None)


# --------------------------------------------------------------------------------------------- everywhere else
def pair(ccy, price, change, **more):
    return chart(f"USD{ccy}=X", {"2026-12-23": price * 1.05, "2026-12-24": price}, price, "2026-12-24", change,
                 typ="CURRENCY") | more


async def test_the_matrix_of_currencies_leaves_the_doubtful_ones_empty(refused):
    refused |= {"USDEUR=X": pair("EUR", 0.93, 0.5), "USDGBP=X": pair("GBP", 0.78, -0.2),
                "USDCNY=X": pair("CNY", 6.68, 0.17, session=None)}
    d = (await market.fx_matrix())["data"]
    assert d["change_pct"]["USD"]["EUR"] == pytest.approx(0.5)
    assert d["change_pct"]["GBP"]["EUR"] == pytest.approx((1.005 / 0.998 - 1) * 100)
    assert d["matrix"]["EUR"]["CNY"] == pytest.approx(6.68 / 0.93)
    for c in ("USD", "EUR", "GBP"):
        assert d["change_pct"][c]["CNY"] is None and d["change_pct"][c][c] == 0
        assert d["change_pct"]["CNY"][c] is None
    assert d["change_source"] == "yahoo"


async def test_the_matrix_of_live_quotes_says_nothing_of_the_kind(refused, monkeypatch):
    answering(monkeypatch)
    d = (await market.fx_matrix())["data"]
    assert d["change_pct"]["USD"]["EUR"] == pytest.approx(2.0) and d["change_source"] is None


async def test_a_calm_currency_is_no_longer_an_unusual_move(refused):
    calm(refused)
    refused["USDCNY=X"] = cny(before=300)
    data = (await insights.briefing())["data"]
    assert next(r for r in data["sections"]["fx"] if r["symbol"] == "USDCNY=X")["change_pct"] == 0.03
    assert data["unusual"] == []


async def test_a_real_move_of_a_currency_still_is(refused):
    calm(refused)
    refused["USDCNY=X"] = cny(change=-3.0, before=300)
    unusual = (await insights.briefing())["data"]["unusual"]
    assert [(u["symbol"], u["change_pct"]) for u in unusual] == [("USDCNY=X", -3.0)]


async def test_the_briefing_says_whose_change_it_is(refused):
    calm(refused)
    texts = [s["text"] for s in (await insights.briefing())["data"]["statements"]]
    gold, index = (next(t for t in texts if t.startswith(n) and "latest session" in t) for n in ("Gold: ", "S&P 500: "))
    assert "+0.10% in the latest session (change published by Yahoo)" in gold
    assert "published by Yahoo" not in index


async def test_the_briefing_says_that_the_year_of_a_commodity_mixes_contracts(refused):
    calm(refused)
    closes = {"2026-12-23": 100.1, "2026-12-24": 100.2}
    for symbol, typ in (("GC=F", "FUTURE"), ("^GSPC", "INDEX")):  # long enough to reach the first of January
        refused[symbol] = chart(symbol, closes, 100.2, "2026-12-24", 0.0999, typ=typ, before=400)
    texts = [s["text"] for s in (await insights.briefing())["data"]["statements"] if "YTD" in s["text"]]
    gold, index = (next(t for t in texts if t.startswith(n)) for n in ("Gold: ", "S&P 500: "))
    assert gold.endswith("% YTD across successive contracts.") and index.endswith("% YTD.")


@pytest.mark.parametrize("symbol, h, text", [("USDCNY=X", cny(before=300), "+0.03%"), ("NG=F", ng(), "-1.76%")])
async def test_the_signals_give_the_same_change_as_the_tables(refused, symbol, h, text):
    refused[symbol] = h
    said = [s["text"] for s in (await insights.security(symbol))["data"]["statements"] if "latest session" in s["text"]]
    assert len(said) == 1 and f"{text} in the latest session (change published by Yahoo)" in said[0]
    refused[symbol] = h | {"session": None}
    get_cache().invalidate()
    assert not [s for s in (await insights.security(symbol))["data"]["statements"] if "latest session" in s["text"]]


async def test_an_alert_uses_it_and_says_so(refused):
    refused["NG=F"], refused["USDCNY=X"] = ng(), cny()
    alerts.create_alert("change_below", "NG=F", {"pct": -1.5}, None, False)
    alerts.create_alert("change_below", "USDCNY=X", {"pct": -0.4}, None, False)
    assert await alerts.evaluate_all() == 1
    assert "-1.76% (published by Yahoo) today" in alerts.events()[0]["message"]


async def test_a_snapshot_records_it_with_its_origin(refused, monkeypatch):
    """Yahoo gives its quotes but leaves one currency out."""
    calm(refused)
    refused["USDCNY=X"] = cny(before=300)
    answering(monkeypatch, "USDCNY=X")
    snap = (await history.take(lambda: datetime(2026, 12, 25, 23, tzinfo=UTC)))[2]
    saved = {p["symbol"]: p for p in snap["prices"]}
    assert (saved["USDCNY=X"]["change_pct"], saved["USDCNY=X"]["change_source"]) == (0.03, "yahoo")
    assert "change_source" not in saved["EURUSD=X"]


async def test_the_day_result_of_a_portfolio_follows_from_it(refused):
    pid = svc.create_portfolio("T", "USD")["id"]
    svc.add_transactions(pid, [dict(date="2026-01-05", symbol="NG=F", type="BUY", quantity=10, price=3, fees=0,
                                    currency="USD")])
    refused["NG=F"] = ng()
    data = (await svc.valuation(pid))["data"]
    assert data["summary"]["day_pnl"] == pytest.approx(31.25 - 31.25 / (1 - 0.0176))
    assert data["positions"][0]["change_source"] == "yahoo"


async def test_the_page_of_a_commodity_gives_its_origin(refused):
    from app.services import equity

    refused["NG=F"] = ng()
    data = (await equity.profile("NG=F"))["data"]
    assert (data["change_pct"], data["change_source"]) == (-1.76, "yahoo")


# --------------------------------------------------------------------------------------------- what is read and said
@pytest.mark.parametrize("meta, session", [
    ({"currentTradingPeriod": {"regular": {"start": 100, "end": 200, "gmtoffset": 0}}}, [100, 200]),
    ({"currentTradingPeriod": {"regular": {"start": 100}}}, None), ({"currentTradingPeriod": None}, None), ({}, None)])
def test_the_history_carries_the_session_of_the_day_change(meta, session):
    assert yahoo.parse_chart({"meta": meta, "timestamp": [], "indicators": {"quote": [{}]}})["session"] == session


async def test_the_notes_say_it(refused):
    refused["USDCNY=X"], refused["NG=F"] = cny(), ng()
    fx, cm = [(await market.monitor(g))["provenance"]["note"] for g in ("fx", "commodities")]
    for note in (fx, cm):
        assert "The day change of currencies and commodities is the one Yahoo publishes" in note
        assert "missing for a future" not in note
    assert "1W, 1M, YTD and 1Y mix successive contracts" in cm and "successive contracts" not in fx
