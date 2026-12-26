"""Yahoo refuses everything: a page saved earlier says how old its price is, and what is unknown is never zero."""
import time
from datetime import datetime, timezone

import httpx
import pytest

from app.core.context import get_cache
from app.core.http import HttpClient, OfflineError, UpstreamError
from app.services import market
from app.services import portfolio as svc

DAYS = 9 * 86400


def ts(day: str, hour: int = 21) -> int:
    return int(datetime.fromisoformat(f"{day}T{hour:02}:00:00").replace(tzinfo=timezone.utc).timestamp())


def history(symbol="AAPL", at=ts("2026-12-21"), typ="EQUITY"):
    return {"symbol": symbol, "name": symbol, "currency": "USD", "exchange": "NasdaqGS", "utc_offset": -5 * 3600,
            "instrument_type": typ, "price": 342.01, "market_time": at,
            "bars": [{"t": ts(d, 15), "o": c, "h": c, "l": c, "c": c, "v": 1, "a": c}
                     for d, c in {"2026-12-18": 337.76, "2026-12-21": 342.01}.items()], "dividends": []}


def page(price=300.0, at=ts("2026-12-12")):
    return {"price": {"symbol": "AAPL", "longName": "Apple Inc.", "quoteType": "EQUITY", "currency": "USD",
                      "regularMarketPrice": {"raw": price}, "regularMarketChange": {"raw": 1.0}, "marketState": "REGULAR",
                      "regularMarketChangePercent": {"raw": 0.01}, "regularMarketTime": at},
            "assetProfile": {"longBusinessSummary": "Phones."}, "summaryDetail": {"beta": {"raw": 1.1}}}


def saved(key, value):
    """In the cache since nine days."""
    get_cache().put(key, value)
    get_cache()._mem[key] = (value, time.time() - DAYS)


@pytest.fixture
async def web(monkeypatch):
    """The terminal while Yahoo answers HTTP 429 to every request."""
    async def request(self, method, url, provider, **_):
        if provider == "yahoo":
            raise UpstreamError(provider, "HTTP 429 for query1.finance.yahoo.com", 429)
        raise OfflineError(provider, "offline")

    monkeypatch.setattr(HttpClient, "request", request)
    from app.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


# ------------------------------------------------------------------------------------------------- company page
async def test_a_company_page_saved_earlier_takes_the_more_recent_price_of_the_history(web):
    saved("yqs:AAPL", page())
    get_cache().put("yqh:AAPL", history())
    env = (await web.get("/api/equity/AAPL/profile")).json()
    d, p = env["data"], env["provenance"]
    assert (d["price"], d["market_time"], d["price_source"]) == (342.01, ts("2026-12-21"), "history")
    assert d["change_pct"] == pytest.approx(1.2583, abs=1e-4) and d["market_state"] is None
    assert d["description"] == "Phones." and "partial" not in d
    assert d["figures_as_of"] == pytest.approx(time.time() - DAYS, abs=5)
    assert (p["status"], p["timeliness"], p["delay_minutes"]) == ("stale", "unspecified", None)
    assert "price history" in p["note"] and p["as_of"].startswith("2026-12-21T21:00")


async def test_a_company_page_saved_earlier_says_so_when_there_is_no_newer_price(web):
    saved("yqs:AAPL", page())
    env = (await web.get("/api/equity/AAPL/profile")).json()
    d, p = env["data"], env["provenance"]
    assert (d["price"], d["market_time"]) == (300.0, ts("2026-12-12")) and d.get("price_source") is None
    assert d["figures_as_of"] == pytest.approx(time.time() - DAYS, abs=5)
    assert p["status"] == "stale" and p["as_of"].startswith("2026-12-12T21:00")


async def test_a_price_older_than_the_saved_one_does_not_replace_it(web):
    saved("yqs:AAPL", page(345.0, ts("2026-12-22")))
    get_cache().put("yqh:AAPL", history())
    env = (await web.get("/api/equity/AAPL/profile")).json()
    assert env["data"]["price"] == 345.0 and env["provenance"]["timeliness"] == "delayed"


async def test_a_page_just_read_has_nothing_to_say(web):
    get_cache().put("yqs:AAPL", page())
    d = (await web.get("/api/equity/AAPL/profile")).json()["data"]
    assert d["price"] == 300.0 and "figures_as_of" not in d


async def test_a_fund_page_saved_earlier_says_so_too(web):
    saved("yetf:SPY", page())
    d = (await web.get("/api/etf/SPY")).json()["data"]
    assert (d["price"], d["market_time"]) == (300.0, ts("2026-12-12")) and d["figures_as_of"]
    get_cache().put("yqh:SPY", history("SPY", typ="ETF"))
    env = (await web.get("/api/etf/SPY")).json()
    assert (env["data"]["price"], env["data"]["market_time"]) == (342.01, ts("2026-12-21"))
    assert env["provenance"]["status"] == "stale"


# ------------------------------------------------------------------------------------------------- market tables
async def test_a_table_built_from_an_old_history_says_so(web):
    saved("yc:^GSPC:2y:1d", history("^GSPC", typ="INDEX"))
    env = await market.monitor("indices")
    row = next(r for r in env["data"] if r["symbol"] == "^GSPC")
    assert (row["price"], row["market_time"], row["price_source"]) == (342.01, ts("2026-12-21"), "history")
    p = env["provenance"]
    assert p["source"] == "Yahoo price history" and p["timeliness"] == "unspecified"
    assert datetime.fromisoformat(p["fetched_at"]).timestamp() == pytest.approx(time.time() - DAYS, abs=5)


# ------------------------------------------------------------------------------------------------- portfolio
def own(*symbols):
    pid = svc.create_portfolio("T", "USD")["id"]
    svc.add_transactions(pid, [dict(date="2026-01-05", symbol=s, type="BUY", quantity=10, price=300, fees=0,
                                    currency="USD") for s in symbols])
    return pid


async def test_a_portfolio_without_any_price_has_no_value_rather_than_zero(web):
    env = (await web.get(f"/api/portfolios/{own('AAPL', 'MSFT')}/valuation")).json()
    s, pos = env["data"]["summary"], env["data"]["positions"]
    unknown = ("market_value", "unrealized", "unrealized_pct", "total_pnl", "day_pnl", "top_weight", "hhi")
    assert {k: s[k] for k in unknown} == dict.fromkeys(unknown)
    assert {(p["quantity"], p["avg_cost"], p["price"], p["market_value_base"], p["weight"]) for p in pos} == {
        (10, 300, None, None, None)}
    assert (s["realized"], s["n_positions"]) == (0, 2), "what comes from the transactions stays"
    assert env["provenance"]["status"] == "partial" and "AAPL: no live price" in " ".join(env["errors"])


async def test_a_portfolio_with_one_price_keeps_its_value(web):
    get_cache().put("yqh:AAPL", history())
    env = (await web.get(f"/api/portfolios/{own('AAPL', 'MSFT')}/valuation")).json()
    weights = {p["symbol"]: p["weight"] for p in env["data"]["positions"]}
    assert env["data"]["summary"]["market_value"] == pytest.approx(3420.1) and weights == {"AAPL": 100.0, "MSFT": None}


async def test_an_empty_portfolio_is_worth_zero(web):
    s = (await web.get(f"/api/portfolios/{own()}/valuation")).json()["data"]["summary"]
    assert (s["market_value"], s["n_positions"]) == (0, 0)
