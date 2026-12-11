"use client";
// Part Tracker -- "where is this part?" Search an internal (or customer) part number and see every open
// OAR / work order for it: current stage, where the pieces physically are, the due date, and act on it.
// Dense SAP-style grid (sticky header, header filters, traffic lights, detail pane), theme-aware (light/dark).
import React, { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Search, ScanSearch, X } from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import { trackPart, PartTrackerResult, PartTrackerRow } from "@/lib/api";

const STAGE_LABEL: Record<string, string> = {
  F1: "F1 Foundry", F2: "F2", F3: "F3", SP: "SP Subcontract", FI: "FI Inspection",
  PACKING: "Packing", BSR: "BSR / Ready", DISPATCH: "Dispatched", NO_WO: "No WO yet",
};
const HEALTH: Record<string, { label: string; dot: string; text: string; pill: string }> = {
  OVERDUE: { label: "Overdue", dot: "bg-red-500", text: "text-red-600 dark:text-red-400", pill: "bg-red-50 text-red-700 border-red-200 dark:bg-red-500/10 dark:text-red-300 dark:border-red-500/30" },
  DUE_SOON: { label: "Due ≤ 7 d", dot: "bg-amber-500", text: "text-amber-600 dark:text-amber-400", pill: "bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-500/10 dark:text-amber-300 dark:border-amber-500/30" },
  ON_TRACK: { label: "On track", dot: "bg-emerald-500", text: "text-emerald-600 dark:text-emerald-400", pill: "bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300 dark:border-emerald-500/30" },
  NO_DATE: { label: "No date", dot: "bg-slate-400", text: "text-slate-500 dark:text-slate-400", pill: "bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-500/10 dark:text-slate-300 dark:border-slate-500/30" },
  DONE: { label: "Complete", dot: "bg-sky-500", text: "text-sky-600 dark:text-sky-400", pill: "bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-500/10 dark:text-sky-300 dark:border-sky-500/30" },
};
const KIND_CHIP: Record<string, string> = {
  IN_HOUSE: "bg-blue-50 text-blue-800 border-blue-200 dark:bg-blue-500/10 dark:text-blue-300 dark:border-blue-500/30",
  VENDOR: "bg-purple-50 text-purple-800 border-purple-200 dark:bg-purple-500/10 dark:text-purple-300 dark:border-purple-500/30",
  AWAITING_PACKING: "bg-amber-50 text-amber-800 border-amber-200 dark:bg-amber-500/10 dark:text-amber-300 dark:border-amber-500/30",
  READY_TO_DISPATCH: "bg-emerald-50 text-emerald-800 border-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300 dark:border-emerald-500/30",
  DISPATCHED: "bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-500/10 dark:text-slate-300 dark:border-slate-500/30",
};
const MUTED = "text-slate-500 dark:text-slate-400";
const BORDER = "border-slate-200 dark:border-slate-700";
const FIELD = "rounded border border-slate-300 bg-white px-2 text-[12px] text-slate-800 outline-none placeholder:text-slate-400 focus:border-blue-500 focus:ring-1 focus:ring-blue-500 dark:border-slate-600 dark:bg-slate-900 dark:text-slate-100";
const BTN = "rounded border px-2.5 py-1 text-[12px] font-semibold transition-colors";
const BTN_PRIMARY = "border-blue-600 bg-blue-600 text-white hover:bg-blue-700";
const BTN_PLAIN = "border-slate-300 bg-white text-blue-700 hover:bg-blue-50 dark:border-slate-600 dark:bg-slate-800 dark:text-blue-300 dark:hover:bg-slate-700";
const RECENT_KEY = "partTrackerRecent";

const fmtDate = (d?: string | null) => (d ? new Date(d + "T00:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const num = (n?: number | null) => (n == null ? "—" : n.toLocaleString("en-IN"));

function whereLabel(w: PartTrackerRow["where"][number]) {
  if (w.kind === "VENDOR") return `${w.stage} @ ${w.vendor || "vendor"}`;
  if (w.kind === "AWAITING_PACKING") return "Awaiting packing";
  if (w.kind === "READY_TO_DISPATCH") return "Ready to dispatch";
  if (w.kind === "DISPATCHED") return "Dispatched";
  return w.stage;
}

function Light({ h, days }: { h: PartTrackerRow["health"]; days: number | null }) {
  const m = HEALTH[h];
  const tip = days == null ? m.label : days < 0 ? `${m.label}: ${-days} d late` : `${m.label}: ${days} d left`;
  return <span title={tip} className={`inline-block h-3 w-3 rounded-full ${m.dot} ring-2 ring-white dark:ring-slate-900`} />;
}

export default function PartTrackerPage() {
  return (
    <Suspense fallback={null}>
      <Inner />
    </Suspense>
  );
}

/** Current-stage filter: tick any number of stages (a work order shows when it is at, or has pieces at, any ticked stage). */
function StageMulti({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open]);
  const toggle = (k: string) => onChange(value.includes(k) ? value.filter((x) => x !== k) : [...value, k]);
  const label = !value.length ? "All stages" : value.length === 1 ? (STAGE_LABEL[value[0]] || value[0]) : `${value.length} stages`;
  return (
    <div ref={ref} className="relative" onClick={(e) => e.stopPropagation()}>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-haspopup="listbox" aria-expanded={open}
        className={`${FIELD} flex h-6 w-28 items-center justify-between gap-1 text-left`}>
        <span className="truncate">{label}</span><span aria-hidden>▾</span>
      </button>
      {open && (
        <div role="listbox" aria-multiselectable="true" className="absolute left-0 top-7 z-30 w-48 rounded-lg border border-slate-200 bg-white p-1 text-[12px] font-normal normal-case shadow-lg dark:border-slate-700 dark:bg-slate-900">
          <button type="button" onClick={() => onChange([])} className="mb-1 w-full rounded px-2 py-1 text-left text-blue-600 hover:bg-slate-50 dark:text-blue-300 dark:hover:bg-slate-800">
            {value.length ? "Clear (all stages)" : "All stages"}
          </button>
          {Object.entries(STAGE_LABEL).map(([k, v]) => (
            <label key={k} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1 hover:bg-slate-50 dark:hover:bg-slate-800">
              <input type="checkbox" checked={value.includes(k)} onChange={() => toggle(k)} />
              <span>{v}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

function Inner() {
  const sp = useSearchParams();
  const [q, setQ] = useState(sp.get("q") || "");
  const [includeClosed, setIncludeClosed] = useState(true);
    const [data, setData] = useState<PartTrackerResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [drawer, setDrawer] = useState(false);
  const [f, setF] = useState({ oar: "", wo: "", cust: "", po: "", stage: [] as string[], health: "" });
  const [sort, setSort] = useState<{ k: string; dir: 1 | -1 } | null>(null);
  const [recent, setRecent] = useState<string[]>([]);

  useEffect(() => {
    try { setRecent(JSON.parse(localStorage.getItem(RECENT_KEY) || "[]")); } catch { /* ignore */ }
  }, []);

  const run = useCallback(async (term: string, closed: boolean) => {
    const t = term.trim();
    if (!t) return;
    setQ(t);
    setLoading(true);
    setError("");
    setF({ oar: "", wo: "", cust: "", po: "", stage: [] as string[], health: "" });
    try {
      const res = await trackPart(t, closed);
      setData(res);
      setSelected(null);
      setDrawer(false);
      if (res.parts.length) {
        setRecent((prev) => {
          const next = [t, ...prev.filter((x) => x.toLowerCase() !== t.toLowerCase())].slice(0, 6);
          try { localStorage.setItem(RECENT_KEY, JSON.stringify(next)); } catch { /* ignore */ }
          return next;
        });
      }
    } catch (e: any) {
      setData(null);
      setError(e?.response?.status === 403 ? "You do not have access to the Part Tracker." : e?.response?.data?.detail || "Search failed.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const initial = sp.get("q");
    if (initial) run(initial, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const rows = useMemo(() => {
    let r = data?.rows ?? [];
    const has = (v: string | null | undefined, n: string) => !n || (v || "").toLowerCase().includes(n.toLowerCase());
    r = r.filter((x) =>
      has(x.oar_numbers.join(" "), f.oar) && has(x.wo_number, f.wo) &&
      has(`${x.customer_code} ${x.customer_name}`, f.cust) && has(x.customer_po, f.po) &&
      (!f.stage.length || f.stage.some((st) => x.current_stage === st || x.where.some((w) => w.stage === st))) &&
      (!f.health || x.health === f.health));
    if (sort) {
      r = [...r].sort((a, b) => {
        const av = (a as any)[sort.k], bv = (b as any)[sort.k];
        if (av == null && bv == null) return 0;
        if (av == null) return 1;
        if (bv == null) return -1;
        return (av > bv ? 1 : av < bv ? -1 : 0) * sort.dir;
      });
    }
    return r;
  }, [data, f, sort]);

  const sel = drawer ? rows.find((r) => r.key === selected) || null : null;
  const s = data?.summary;
  const multiPart = (data?.parts.length ?? 0) > 1;
  const filtersActive = Object.values(f).some((v) => (Array.isArray(v) ? v.length > 0 : Boolean(v)));
  const colCount = multiPart ? 13 : 12;
  const clearFilters = () => { setF({ oar: "", wo: "", cust: "", po: "", stage: [] as string[], health: "" }); };

  const th = (label: string, k?: string, cls = "", filter?: React.ReactNode) => (
    <th className={`sticky top-0 z-10 border-b align-top ${BORDER} bg-slate-100 px-2 pb-1.5 pt-2 text-left text-[11px] font-semibold uppercase tracking-wide text-slate-600 dark:bg-slate-800 dark:text-slate-300 ${cls}`}>
      <div
        onClick={k ? () => setSort((p) => (p && p.k === k ? { k, dir: p.dir === 1 ? -1 : 1 } : { k, dir: 1 })) : undefined}
        className={`whitespace-nowrap ${k ? "cursor-pointer select-none hover:text-blue-600 dark:hover:text-blue-300" : ""}`}
      >
        {label}{sort && sort.k === k ? (sort.dir === 1 ? " ▲" : " ▼") : ""}
      </div>
      {filter && <div className="mt-1 normal-case tracking-normal">{filter}</div>}
    </th>
  );
  const fin = (k: keyof typeof f, w: string) => (
    <input className={`${FIELD} h-6 ${w}`} placeholder="filter" value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} />
  );
  const kpi = (key: string, count: number) => (
    <button
      key={key} onClick={() => setF({ ...f, health: f.health === key ? "" : key })}
      className={`flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[12px] font-semibold transition ${HEALTH[key].pill} ${f.health === key ? "ring-2 ring-blue-500" : "opacity-90 hover:opacity-100"}`}
    >
      <span className={`h-2 w-2 rounded-full ${HEALTH[key].dot}`} />{count} {HEALTH[key].label}
    </button>
  );
  const strong = "text-slate-700 dark:text-slate-200";

  return (
    <AppShell>
      <div className={`flex flex-col overflow-hidden rounded-xl border ${BORDER} bg-white text-[13px] text-slate-800 shadow-sm dark:bg-slate-900 dark:text-slate-100`}>
        {/* Title + search */}
        <div className={`border-b ${BORDER} bg-slate-50 px-4 py-3 dark:bg-slate-800/60`}>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <div className="flex items-center gap-2">
              <ScanSearch className="h-5 w-5 text-blue-600 dark:text-blue-400" />
              <div>
                <h1 className="text-[15px] font-bold leading-tight">Part Tracker</h1>
                <p className={`text-[11px] ${MUTED}`}>Where is this part right now, and when is it due?</p>
              </div>
            </div>
            <form onSubmit={(e) => { e.preventDefault(); run(q, includeClosed); }} className="flex flex-1 flex-wrap items-center gap-2">
              <div className="relative min-w-[260px] max-w-md flex-1">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Internal part number"
                  className={`${FIELD} h-9 w-full pl-8 pr-8 text-[14px]`}
                />
                {q && <button type="button" onClick={() => setQ("")} className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600"><X className="h-4 w-4" /></button>}
              </div>
              <button type="submit" disabled={loading || !q.trim()} className={`${BTN} ${BTN_PRIMARY} h-9 px-5 text-[13px] disabled:cursor-not-allowed disabled:opacity-50`}>
                {loading ? "Searching…" : "Search"}
              </button>
              <label className={`flex items-center gap-1.5 text-[12px] ${MUTED}`}>
                <input type="checkbox" checked={includeClosed} onChange={(e) => { setIncludeClosed(e.target.checked); if (data) run(q, e.target.checked); }} />
                Include dispatched
              </label>
            </form>
          </div>
          {data && data.parts.length > 0 && (
            <div className={`mt-2 text-[12px] ${MUTED}`}>
              {data.parts.length > 1 && (
                <div>
                  <b className={strong}>{data.parts.length} matching parts</b> — {data.rows.length} work order{data.rows.length === 1 ? "" : "s"} listed below.
                </div>
              )}
              {data.parts.length === 1 && data.parts[0].description ? ` — ${data.parts[0].description}` : ""}
              {data.parts.length === 1 && data.parts[0].grade ? ` · ${data.parts[0].grade}` : ""}
            </div>
          )}
        </div>

        {error && <div className="border-b border-red-200 bg-red-50 px-4 py-2 text-red-700 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300">{error}</div>}
        {data && data.parts.length === 0 && !error && (
          <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-200">
            No part found for “{data.query}”. Check the internal part number.
          </div>
        )}

        {/* Summary chips (click to filter) */}
        {s && data!.rows.length > 0 && (
          <div className={`flex flex-wrap items-center gap-2 border-b ${BORDER} px-4 py-2`}>
            {kpi("OVERDUE", s.overdue)}{kpi("DUE_SOON", s.due_soon)}{kpi("ON_TRACK", s.on_track)}{kpi("NO_DATE", s.no_date)}
            {filtersActive && <button onClick={clearFilters} className="text-[12px] text-blue-600 underline dark:text-blue-300">Clear filters</button>}
            <span className={`ml-auto text-[12px] ${MUTED}`}>
              Showing <b className={strong}>{rows.length}</b> of {s.rows} · WO qty <b className={strong}>{num(s.wo_qty)}</b> · at vendor <b className={strong}>{num(s.at_vendor_qty)}</b> · ready <b className={strong}>{num(s.ready_qty)}</b> · dispatched <b className={strong}>{num(s.dispatched_qty)}</b>
            </span>
          </div>
        )}

        <div className="relative flex">
          {/* Grid */}
          <div className="h-[calc(100vh-17rem)] min-h-[360px] min-w-0 flex-1 overflow-auto">
            <table className="w-full border-collapse">
              <thead>
                <tr>
                  {th("", undefined, "w-8")}
                  {th("OAR", "oar_number", "", fin("oar", "w-[72px]"))}
                  {th("Work order", "wo_number", "", fin("wo", "w-[72px]"))}
                  {th("Customer", "customer_code", "", fin("cust", "w-[84px]"))}
                  {th("Cust. PO", "customer_po", "", fin("po", "w-[96px]"))}
                  {multiPart && th("Part", "part_number")}
                  {th("Order qty", "order_qty", "text-right")}
                  {th("WO qty", "wo_qty", "text-right")}
                  {th("Current stage", "current_stage", "", (
                    <StageMulti value={f.stage} onChange={(stage) => setF({ ...f, stage })} />
                  ))}
                  {th("Where the pieces are")}
                  {th("Commitment date", "commitment_date")}
                  {th("Due date", "effective_date")}
                  {th("Remain", "remaining_qty", "text-right")}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const on = r.key === selected;
                  const m = HEALTH[r.health];
                  return (
                    <tr
                      key={r.key} onClick={() => { if (on && drawer) setDrawer(false); else { setSelected(r.key); setDrawer(true); } }}
                      className={`cursor-pointer border-b ${BORDER} ${on ? "bg-blue-50 shadow-[inset_3px_0_0_0_#2563eb] dark:bg-blue-500/15" : "hover:bg-slate-50 dark:hover:bg-slate-800/60"}`}
                    >
                      <td className="px-2 py-2 text-center"><Light h={r.health} days={r.days_left} /></td>
                      <td className="whitespace-nowrap px-2 py-2">{r.oar_numbers.length ? r.oar_numbers.join(", ") : "—"}</td>
                      <td className="whitespace-nowrap px-2 py-2 font-semibold text-blue-700 dark:text-blue-300">{r.wo_number}{r.is_replacement ? " ⟳" : ""}</td>
                      <td className="max-w-[130px] truncate px-2 py-2" title={r.customer_name || ""}>{r.customer_code}</td>
                      <td className="whitespace-nowrap px-2 py-2">{r.customer_po}</td>
                      {multiPart && <td className="whitespace-nowrap px-2 py-2">{r.part_number}</td>}
                      <td className="px-2 py-2 text-right tabular-nums">{num(r.order_qty)}</td>
                      <td className="px-2 py-2 text-right tabular-nums">{num(r.wo_qty)}</td>
                      <td className="whitespace-nowrap px-2 py-2 font-semibold">{STAGE_LABEL[r.current_stage || ""] || r.current_stage || "—"}</td>
                      <td className="px-2 py-2">
                        <div className="flex flex-wrap gap-1">
                          {r.where.length === 0 && <span className={MUTED}>—</span>}
                          {r.where.map((w, j) => (
                            <span key={j} className={`whitespace-nowrap rounded border px-1.5 py-0.5 text-[11.5px] ${KIND_CHIP[w.kind]}`}>{whereLabel(w)}: <b>{num(w.qty)}</b></span>
                          ))}
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-2 py-2">
                        {r.commitment_date || r.revised_commitment_date ? (
                          <>
                            <div className={r.revised_commitment_date ? `${MUTED} line-through` : "font-semibold"}>{fmtDate(r.commitment_date)}</div>
                            {r.revised_commitment_date && <div className="font-semibold text-amber-700 dark:text-amber-300" title="Revised commitment date">{fmtDate(r.revised_commitment_date)} <span className="text-[10px]">REV</span></div>}
                          </>
                        ) : <span className={MUTED} title="No commitment date set">Not set</span>}
                      </td>
                      <td className="whitespace-nowrap px-2 py-2">
                        <div className="flex items-center gap-1">
                          {fmtDate(r.effective_date)}
                          {r.effective_date_source === "revised_commitment" && <span title="Revised commitment date" className="rounded bg-amber-100 px-1 text-[10px] font-bold text-amber-700 dark:bg-amber-500/20 dark:text-amber-300">REV</span>}
                          {r.effective_date_source === "delivery" && <span title="No commitment date set: showing the PO delivery date" className={`rounded bg-slate-100 px-1 text-[10px] font-bold dark:bg-slate-700 ${MUTED}`}>PO</span>}
                        </div>
                        <div className={`text-[11.5px] font-semibold ${m.text}`}>{r.days_left == null ? (r.health === "DONE" ? "Complete" : "No date") : r.days_left < 0 ? `${-r.days_left} days late` : r.days_left === 0 ? "Due today" : `${r.days_left} days left`}</div>
                      </td>
                      <td className="px-2 py-2 text-right tabular-nums">{num(r.remaining_qty)}</td>
                    </tr>
                  );
                })}
                {data && data.parts.length > 0 && rows.length === 0 && (
                  <tr><td colSpan={colCount} className={`px-3 py-10 text-center ${MUTED}`}>{data.rows.length ? "No rows match the filters." : "No open work orders for this part."}</td></tr>
                )}
                {!data && !loading && !error && (
                  <tr><td colSpan={colCount} className="px-3 py-16">
                    <div className="mx-auto max-w-md text-center">
                      <ScanSearch className="mx-auto mb-3 h-10 w-10 text-slate-300 dark:text-slate-600" />
                      <div className="text-[15px] font-semibold">Search a part to see where it is</div>
                      <p className={`mt-1 text-[12px] ${MUTED}`}>Type the internal part number above. You get every open work order for it, the stage it is at, where the pieces physically are, and the due date.</p>
                      {recent.length > 0 && (
                        <div className="mt-4">
                          <div className={`mb-1.5 text-[11px] uppercase tracking-wide ${MUTED}`}>Recent searches</div>
                          <div className="flex flex-wrap justify-center gap-1.5">
                            {recent.map((x) => <button key={x} onClick={() => run(x, includeClosed)} className={`${BTN} ${BTN_PLAIN}`}>{x}</button>)}
                          </div>
                        </div>
                      )}
                    </div>
                  </td></tr>
                )}
                {loading && <tr><td colSpan={colCount} className={`px-3 py-16 text-center ${MUTED}`}>Searching…</td></tr>}
              </tbody>
            </table>
          </div>

          {/* Detail drawer: opens over the right edge so the grid keeps its full width */}
          {sel && (
            <aside className={`absolute inset-y-0 right-0 z-20 w-[360px] max-w-full overflow-auto border-l ${BORDER} bg-white shadow-2xl dark:bg-slate-900`}>
              <Detail row={sel} perms={data!.permissions} onClose={() => setDrawer(false)} />
            </aside>
          )}
        </div>
      </div>
    </AppShell>
  );
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return <div className={`mb-1.5 text-[11px] font-semibold uppercase tracking-wide ${MUTED}`}>{children}</div>;
}

function Detail({ row, perms, onClose }: { row: PartTrackerRow; perms: PartTrackerResult["permissions"]; onClose: () => void }) {
  const wo = encodeURIComponent(row.wo_number || "");
  const hp = row.primary_location;
  // Suggest the next action from where most pieces sit.
  const rec: string | null = !hp ? null
    : hp.kind === "READY_TO_DISPATCH" ? "dispatch" : hp.kind === "AWAITING_PACKING" ? "packing"
    : hp.kind === "VENDOR" ? "vendor" : "move";
  const act = (key: string, label: string, href: string, allowed: boolean) =>
    allowed ? (
      <Link key={key} href={href} className={`${BTN} ${rec === key ? BTN_PRIMARY : BTN_PLAIN}`}>{label}</Link>
    ) : null;
  const m = HEALTH[row.health];
  const srcLabel = row.effective_date_source === "revised_commitment" ? "revised commitment" : row.effective_date_source === "commitment" ? "commitment" : row.effective_date_source === "delivery" ? "PO delivery date" : "";
  return (
    <div>
      <div className={`border-b ${BORDER} px-4 py-3`}>
        <div className="flex flex-wrap items-center gap-2">
          <Light h={row.health} days={row.days_left} />
          <b className="text-[15px]">{row.wo_number || row.oar_number}</b>
          <button onClick={onClose} title="Close" className="order-last ml-auto rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800"><X className="h-4 w-4" /></button>
          <span className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${m.pill}`}>
            {m.label}{row.days_left != null ? (row.days_left < 0 ? ` · ${-row.days_left} d late` : ` · ${row.days_left} d left`) : ""}
          </span>
        </div>
        <div className={`mt-1 text-[12px] ${MUTED}`}>{row.part_number}{row.customer_part_number ? ` · cust. ${row.customer_part_number}` : ""}<br />{row.customer_name}</div>
      </div>

      <div className={`border-b ${BORDER} px-4 py-3`}>
        <div className="rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 dark:border-blue-500/30 dark:bg-blue-500/10">
          <div className={`text-[10px] uppercase ${MUTED}`}>Due date{srcLabel ? ` (${srcLabel})` : ""}</div>
          <div className="text-[16px] font-bold">{fmtDate(row.effective_date)}</div>
          <div className={`text-[11px] ${MUTED}`}>
            PO delivery {fmtDate(row.delivery_date)}{row.revised_commitment_date ? ` · original commitment ${fmtDate(row.commitment_date)}` : ""}
          </div>
        </div>
        <div className="mt-3 grid grid-cols-3 gap-x-3 gap-y-2 text-[12px]">
          <Kv k="Order qty" v={num(row.order_qty)} /><Kv k="WO qty" v={num(row.wo_qty)} /><Kv k="Remaining" v={num(row.remaining_qty)} />
          <Kv k="Dispatched" v={num(row.dispatched_qty)} /><Kv k="To pack" v={num(row.packing.awaiting_packing)} /><Kv k="Ready" v={num(row.packing.ready_to_dispatch)} />
          <Kv k="Rejected" v={num(row.rejected_qty)} /><Kv k="WO status" v={(row.wo_status || "no WO").replace("_", " ")} />
        </div>
      </div>

      <div className={`border-b ${BORDER} px-4 py-3`}>
        <SectionTitle>Act</SectionTitle>
        <div className="flex flex-wrap gap-1.5">
          {act("move", "Move parts", `/production/move?wo=${wo}`, perms.move)}
          {act("vendor", "Vendor tracking", `/production/vendor?wo=${wo}`, perms.vendor)}
          {act("packing", "Packing", `/packing?wo=${wo}`, perms.packing)}
          {act("dispatch", "Dispatch", `/dispatch?wo=${wo}`, perms.dispatch)}
          {act("edit", "Edit work order", `/planning/wo-edit?wo=${wo}`, perms.edit_wo)}
          <Link href={`/production/tracking?wo=${wo}`} className={`${BTN} ${BTN_PLAIN}`}>Full WO tracking</Link>
        </div>
        {rec && <div className={`mt-1.5 text-[11px] ${MUTED}`}>Blue = suggested next step, from where most pieces are now.</div>}
      </div>

      {row.timeline.length > 0 && (
        <div className={`border-b ${BORDER} px-4 py-3`}>
          <SectionTitle>Stage timeline</SectionTitle>
          <ol className="relative ml-2 border-l-2 border-slate-300 dark:border-slate-600">
            {row.timeline.map((t) => {
              const dot = t.state === "DONE" ? "bg-emerald-500" : t.state === "CURRENT" ? "bg-blue-600 ring-4 ring-blue-200 dark:ring-blue-500/30" : "bg-slate-300 dark:bg-slate-600";
              return (
                <li key={t.stage} className="mb-3 ml-4 last:mb-0">
                  <span className={`absolute -left-[7px] mt-1 h-3 w-3 rounded-full ${dot}`} />
                  <div className="flex items-baseline justify-between">
                    <b className={t.state === "CURRENT" ? "text-blue-700 dark:text-blue-300" : t.state === "PENDING" ? MUTED : ""}>{STAGE_LABEL[t.stage] || t.stage}</b>
                    <span className={`text-[11px] ${MUTED}`}>{t.state === "CURRENT" ? "current" : t.state === "DONE" ? "passed" : ""}</span>
                  </div>
                  <div className={`text-[11.5px] ${MUTED}`}>
                    OK {num(t.ok_qty)}{t.target_qty ? ` / ${num(t.target_qty)}` : ""} · in process {num(t.in_process)} · on hand {num(t.on_hand)}
                    {t.at_vendor ? ` · at vendor ${num(t.at_vendor)}` : ""}{t.rejected_qty ? ` · rej ${num(t.rejected_qty)}` : ""}
                  </div>
                  {(t.planned_start || t.planned_end) && <div className={`text-[11.5px] ${MUTED}`}>plan {fmtDate(t.planned_start)} → {fmtDate(t.planned_end)}</div>}
                </li>
              );
            })}
          </ol>
        </div>
      )}

      {(row.vendor_trips.length > 0 || row.planned_vendor_trips.length > 0) && (
        <div className="px-4 py-3">
          <SectionTitle>Vendor trips</SectionTitle>
          {row.vendor_trips.map((v, i) => (
            <div key={i} className={`mb-1.5 rounded border px-2.5 py-1.5 text-[12px] ${KIND_CHIP.VENDOR}`}>
              <b>{v.vendor}</b> · DC {v.dc_number}<br /><b>{num(v.qty)}</b> pcs out from {v.stage}{v.return_stage ? ` → ${v.return_stage}` : ""} ({v.status.replace("_", " ").toLowerCase()})
            </div>
          ))}
          {row.planned_vendor_trips.map((v, i) => (
            <div key={`p${i}`} className={`mb-1.5 rounded border border-dashed px-2.5 py-1.5 text-[12px] ${BORDER}`}>
              Planned: {v.vendor || "vendor TBD"} · {num(v.qty)} pcs from {v.stage} · {v.status.replace("_", " ").toLowerCase()}{v.expected_return ? ` · back by ${fmtDate(v.expected_return)}` : ""}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function Kv({ k, v }: { k: string; v: string }) {
  return (
    <div>
      <div className={`text-[10px] uppercase ${MUTED}`}>{k}</div>
      <div className="font-semibold">{v}</div>
    </div>
  );
}
