import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { ts } from "@/lib/format";

/* eslint-disable @typescript-eslint/no-explicit-any */
const env: Record<string, unknown> = {};
vi.mock("@/lib/hooks", () => ({
  useEnv: (path: string | null) => {
    const key = Object.keys(env).find((k) => path?.includes(k));
    const data = key ? env[key] : undefined;
    return { data, isLoading: false, isError: !!path && !data, error: new Error("HTTP 429"), refetch: () => {} };
  },
}));
vi.mock("@tanstack/react-query", () => ({
  useQueryClient: () => ({ invalidateQueries: () => {} }),
  useMutation: () => ({ mutate: () => {} }),
  useQuery: ({ queryKey }: { queryKey: string[] }) => ({ data: queryKey[0] === "ports" ? [{ id: 1, name: "T", base_currency: "EUR" }] : undefined, isLoading: false }),
}));
vi.mock("@/components/charts/EChart", () => ({ EChart: () => null, AX: {}, TOOLTIP: {}, PALETTE: [] }));
import Security from "./Security";
import Etf from "./Etf";
import Valuation from "./Valuation";
import Portfolio from "./Portfolio";

const PRICED = 1797109200, SAVED = 1797195600; // 12 and 13 December 2026, 21:00 UTC
const wrap = (data: unknown) => ({ data, errors: [], provenance: { source: "Yahoo Finance", source_id: "yahoo", fetched_at: "2026-12-13T21:00:00Z", as_of: "2026-12-12T21:00:00Z", timeliness: "delayed", status: "stale", cached: true } as any });
const props = { panel: { i: "p", type: "x", x: 0, y: 0, w: 1, h: 1, config: { symbol: "AAPL" } } } as any;
const profile = (over = {}) => ({
  symbol: "AAPL", name: "Apple Inc.", currency: "USD", financial_currency: "USD", exchange: "NasdaqGS", price: 300, change_pct: 1, market_time: PRICED, market_state: "CLOSED",
  stats: { shares_outstanding: 10 }, valuation: {}, latest_annual: {}, fundamentals_ttm: {}, dividends: {}, ownership: { top_institutions: [], insiders: [] },
  analysts: { distribution: {}, earnings_trend: [] }, earnings: { next_dates: [], history: [] }, officers: [], fx: { rate: 1, per_share: 1 }, ...over,
});
const P = "2026-09-30";
const financials = { currency: "USD", periods: [P], ratios: { [P]: { revenue: 1000, net_debt: 100, operating_margin: 30, shares_diluted: 10 } }, line_sources: {}, statements: { income: { TotalRevenue: { [P]: 1000 }, EBIT: { [P]: 300 } }, balance: {}, cashflow: {} } };

afterEach(() => { cleanup(); for (const k of Object.keys(env)) delete env[k]; });

describe("A page saved earlier, while Yahoo refuses everything", () => {
  it("gives the date of its price and the date of the copy", () => {
    env["/profile"] = wrap(profile({ figures_as_of: SAVED }));
    render(<Security {...props} />);
    const line = screen.getByRole("status").textContent;
    expect(line).toContain(`Price of ${ts(PRICED)}`);
    expect(line).toContain(`copy saved on ${ts(SAVED)}`);
  });

  it("says nothing when the page has just been read", () => {
    env["/profile"] = wrap(profile());
    render(<Security {...props} />);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("gives the date of the price in the valuation too", () => {
    env["/profile"] = wrap(profile({ figures_as_of: SAVED }));
    env["/financials"] = wrap(financials);
    render(<Valuation {...props} />);
    expect(screen.getByText(`of ${ts(PRICED)}`, { exact: false })).toBeTruthy();
  });

  it("gives them on a fund page", () => {
    env["/api/etf/universe"] = wrap([]);
    env["/api/etf/"] = wrap({ symbol: "SPY", name: "SPDR", currency: "USD", price: 600, change_pct: 1, market_time: PRICED, figures_as_of: SAVED, holdings: [], sectors: [], top10_pct: null, asset_mix: {}, asset_allocation: {}, allocation: {}, performance: {}, trailing_returns: {}, risk: {}, price_performance: {} });
    render(<Etf {...{ panel: { ...props.panel, config: { symbol: "SPY" } } }} />);
    expect(screen.getByRole("status").textContent).toContain(`Price of ${ts(PRICED)}`);
  });
});

describe("A portfolio without any price", () => {
  it("shows a dash, never zero", () => {
    env["/valuation"] = wrap({
      summary: { base_currency: "EUR", market_value: null, cost: null, unrealized: null, unrealized_pct: null, realized: 0, dividends: 0, total_pnl: null, day_pnl: null, cash: 0, cash_tracked: false, n_positions: 1, hhi: null, top_weight: null },
      positions: [{ symbol: "AAPL", name: "AAPL", quantity: 10, avg_cost: 300, price: null, change_pct: null, market_value_base: null, weight: null, unrealized_base: null, unrealized_pct: null, realized: 0, dividends: 0, asset_class: "Other", quote_currency: null, open: true }],
      allocation: { asset_class: [], sector: [], country: [], currency: [] },
    });
    render(<Portfolio {...props} />);
    const box = (label: string) => screen.getByText(label).parentElement!.textContent!.replace(label, "");
    expect([box("Value (EUR)"), box("Day P&L"), box("Total P&L")]).toEqual(["—", "—", "—"]);
    expect(box("Unrealised")).not.toMatch(/\d/);
    expect(screen.getAllByText("AAPL")[0].closest("tr")!.textContent).not.toContain("%");
  });
});
