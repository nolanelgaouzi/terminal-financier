import type { Provenance } from "@/lib/types";
import { ago, isNum, ts } from "@/lib/format";

const TL: Record<string, string> = {
  realtime: "REAL-TIME", delayed: "DELAYED", unspecified: "DELAY NOT STATED", eod: "END OF DAY", historical: "HISTORICAL", reference: "REFERENCE",
};

/** Visible line under a panel whose prices were rebuilt from Yahoo's price history. */
export function PriceHistoryNote({ p }: { p?: Provenance }) {
  if (p?.timeliness !== "unspecified") return null;
  return <div className="px-2 text-2xs text-warn border-t border-line" title={p.note ?? ""}>Prices from Yahoo's price history (live quotes refused) · delay not stated by Yahoo</div>;
}

interface Changed { change_pct?: unknown; change_source?: string | null }

const NO_SURE_CHANGE = "Empty day change: this price is not from the session Yahoo now describes, and no earlier close is certain (for a commodity: of the same contract)";

/** Where the day change comes from while live quotes are refused, or why it is left empty, for a tooltip. */
export const changeOrigin = (r: Changed) => r.change_source === "withheld" ? NO_SURE_CHANGE : r.change_source !== "yahoo" ? undefined
  : isNum(r.change_pct) ? "Day change published by Yahoo in its price history" : "Yahoo publishes no day change that matches this price";

/** Visible lines under rows whose day change can only be the one Yahoo publishes, or is left empty. */
export function YahooChangeNote({ rows }: { rows: Changed[] }) {
  const has = (source: string) => rows.some((r) => r.change_source === source);
  return <>
    {has("yahoo") && <div className="px-2 text-2xs text-warn border-t border-line">Day change of currencies and commodities: published by Yahoo, empty when it does not match the price shown</div>}
    {has("withheld") && <div className="px-2 text-2xs text-warn border-t border-line" title={NO_SURE_CHANGE}>Empty day change: no sure previous close for this price (other session or other contract)</div>}
  </>;
}

/** Compact provenance indicator: status dot + source + freshness. Full details on hover. */
export function SourceBadge({ p, errors }: { p?: Provenance; errors?: string[] }) {
  if (!p) return null;
  const dotClass = p.status === "ok" && p.timeliness === "realtime" ? "st-realtime" : `st-${p.status === "ok" && p.timeliness === "delayed" ? "delayed" : p.status === "ok" && (p.timeliness === "historical" || p.timeliness === "eod") ? "historical" : p.status}`;
  const delay = p.delay_minutes ? ` ${p.delay_minutes}m` : "";
  const title = [
    `Source: ${p.source}`,
    p.source_url ? `URL: ${p.source_url}` : "",
    `Status: ${p.status.toUpperCase()}`,
    `Timeliness: ${TL[p.timeliness] ?? p.timeliness}${delay}`,
    p.as_of ? `Data as of: ${ts(p.as_of)}` : "",
    `Collected: ${ts(p.fetched_at)}${p.cached ? " (cache)" : ""}`,
    p.frequency ? `Frequency: ${p.frequency}` : "",
    p.unit ? `Unit: ${p.unit}` : "",
    p.currency ? `Currency: ${p.currency}` : "",
    p.note ? `Note: ${p.note}` : "",
    errors?.length ? `Issues:\n - ${errors.slice(0, 8).join("\n - ")}` : "",
  ].filter(Boolean).join("\n");
  return (
    <span className="src" title={title} data-testid="source-badge">
      <span className={`dot ${dotClass}`} />
      <span className="uppercase">{p.status === "ok" ? TL[p.timeliness] + delay : p.status.replace("_", " ")}</span>
      <span className="text-dim max-w-[180px] truncate">{p.source.replace(/\s*\(.*\)$/, "")}</span>
      <span>{ago(p.as_of ?? p.fetched_at)}</span>
      {errors && errors.length > 0 && <span className="text-warn">⚠{errors.length}</span>}
    </span>
  );
}
