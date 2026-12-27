import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";

/* eslint-disable @typescript-eslint/no-explicit-any */
const env: Record<string, unknown> = {};
const answer = (path: string | null) => {
  const key = Object.keys(env).find((k) => path?.includes(k));
  const data = key ? env[key] : undefined;
  return { data, isLoading: false, isError: !!path && !data, error: new Error("HTTP 429"), refetch: () => {} };
};
vi.mock("@/lib/hooks", () => ({ useEnv: (p: string | null) => answer(p), useApi: (p: string | null) => answer(p) }));
vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ invalidateQueries: () => {} }),
  useMutation: () => ({ mutate: () => {} }),
  useQuery: ({ queryKey }: { queryKey: string[] }) => ({
    data: queryKey[0] === "ports" ? [{ id: 1, name: "T", base_currency: "EUR" }] : queryKey[0] === "watchlist" ? ["USDCNY=X", "AAPL"] : undefined, isLoading: false,
  }),
}));
vi.mock("@/components/charts/EChart", () => ({ EChart: () => null, AX: {}, TOOLTIP: {}, PALETTE: [] }));
import Monitor from "./Monitor";
import Commodities from "./Commodities";
import Fx from "./Fx";
import Briefing from "./Briefing";
import Watchlist from "./Watchlist";
import Portfolio from "./Portfolio";
import Security from "./Security";
import History from "./History";
import { TickerTape } from "@/components/shell/TickerTape";

const wrap = (data: unknown) => ({ data, errors: [], provenance: { source: "Yahoo price history", source_id: "yahoo", fetched_at: "2026-12-24T19:00:00Z", timeliness: "unspecified", status: "ok" } });
const props = (config = {}) => ({ panel: { i: "p", type: "x", x: 0, y: 0, w: 1, h: 1, config } }) as any;
const row = (symbol: string, name: string, more = {}) => ({ symbol, name, price: 5, change: 0.05, change_pct: 1, perf: {}, spark: [], market_time: 1798137840, price_source: "history", ...more });
const YAHOO = { change_source: "yahoo" };
const EMPTY = { ...YAHOO, change: null, change_pct: null };
const WITHHELD = { change_source: "withheld", change: null, change_pct: null, price_source: null }; // Yahoo answers, but for another session
const NOTE = /Day change of currencies and commodities: published by Yahoo, empty when it does not match the price shown/;
const PUBLISHED = /published by Yahoo in its price history/, NONE = /no day change that matches this price/;
const GAP = /^Empty day change: no sure previous close for this price \(other session or other contract\)$/;
const WHY = /this price is not from the session Yahoo now describes, and no earlier close is certain \(for a commodity: of the same contract\)/;
const profile = (symbol: string, more = {}) => ({
  symbol, name: symbol, currency: "USD", financial_currency: "USD", price: 3.1, change_pct: -1.76, market_time: 1798137840,
  stats: {}, valuation: {}, latest_annual: {}, fundamentals_ttm: {}, dividends: {}, ownership: { top_institutions: [], insiders: [] },
  analysts: { distribution: {}, earnings_trend: [] }, earnings: { next_dates: [], history: [] }, officers: [], fx: { rate: 1, per_share: 1 }, ...more,
});
const brief = (fx: object[]) => ({ generated_at: "2026-12-24T19:00:00Z", statements: [], unusual: [], disclaimer: "", sections: { indices: [row("^GSPC", "S&P 500")], fx } });
const position = (symbol: string, more = {}) => ({ symbol, name: symbol, open: true, price: 5, quote_currency: "USD", change_pct: 1, ...more });
const valuation = (positions: object[]) => ({ positions, allocation: {}, summary: { base_currency: "EUR", market_value: 1 } });

afterEach(() => { cleanup(); for (const k of Object.keys(env)) delete env[k]; });

describe("A day change published by Yahoo is said to be so", () => {
  const cases: [string, any, any, string, (r: object[]) => unknown][] = [
    ["the FX table", Monitor, props({ group: "fx" }), "/monitor/fx", (r) => r],
    ["the commodities table", Monitor, props({ group: "commodities" }), "/monitor/commodities", (r) => r],
    ["the commodities panel", Commodities, props(), "/monitor/commodities", (r) => r],
    ["the watchlist", Watchlist, props(), "/api/market/quotes", (r) => r],
    ["the briefing", Briefing, props(), "/api/briefing", (r) => brief(r)],
    ["the portfolio", Portfolio, props({ tab: "positions" }), "/valuation", (r) => valuation(r)],
  ];
  it.each(cases)("in %s", (_, Panel, p, path, body) => {
    env[path] = wrap(body([{ ...row("USDCNY=X", "USD/CNY", YAHOO), ...position("USDCNY=X", YAHOO), name: "USD/CNY" }]));
    render(<Panel {...p} />);
    expect(screen.getByText(NOTE)).toBeTruthy();
  });

  it.each(cases)("even when every one is empty, in %s", (_, Panel, p, path, body) => {
    env[path] = wrap(body([{ ...row("USDCNY=X", "USD/CNY", EMPTY), ...position("USDCNY=X", EMPTY), name: "USD/CNY" }]));
    render(<Panel {...p} />);
    expect(screen.getByText(NOTE)).toBeTruthy();
  });

  it.each(cases)("and an empty one says why when Yahoo answers normally, in %s", (_, Panel, p, path, body) => {
    env[path] = wrap(body([{ ...row("GC=F", "Gold", WITHHELD), ...position("GC=F", WITHHELD), name: "Gold" }]));
    render(<Panel {...p} />);
    expect(screen.getByText(GAP)).toBeTruthy();
    expect(screen.queryByText(NOTE)).toBeNull();
  });

  it.each(cases)("and nothing is said of the other ones, in %s", (_, Panel, p, path, body) => {
    env[path] = wrap(body([{ ...row("AAPL", "Apple"), ...position("AAPL"), name: "Apple" }]));
    render(<Panel {...p} />);
    expect(screen.queryByText(NOTE)).toBeNull();
    expect(screen.queryByText(GAP)).toBeNull();
  });

  it("with both reasons when both are on screen", () => {
    env["/monitor/fx"] = wrap([row("USDCNY=X", "USD/CNY", YAHOO), row("EURUSD=X", "EUR/USD", WITHHELD)]);
    render(<Monitor {...props({ group: "fx" })} />);
    expect(screen.getByText(NOTE)).toBeTruthy();
    expect(screen.getByText(GAP)).toBeTruthy();
  });

  it("on the page of a commodity without a sure change", () => {
    env["/profile"] = wrap(profile("GC=F", WITHHELD));
    render(<Security {...props({ symbol: "GC=F" })} />);
    expect(screen.getByText(GAP)).toBeTruthy();
    expect(screen.getAllByTitle(WHY).some((x) => x.textContent === "—")).toBe(true);
  });

  it("on the page of a commodity, not on that of a share", () => {
    env["/profile"] = wrap(profile("NG=F", YAHOO));
    render(<Security {...props({ symbol: "NG=F" })} />);
    expect(screen.getByText(NOTE)).toBeTruthy();
    cleanup();
    env["/profile"] = wrap(profile("AAPL"));
    render(<Security {...props({ symbol: "AAPL" })} />);
    expect(screen.queryByText(NOTE)).toBeNull();
  });

  it("on the cell itself, which also says why it is empty", () => {
    env["/monitor/fx"] = wrap([row("USDCNY=X", "USD/CNY", YAHOO), row("EURUSD=X", "EUR/USD", EMPTY), row("USDINR=X", "USD/INR", WITHHELD), row("DX-Y.NYB", "Dollar Index")]);
    render(<Monitor {...props({ group: "fx" })} />);
    const cell = (name: string) => within(screen.getByText(name).closest("tr")!).getAllByRole("cell")[3];
    expect(cell("USD/CNY").textContent).toBe("+1.00%");
    expect(within(cell("USD/CNY")).getByTitle(PUBLISHED)).toBeTruthy();
    expect(cell("EUR/USD").textContent).toBe("—");
    expect(within(cell("EUR/USD")).getByTitle(NONE)).toBeTruthy();
    expect(cell("USD/INR").textContent).toBe("—");
    expect(within(cell("USD/INR")).getByTitle(WHY)).toBeTruthy();
    expect(cell("Dollar Index").querySelector("[title]")).toBeNull();
  });

  it("in the ticker tape", () => {
    env["/monitor/fx"] = wrap([row("USDCNY=X", "USD/CNY", YAHOO)]);
    env["/monitor/commodities"] = wrap([row("GC=F", "Gold", WITHHELD)]);
    env["/monitor/crypto"] = wrap([row("BTC-USD", "Bitcoin")]);
    render(<TickerTape />);
    expect(screen.getAllByTitle(PUBLISHED).every((x) => x.textContent!.includes("USD/CNY"))).toBe(true);
    expect(screen.getAllByTitle(WHY).every((x) => x.textContent!.includes("Gold"))).toBe(true);
    expect(screen.getAllByTitle(/Bitcoin/)[0].title).not.toMatch(PUBLISHED);
  });

  it("in a saved snapshot", () => {
    const snap = { day: "2026-12-24", taken_at: "2026-12-24T20:00:00Z", missing: [], headline: null, statements: [], key: ["USDCNY=X", "GC=F", "^GSPC"], unusual: [], macro: {}, events: [], news: [],
      prices: [row("USDCNY=X", "USD/CNY", YAHOO), row("GC=F", "Gold", { ...WITHHELD, change_pct: undefined }), row("^GSPC", "S&P 500")] };
    env["/since"] = wrap({});
    env["/api/history/2026-12-24"] = snap;
    env["/api/history"] = { days: [{ day: "2026-12-24", state: "saved" }], problem: null, next_try: null };
    render(<History {...props()} />);
    const cell = (name: string) => within(screen.getByText(name).closest("tr")!).getAllByRole("cell")[1];
    expect(cell("USD/CNY").title).toMatch(PUBLISHED);
    expect(cell("Gold").title).toMatch(WHY);
    expect(cell("S&P 500").title).toBe("");
  });
});

describe("The matrix of currencies", () => {
  const matrix = (more = {}) => wrap({ currencies: ["USD", "EUR", "CNY"], matrix: { USD: { USD: 1, EUR: 0.9, CNY: 6.7 }, EUR: { USD: 1.1, EUR: 1, CNY: 7.4 }, CNY: { USD: 0.15, EUR: 0.13, CNY: 1 } },
    change_pct: { USD: { USD: 0, EUR: 0.5, CNY: null }, EUR: { USD: -0.5, EUR: 0, CNY: null }, CNY: { USD: null, EUR: null, CNY: 0 } }, ...more });
  it("leaves an unknown change empty and says where the others come from", () => {
    env["/fx/matrix"] = matrix(YAHOO);
    render(<Fx {...props()} />);
    fireEvent.click(screen.getByText("1D %"));
    expect(within(screen.getAllByRole("row")[1]).getAllByRole("cell").map((c) => c.textContent)).toEqual(["USD", "—", "+0.50%", "—"]);
    expect(screen.getByText(NOTE)).toBeTruthy();
  });
  it("says why one is empty with live quotes", () => {
    env["/fx/matrix"] = matrix({ change_source: "withheld" });
    render(<Fx {...props()} />);
    expect(screen.getByText(GAP)).toBeTruthy();
    expect(screen.queryByText(NOTE)).toBeNull();
  });
  it("says nothing of the kind with live quotes", () => {
    env["/fx/matrix"] = matrix();
    render(<Fx {...props()} />);
    expect(screen.queryByText(NOTE)).toBeNull();
  });
});

describe("The changes of a commodity over a period", () => {
  it.each([["the market monitor", Monitor, props({ group: "commodities" }), /1W, 1M, YTD and 1Y mix successive contracts/],
    ["the commodities panel", Commodities, props(), /1M, YTD and 1Y mix successive contracts/]] as [string, any, any, RegExp][])("are said to mix several contracts in %s", (_, Panel, p, text) => {
    env["/monitor/commodities"] = wrap([row("GC=F", "Gold")]);
    render(<Panel {...p} />);
    expect(screen.getByText(text)).toBeTruthy();
  });

  it("and the FX table does not say it", () => {
    env["/monitor/fx"] = wrap([row("EURUSD=X", "EUR/USD")]);
    render(<Monitor {...props({ group: "fx" })} />);
    expect(screen.queryByText(/successive contracts/)).toBeNull();
  });
});
