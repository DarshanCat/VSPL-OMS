"use client";
import React, { useEffect, useMemo, useState } from "react";
import { CalendarClock, Download, Printer, Search, AlertTriangle, CheckCircle2, Pencil } from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import {
  CustomerSchedule, CustomerScheduleRow, downloadCustomerScheduleExcel, getCustomerSchedule, getCustomerScheduleCustomers, updateStagePlan,
} from "@/lib/api";

// A customer's production schedule: every OAR that already has a Work Order, with the part, the promised date and,
// stage by stage, the planned finish (P) and the actual finish (A). Planners change a planned date right in the table.

const dm = (iso?: string | null) => (iso ? new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short" }) : "—");
const dmy = (iso?: string | null) => (iso ? new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const errText = (e: any, fb: string) => e?.response?.data?.detail || e?.message || fb;

export default function CustomerSchedulePage() {
  const [customers, setCustomers] = useState<{ customer: string; work_orders: number }[]>([]);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [customer, setCustomer] = useState("");
  const [includeClosed, setIncludeClosed] = useState(false);
  const [part, setPart] = useState("");
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [sortBy, setSortBy] = useState<"fifo" | "latest" | "complete" | "wo">("fifo");
  const [allParts, setAllParts] = useState<string[]>([]);
  const [data, setData] = useState<CustomerSchedule | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [edit, setEdit] = useState<{ wo: string; stage: string; value: string } | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => { getCustomerScheduleCustomers(includeClosed).then(setCustomers).catch(() => setError("Could not load customers.")); }, [includeClosed]);

  useEffect(() => { const t = setTimeout(() => setDebounced(search.trim()), 300); return () => clearTimeout(t); }, [search]);
  useEffect(() => { setPart(""); setSearch(""); setAllParts([]); }, [customer, includeClosed]);

  const load = (c = customer) => {
    if (!c) return;
    setLoading(true); setError("");
    getCustomerSchedule(c, includeClosed, part, debounced).then((d) => { setData(d); if (!part && !debounced) setAllParts(d.parts || []); }).catch((e) => setError(errText(e, "Could not load the schedule."))).finally(() => setLoading(false));
  };
  const sortedRows = React.useMemo(() => {
    const rows = [...(data?.rows || [])];
    const byDate = (a: { commitment_date: string | null }, b: { commitment_date: string | null }, dir: 1 | -1) =>
      a.commitment_date && b.commitment_date ? (a.commitment_date < b.commitment_date ? -dir : a.commitment_date > b.commitment_date ? dir : 0) : a.commitment_date ? -1 : b.commitment_date ? 1 : 0;
    if (sortBy === "latest") rows.sort((a, b) => byDate(a, b, -1) || (a.fifo || 0) - (b.fifo || 0));
    else if (sortBy === "complete") rows.sort((a, b) => (a.completes_on || "9999") < (b.completes_on || "9999") ? -1 : (a.completes_on || "9999") > (b.completes_on || "9999") ? 1 : (a.fifo || 0) - (b.fifo || 0));
    else if (sortBy === "wo") rows.sort((a, b) => a.wo_number.localeCompare(b.wo_number));
    else rows.sort((a, b) => (a.fifo || 0) - (b.fifo || 0));
    return rows;
  }, [data, sortBy]);

  useEffect(() => { if (customer) load(customer); /* eslint-disable-next-line */ }, [customer, includeClosed, part, debounced]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return customers.filter((c) => !q || c.customer.toLowerCase().includes(q)).slice(0, 12);
  }, [customers, query]);

  const saveDate = async () => {
    if (!edit || !edit.value) return;
    setSaving(true); setError("");
    try {
      await updateStagePlan(edit.wo, [{ stage: edit.stage, planned_end: edit.value }], "Planned date changed in Customer Schedule");
      setNotice(`${edit.wo}: ${edit.stage} planned finish set to ${dmy(edit.value)}.`);
      setEdit(null);
      load();
    } catch (e: any) { setError(errText(e, "Could not save the date.")); } finally { setSaving(false); }
  };

  const stages = data?.stage_order || [];
  const cell = (r: CustomerScheduleRow, key: string) => r.stages.find((s) => s.key === key);

  return (
    <AppShell>
      <div className="mx-auto max-w-[1600px] space-y-4 p-4 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-xl font-extrabold"><CalendarClock className="h-5 w-5 text-orange-500" /> Customer Schedule</h1>
            <p className="text-xs text-zinc-500">Pick a customer to see its OARs that already have a work order: part, commitment date and when each stage is planned to finish (P) and actually finished (A).</p>
          </div>
          {data && (
            <div className="no-print flex gap-2">
              <button onClick={() => downloadCustomerScheduleExcel(customer, includeClosed, part, debounced)} className="flex items-center gap-1.5 rounded-xl bg-blue-600 px-3 py-2 text-xs font-bold text-white"><Download className="h-3.5 w-3.5" /> Download Excel</button>
              <button onClick={() => window.print()} className="flex items-center gap-1.5 rounded-xl border border-zinc-300 px-3 py-2 text-xs font-bold dark:border-zinc-700"><Printer className="h-3.5 w-3.5" /> Print</button>
            </div>
          )}
        </div>

        <div className="no-print flex flex-wrap items-center gap-3 rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900">
          <span className="text-xs font-bold">Customer</span>
          <div className="relative w-80">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-zinc-400" />
            <input className="w-full rounded-xl border border-zinc-300 bg-transparent py-2 pl-8 pr-2 text-sm dark:border-zinc-700" placeholder="Search customer…"
              value={open ? query : customer || query} onFocus={() => { setOpen(true); setQuery(""); }} onChange={(e) => { setQuery(e.target.value); setOpen(true); }} onBlur={() => setTimeout(() => setOpen(false), 150)} />
            {open && (
              <ul className="absolute z-20 mt-1 max-h-72 w-full overflow-auto rounded-xl border border-zinc-200 bg-white text-sm shadow-lg dark:border-zinc-700 dark:bg-zinc-900">
                {shown.length === 0 && <li className="p-3 text-xs text-zinc-500">No customer with a work order matches.</li>}
                {shown.map((c) => (
                  <li key={c.customer}><button type="button" className="flex w-full justify-between px-3 py-2 text-left hover:bg-zinc-100 dark:hover:bg-zinc-800"
                    onMouseDown={() => { setCustomer(c.customer); setQuery(""); setOpen(false); }}><span>{c.customer}</span><span className="text-xs text-zinc-500">{c.work_orders} WO</span></button></li>
                ))}
              </ul>
            )}
          </div>
          <select value={part} onChange={(e) => setPart(e.target.value)} disabled={!customer} className="max-w-[16rem] rounded-xl border border-zinc-300 bg-transparent px-2 py-2 text-sm dark:border-zinc-700" title="Filter by internal part number">
            <option value="">All parts{allParts.length ? ` (${allParts.length})` : ""}</option>
            {(allParts.length ? allParts : data?.parts || []).map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <div className="relative w-72">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-zinc-400" />
            <input disabled={!customer} className="w-full rounded-xl border border-zinc-300 bg-transparent py-2 pl-8 pr-2 text-sm dark:border-zinc-700" placeholder="Part no., customer part, WO, OAR or PO…" value={search} onChange={(e) => setSearch(e.target.value)} />
          </div>
          {(part || search) && <button type="button" onClick={() => { setPart(""); setSearch(""); }} className="text-xs font-bold text-blue-600">Clear filters</button>}
          <select value={sortBy} onChange={(e) => setSortBy(e.target.value as typeof sortBy)} disabled={!customer} className="rounded-xl border border-zinc-300 bg-transparent px-2 py-2 text-sm dark:border-zinc-700" title="Sort order">
            <option value="fifo">FIFO: earliest commitment first</option>
            <option value="latest">Latest commitment first</option>
            <option value="complete">Planned completion date</option>
            <option value="wo">Work order number</option>
          </select>
          <label className="flex items-center gap-1.5 text-xs"><input type="checkbox" checked={includeClosed} onChange={(e) => setIncludeClosed(e.target.checked)} /> Include dispatched / closed</label>
        </div>

        {error && <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs font-semibold text-rose-600">{error}</div>}
        {notice && <div className="rounded-xl border border-emerald-300 bg-emerald-50 p-3 text-xs font-semibold text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-300">{notice}</div>}
        {!customer && <div className="rounded-2xl border border-dashed border-zinc-300 p-10 text-center text-sm text-zinc-500 dark:border-zinc-700">Choose a customer above.</div>}
        {loading && <div className="text-sm text-zinc-500">Loading…</div>}

        {data && !loading && (
          <>
            <div className="flex flex-wrap gap-4 text-xs">
              <span className="font-bold">{data.customer}</span>
              <span>{data.count} work orders{part || debounced ? " (filtered)" : ""}</span>
              <span className={data.late_count ? "font-bold text-rose-600" : "text-emerald-600"}>{data.late_count ? `${data.late_count} planned to finish after the promised date` : "all planned within the promised date"}</span>
              <span className="text-zinc-500">As of {dmy(data.as_of)} · P = planned finish, A = actual finish · click a P date to change it</span>
            </div>
            <div className="overflow-x-auto rounded-2xl border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-900">
              <table className="w-full min-w-[1100px] text-xs">
                <thead>
                  <tr className="bg-amber-400/90 text-zinc-900">
                    <th rowSpan={2} className="p-2 text-center" title="Build order: earliest commitment date first">FIFO #</th><th rowSpan={2} className="p-2 text-left">OAR / PO</th><th rowSpan={2} className="p-2 text-left">WO</th><th rowSpan={2} className="p-2 text-left">Internal part no. / customer part</th>
                    <th rowSpan={2} className="p-2 text-right">Qty</th>
                    {stages.map((s) => <th key={s} colSpan={2} className="border-l border-amber-500/40 p-1.5 text-center">{s}</th>)}
                    <th rowSpan={2} className="border-l border-amber-500/40 p-2 text-center">Committed delivery</th>
                    <th rowSpan={2} className="p-2 text-center">Planned to complete</th>
                  </tr>
                  <tr className="bg-amber-300/80 text-zinc-900">
                    {stages.map((s) => (<React.Fragment key={s}><th className="border-l border-amber-500/40 p-1 text-center">P</th><th className="p-1 text-center">A</th></React.Fragment>))}
                  </tr>
                </thead>
                <tbody>
                  {data.rows.length === 0 && <tr><td colSpan={7 + stages.length * 2} className="p-6 text-center text-zinc-500">This customer has no work orders yet.</td></tr>}
                  {sortedRows.map((r) => (
                    <tr key={r.wo_number} className="border-t border-zinc-100 dark:border-zinc-800">
                      <td className="p-2 text-center align-top font-extrabold tabular-nums text-zinc-700 dark:text-zinc-200">{r.fifo ?? ""}</td>
                      <td className="p-2 align-top"><div className="font-mono font-bold">{r.oar_numbers.join(", ") || "—"}</div><div className="text-[11px] text-zinc-500">{r.customer_po}</div></td>
                      <td className="p-2 align-top"><div className="font-mono font-bold">{r.wo_number}</div><div className="text-[11px] text-zinc-500">{r.setup_number ? `Setup ${r.setup_number} · ` : ""}at {r.current_stage || "—"}</div></td>
                      <td className="p-2 align-top"><div className="font-semibold">{r.part_number}</div><div className="text-[11px] text-zinc-500">{r.description}</div></td>
                      <td className="p-2 text-right align-top tabular-nums">{r.qty}</td>
                      {stages.map((k) => {
                        const c = cell(r, k);
                        if (!c) return <React.Fragment key={k}><td className="border-l border-zinc-100 p-1.5 text-center text-zinc-300 dark:border-zinc-800">·</td><td className="p-1.5 text-center text-zinc-300">·</td></React.Fragment>;
                        const editing = edit && edit.wo === r.wo_number && edit.stage === c.stage;
                        return (
                          <React.Fragment key={k}>
                            <td className={`border-l border-zinc-100 p-1.5 text-center tabular-nums dark:border-zinc-800 ${c.late_days && !c.done ? "bg-rose-100 font-bold text-rose-700 dark:bg-rose-950/40" : ""}`}>
                              {editing ? (
                                <span className="inline-flex items-center gap-1">
                                  <input type="date" className="w-[7.5rem] rounded border border-zinc-300 bg-transparent px-1 py-0.5 dark:border-zinc-600" value={edit!.value} onChange={(e) => setEdit({ ...edit!, value: e.target.value })} />
                                  <button disabled={saving} onClick={saveDate} className="rounded bg-emerald-600 px-1.5 py-0.5 font-bold text-white">Save</button>
                                  <button onClick={() => setEdit(null)} className="px-1 text-zinc-500">×</button>
                                </span>
                              ) : (
                                <button type="button" disabled={c.done} title={c.done ? "Stage finished" : "Change the planned finish"} onClick={() => setEdit({ wo: r.wo_number, stage: c.stage, value: c.planned_end || "" })} className="group inline-flex items-center gap-1 disabled:cursor-default">
                                  {dm(c.planned_end)}{!c.done && <Pencil className="h-2.5 w-2.5 opacity-0 group-hover:opacity-60" />}
                                </button>
                              )}
                            </td>
                            <td className={`p-1.5 text-center tabular-nums ${c.done ? (c.late_days ? "bg-amber-100 font-bold text-amber-800 dark:bg-amber-950/40" : "bg-emerald-100 font-bold text-emerald-800 dark:bg-emerald-950/40") : ""}`}>{c.done ? dm(c.actual_end) : ""}</td>
                          </React.Fragment>
                        );
                      })}
                      <td className="border-l border-zinc-100 p-2 text-center align-top font-bold tabular-nums dark:border-zinc-800">{dmy(r.commitment_date)}</td>
                      <td className="p-2 text-center align-top tabular-nums">
                        <div>{dmy(r.completes_on)}</div>
                        {r.on_time === true && <div className="flex items-center justify-center gap-1 text-[11px] font-bold text-emerald-600"><CheckCircle2 className="h-3 w-3" /> on time</div>}
                        {r.on_time === false && <div className="flex items-center justify-center gap-1 text-[11px] font-bold text-rose-600"><AlertTriangle className="h-3 w-3" /> {r.slip_days} d late</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </AppShell>
  );
}
