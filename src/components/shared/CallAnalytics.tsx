"use client";

import { useEffect, useState } from "react";
import { Card } from "@/components/ui/ui-components";
import { apiGet } from "@/lib/api-client";
import { getStoredAuthToken } from "@/lib/auth";

type Counts = {
  calls: number;
  handled: number;
  converted: number;
  conversion_rate: number | null;
  average_lead_score: number | null;
  escalations: number;
  positive_sentiment_rate: number | null;
  negative_sentiment_rate: number | null;
};
type Performance = Counts & { id: string | null; name: string };
type Sentiment = Record<"positive" | "neutral" | "negative" | "unknown", number>;
type SentimentShares = Record<keyof Sentiment, number | null>;
type Overview = {
  summary: Counts;
  campaign_options: { id: string; name: string }[];
  trend: (Sentiment & { date: string; calls: number; sentiment_shares: SentimentShares })[];
  sentiment: Sentiment;
  sentiment_shares: SentimentShares;
  funnel: { stage: string; leads: number }[];
  objections: { category: string; handled: number; converted: number; success_rate: number }[];
  campaigns: Performance[];
  agents: Performance[];
};

const sentiments = [
  ["positive", "bg-emerald-400"], ["neutral", "bg-sky-400"],
  ["negative", "bg-rose-400"], ["unknown", "bg-slate-600"],
] as const;
const input = "rounded-lg border border-white/15 bg-[#191c28] px-3 py-2 text-white [color-scheme:dark]";
const percent = (value: number | null) => value === null ? "—" : `${value}%`;

function dateRange() {
  const end = new Date();
  const start = new Date(end.getTime() - 29 * 86400000);
  return { start: start.toISOString().slice(0, 10), end: end.toISOString().slice(0, 10), campaign_id: "" };
}

export default function CallAnalytics() {
  const [filters, setFilters] = useState(dateRange);
  const [data, setData] = useState<Overview | null>(null);
  const [options, setOptions] = useState<Overview["campaign_options"]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [trendMode, setTrendMode] = useState<"volume" | "share">("volume");

  useEffect(() => {
    let disposed = false;
    let pending = false;
    setData(null);
    setError("");
    const valid = filters.start && filters.end && filters.start <= filters.end;
    setLoading(Boolean(valid));
    if (!valid) {
      setError("Choose a start date on or before the end date.");
      return;
    }
    const query = new URLSearchParams({ start: filters.start, end: filters.end });
    if (filters.campaign_id) query.set("campaign_id", filters.campaign_id);
    async function load() {
      if (pending) return;
      pending = true;
      try {
        const result = await apiGet<Overview>(`/api/analytics/overview?${query}`, getStoredAuthToken());
        if (disposed) return;
        setData(result);
        setOptions(result.campaign_options);
        setError("");
      } catch (err) {
        if (!disposed) setError(err instanceof Error ? err.message : "Unable to load analytics.");
      } finally {
        pending = false;
        if (!disposed) setLoading(false);
      }
    }
    void load();
    const timer = window.setInterval(load, 5000);
    return () => { disposed = true; window.clearInterval(timer); };
  }, [filters, revision]);

  const peak = Math.max(1, ...(data?.trend.map(day => day.calls) ?? []));
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        {(["start", "end"] as const).map(key => <label key={key} className="grid gap-1 text-sm">
          {key === "start" ? "Start date (UTC)" : "End date (UTC)"}
          <input className={input} type="date" value={filters[key]} onChange={e => setFilters({ ...filters, [key]: e.target.value })} />
        </label>)}
        <label className="grid gap-1 text-sm">Campaign
          <select className={input} value={filters.campaign_id} onChange={e => setFilters({ ...filters, campaign_id: e.target.value })}>
            <option value="">All campaigns</option>
            {options.map(option => <option key={option.id} value={option.id}>{option.name}</option>)}
          </select>
        </label>
        <button className={input} type="button" onClick={() => setRevision(value => value + 1)}>Refresh analytics</button>
      </div>
      {loading && <p role="status">Loading analytics…</p>}
      {error && <p role="alert" className="text-rose-300">{error}</p>}
      {!error && data?.summary.calls === 0 && <p role="status">No calls in the selected range.</p>}
      {!error && data && data.summary.calls > 0 && <>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          {[
            ["Total calls", data.summary.calls], ["Calls handled", data.summary.handled],
            ["Converted calls", data.summary.converted], ["Conversion rate", percent(data.summary.conversion_rate)],
            ["Escalations", data.summary.escalations],
          ].map(([label, value]) => <Card key={label} className="p-4"><div>{label}</div><div className="mt-1 text-2xl font-semibold">{value}</div></Card>)}
        </div>
        <Card className="p-4">
          <section aria-labelledby="sentiment-distribution">
            <h2 id="sentiment-distribution" className="text-lg font-semibold">Sentiment distribution</h2>
            <p className="mt-1 text-sm text-white/65">
              Share of all {data.summary.calls} {data.summary.calls === 1 ? "call" : "calls"} in the selected range. Calls without a sentiment result are counted as unknown.
            </p>
            <dl className="mt-3 grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
              {sentiments.map(([label, color]) => <div key={label} className="rounded-lg bg-white/5 p-3">
                <dt className="flex items-center gap-2 capitalize">
                  <span className={`h-2.5 w-2.5 rounded-sm ${color}`} aria-hidden="true" />{label}
                </dt>
                <dd className="mt-1">
                  <span className="font-semibold">{percent(data.sentiment_shares[label])}</span>
                  <span className="ml-2 text-white/65">{data.sentiment[label]} {data.sentiment[label] === 1 ? "call" : "calls"}</span>
                </dd>
              </div>)}
            </dl>
          </section>
          <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-semibold">Daily call volume and sentiment</h2>
            <label className="flex items-center gap-2 text-sm">Trend view
              <select className={input} value={trendMode} onChange={event => setTrendMode(event.target.value === "share" ? "share" : "volume")}>
                <option value="volume">Call volume</option>
                <option value="share">Sentiment share</option>
              </select>
            </label>
          </div>
          <div className="mt-4 max-h-80 space-y-2 overflow-auto pr-2">
            {data.trend.map(day => {
              const description = day.calls === 0 ? "No calls" : sentiments.map(([label]) =>
                `${label} ${trendMode === "share" ? percent(day.sentiment_shares[label]) : day[label]}`
              ).join(", ");
              const scale = trendMode === "share" ? Math.max(1, day.calls) : peak;
              return <div key={day.date} className="grid grid-cols-[6.5rem_1fr_2rem] items-center gap-2 text-xs">
                <time dateTime={day.date}>{day.date}</time>
                <div className="flex h-3 overflow-hidden rounded bg-white/5" role="img"
                  aria-label={`${day.date}: ${description}`} title={description}>
                  {sentiments.map(([label, color]) => <div key={label} className={color} style={{ width: `${100 * day[label] / scale}%` }} />)}
                </div>
                <span className="text-right">{day.calls}</span>
                {trendMode === "share" && <p className="col-start-2 col-span-2 capitalize text-white/65">{description}</p>}
              </div>
            })}
          </div>
        </Card>
        <div className="grid gap-4 xl:grid-cols-2">
          <Card className="p-4">
            <h2 className="text-lg font-semibold">Lead conversion funnel</h2>
            <p className="mt-1 text-sm text-white/65">Current CRM stage of leads contacted in this period, not their stage on the call date.</p>
            {data.funnel.map(({ stage, leads }) => <div key={stage} className="mt-3 grid grid-cols-[6rem_1fr_2rem] items-center gap-2 text-sm">
              <span>{stage}</span><meter className="w-full" max={Math.max(1, ...data.funnel.map(item => item.leads))} value={leads} aria-label={stage} /><span className="text-right">{leads}</span>
            </div>)}
          </Card>
          <Card className="p-4">
            <h2 className="text-lg font-semibold">Conversion by objection</h2>
            <p className="mt-1 text-sm text-white/65">Share of finished calls with this objection that converted. This does not establish whether a response resolved the objection.</p>
            {data.objections.length ? data.objections.map(item => <div key={item.category} className="mt-3 flex justify-between gap-2 border-b border-white/10 pb-2 text-sm">
              <span className="capitalize">{item.category.replaceAll("_", " ")}</span>
              <span>{item.converted}/{item.handled} · {percent(item.success_rate)}</span>
            </div>) : <p className="mt-3 text-sm">No objections recorded on finished calls.</p>}
          </Card>
        </div>
        <PerformanceTable title="Agent performance" rows={data.agents} />
        <PerformanceTable title="Campaign performance" rows={data.campaigns} />
      </>}
    </div>
  );
}

function PerformanceTable({ title, rows }: { title: string; rows: Performance[] }) {
  const [sort, setSort] = useState<"conversion_rate" | "calls" | "positive_sentiment_rate" | "escalations">("conversion_rate");
  const sorted = [...rows].sort((a, b) => {
    if (sort === "escalations") return a.escalations - b.escalations;
    return (b[sort] ?? -1) - (a[sort] ?? -1) || a.name.localeCompare(b.name);
  });
  return <Card className="overflow-x-auto p-4">
    <label className="mb-3 flex items-center gap-2 text-sm">
      Sort {title.toLowerCase()}
      <select className={input} value={sort} onChange={event => setSort(event.target.value as typeof sort)}>
        <option value="conversion_rate">Conversion rate</option>
        <option value="calls">Call volume</option>
        <option value="positive_sentiment_rate">Positive sentiment</option>
        <option value="escalations">Fewest escalations</option>
      </select>
    </label>
    <table className="w-full text-left text-sm">
      <caption className="mb-3 text-left text-lg font-semibold">{title}</caption>
      <thead><tr>{["Name", "Calls", "Handled", "Converted", "Conversion", "Positive", "Negative", "Escalations", "Avg. current lead score"].map(label =>
        <th key={label} scope="col" className="whitespace-nowrap px-2 py-1">{label}</th>)}</tr></thead>
      <tbody>{sorted.map(row => <tr key={row.id ?? "unassigned"} className="border-t border-white/10">
        {[row.name, row.calls, row.handled, row.converted, percent(row.conversion_rate),
          percent(row.positive_sentiment_rate), percent(row.negative_sentiment_rate), row.escalations,
          row.average_lead_score ?? "—"].map((value, index) =>
          <td key={index} className="px-2 py-2">{value}</td>)}
      </tr>)}</tbody>
    </table>
  </Card>;
}
