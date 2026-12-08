"use client";
import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/app/components/layout/AppShell";
import { downloadDispatchReportXlsx, getDispatchReport, DispatchReport } from "@/lib/api";
import { ArrowLeft, Download, RefreshCw, Truck } from "lucide-react";

const ctl = "rounded-md border border-slate-300 dark:border-zinc-600 bg-white dark:bg-zinc-900 text-slate-900 dark:text-zinc-100 [color-scheme:light] dark:[color-scheme:dark]";
const card = "rounded-lg border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-900";
const inr = (n: number) => "₹" + (n || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const MONTHS = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

type Tab = "ready" | "shipped" | "invoices" | "returns";

export default function DispatchReportsPage() {
  const today = iso(new Date());
  const [from, setFrom] = useState(today);
  const [to, setTo] = useState(today);
  const [rep, setRep] = useState<DispatchReport | null>(null);
  const [tab, setTab] = useState<Tab>("shipped");
  const [view, setView] = useState<"details" | "daily" | "monthly">("daily");
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  const [dl, setDl] = useState(false);

  const load = async () => {
    setLoading(true); setErr("");
    try { setRep(await getDispatchReport(from, to)); }
    catch (e: any) { setErr(e?.response?.data?.detail || "Could not load the report."); }
    finally { setLoading(false); }
  };
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [from, to]);

  const preset = (k: "today" | "7" | "month" | "lastmonth") => {
    const n = new Date();
    if (k === "today") { setFrom(iso(n)); setTo(iso(n)); }
    else if (k === "7") { const s = new Date(n); s.setDate(n.getDate() - 6); setFrom(iso(s)); setTo(iso(n)); }
    else if (k === "month") { setFrom(iso(new Date(n.getFullYear(), n.getMonth(), 1))); setTo(iso(n)); }
    else { setFrom(iso(new Date(n.getFullYear(), n.getMonth() - 1, 1))); setTo(iso(new Date(n.getFullYear(), n.getMonth(), 0))); }
  };
  const download = async () => { setDl(true); try { await downloadDispatchReportXlsx(from, to); } finally { setDl(false); } };

  const T = rep?.totals;
  const th = "text-left text-xs text-slate-500 dark:text-zinc-400";
  const tabs = useMemo(() => [
    { k: "shipped" as Tab, label: "Dispatched", n: T?.shipments ?? 0 },
    { k: "invoices" as Tab, label: "Invoices & Payments", n: T?.invoices ?? 0 },
    { k: "returns" as Tab, label: "Customer Returns", n: T?.returns ?? 0 },
    { k: "ready" as Tab, label: "Ready for Dispatch (now)", n: T?.ready_orders ?? 0 },
  ], [T]);

  return (
    <AppShell>
      <div className="space-y-5 max-w-7xl mx-auto pb-12 text-slate-800 dark:text-zinc-100">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <Link href="/dispatch" className="text-xs text-indigo-600 dark:text-indigo-300 inline-flex items-center gap-1 mb-1"><ArrowLeft className="h-3 w-3" /> Back to Dispatch Center</Link>
            <h1 className="text-2xl font-bold text-slate-900 dark:text-white flex items-center gap-2"><Truck className="h-6 w-6 text-emerald-500" /> Dispatch Center Dashboard</h1>
            <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1">Shipments, invoices and payments, customer returns and the ready queue. Download the Excel for the days or months you pick.</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {([["today", "Today"], ["7", "Last 7 days"], ["month", "This month"], ["lastmonth", "Last month"]] as const).map(([k, t]) => (
              <button key={k} onClick={() => preset(k)} className={`${ctl} px-3 py-1.5 text-xs font-semibold hover:bg-slate-50 dark:hover:bg-zinc-800`}>{t}</button>
            ))}
            <input type="date" value={from} max={to} onChange={(e) => e.target.value && setFrom(e.target.value)} className={`${ctl} px-2 py-1.5 text-sm`} />
            <span className="text-slate-400">to</span>
            <input type="date" value={to} min={from} onChange={(e) => e.target.value && setTo(e.target.value)} className={`${ctl} px-2 py-1.5 text-sm`} />
            <button onClick={load} className={`${ctl} p-2`} title="Refresh"><RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} /></button>
            <button onClick={download} disabled={dl} className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-60"><Download className="h-4 w-4" /> Excel</button>
          </div>
        </div>
        {err && <div className="rounded-md border border-rose-200 dark:border-rose-900/60 bg-rose-50 dark:bg-rose-950/40 p-3 text-sm text-rose-700 dark:text-rose-300">{err}</div>}

        {T && (
          <>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className={`${card} p-4`}><div className="text-xs text-slate-500 dark:text-zinc-400">Dispatched value</div><div className="text-2xl font-bold text-emerald-600">{inr(T.value)}</div><div className="text-[11px] text-slate-500 dark:text-zinc-400">{T.shipments} shipments · {T.pieces.toLocaleString("en-IN")} pcs</div></div>
              <div className={`${card} p-4`}><div className="text-xs text-slate-500 dark:text-zinc-400">Outstanding on these invoices</div><div className="text-2xl font-bold text-rose-600">{inr(T.outstanding)}</div><div className="text-[11px] text-slate-500 dark:text-zinc-400">billed {inr(T.billed)} · collected {inr(T.collected)}</div></div>
              <div className={`${card} p-4`}><div className="text-xs text-slate-500 dark:text-zinc-400">Payments received</div><div className="text-2xl font-bold">{inr(T.payments_received)}</div><div className="text-[11px] text-slate-500 dark:text-zinc-400">{T.payments_count} payment(s)</div></div>
              <div className={`${card} p-4`}><div className="text-xs text-slate-500 dark:text-zinc-400">Customer returns</div><div className="text-2xl font-bold">{T.returns}</div><div className="text-[11px] text-slate-500 dark:text-zinc-400">{T.returns_pieces} pcs · {inr(T.returns_value)}</div></div>
            </div>

            <div className="flex flex-wrap gap-2">
              {tabs.map((t) => (
                <button key={t.k} onClick={() => setTab(t.k)} className={`rounded-lg px-3 py-1.5 text-xs font-bold border ${tab === t.k ? "bg-indigo-600 text-white border-indigo-600" : "border-slate-300 dark:border-zinc-700 text-slate-600 dark:text-zinc-300"}`}>{t.label} ({t.n})</button>
              ))}
            </div>

            {tab === "shipped" && (
              <div className="space-y-3">
                <div className="flex gap-2">
                  {(["daily", "monthly", "details"] as const).map((v) => (
                    <button key={v} onClick={() => setView(v)} className={`rounded-md px-2.5 py-1 text-[11px] font-bold border ${view === v ? "bg-slate-800 dark:bg-zinc-200 text-white dark:text-zinc-900 border-transparent" : "border-slate-300 dark:border-zinc-700 text-slate-600 dark:text-zinc-300"}`}>{v === "daily" ? "By day" : v === "monthly" ? "By month" : "Every shipment"}</button>
                  ))}
                </div>
                <div className={`${card} overflow-x-auto`}>
                  {view === "daily" && (<table className="w-full text-sm"><thead><tr className={th}><th className="px-4 py-2">Date</th><th className="text-right">Shipments</th><th className="text-right">Pieces</th><th className="px-4 text-right">Value</th></tr></thead><tbody>
                    {rep!.daily.length === 0 && <tr><td colSpan={4} className="px-4 py-4 text-slate-500 dark:text-zinc-400">Nothing dispatched in this period.</td></tr>}
                    {rep!.daily.map((d) => <tr key={d.day} className="border-t border-slate-100 dark:border-zinc-800"><td className="px-4 py-2">{d.day}</td><td className="text-right">{d.shipments}</td><td className="text-right">{d.pieces}</td><td className="px-4 text-right font-medium">{inr(d.value)}</td></tr>)}</tbody></table>)}
                  {view === "monthly" && (<table className="w-full text-sm"><thead><tr className={th}><th className="px-4 py-2">Month</th><th className="text-right">Shipments</th><th className="text-right">Pieces</th><th className="px-4 text-right">Value</th></tr></thead><tbody>
                    {rep!.monthly.length === 0 && <tr><td colSpan={4} className="px-4 py-4 text-slate-500 dark:text-zinc-400">Nothing dispatched in this period.</td></tr>}
                    {rep!.monthly.map((m) => <tr key={`${m.year}-${m.month}`} className="border-t border-slate-100 dark:border-zinc-800"><td className="px-4 py-2">{MONTHS[m.month]} {m.year}</td><td className="text-right">{m.shipments}</td><td className="text-right">{m.pieces}</td><td className="px-4 text-right font-medium">{inr(m.value)}</td></tr>)}</tbody></table>)}
                  {view === "details" && (<table className="w-full text-sm"><thead><tr className={th}><th className="px-4 py-2">Date</th><th>Invoice</th><th>Work order</th><th>Customer</th><th>Part</th><th className="text-right">Pcs</th><th className="text-right">Value</th><th className="px-4">Payment</th></tr></thead><tbody>
                    {rep!.shipments.length === 0 && <tr><td colSpan={8} className="px-4 py-4 text-slate-500 dark:text-zinc-400">Nothing dispatched in this period.</td></tr>}
                    {rep!.shipments.map((s, i) => <tr key={i} className="border-t border-slate-100 dark:border-zinc-800"><td className="px-4 py-2 whitespace-nowrap">{s.day}</td><td className="font-mono">{s.invoice_number}</td><td className="font-mono">{s.wo_number}</td><td>{s.customer}</td><td>{s.part_number}</td><td className="text-right">{s.qty}</td><td className="text-right font-medium">{inr(s.value)}</td><td className="px-4">{s.payment_status}</td></tr>)}</tbody></table>)}
                </div>
              </div>
            )}

            {tab === "invoices" && (
              <div className={`${card} overflow-x-auto`}><table className="w-full text-sm"><thead><tr className={th}><th className="px-4 py-2">Date</th><th>Invoice</th><th>Customer</th><th>Work orders</th><th className="text-right">Amount</th><th className="text-right">Collected</th><th className="text-right">Outstanding</th><th className="px-4">Status</th></tr></thead><tbody>
                {rep!.invoices.length === 0 && <tr><td colSpan={8} className="px-4 py-4 text-slate-500 dark:text-zinc-400">No invoices shipped in this period.</td></tr>}
                {rep!.invoices.map((v) => <tr key={v.invoice_number} className="border-t border-slate-100 dark:border-zinc-800"><td className="px-4 py-2 whitespace-nowrap">{v.day}</td><td className="font-mono">{v.invoice_number}</td><td>{v.customer}</td><td className="font-mono text-xs">{v.work_orders}</td><td className="text-right">{inr(v.amount)}</td><td className="text-right">{inr(v.paid)}</td><td className="text-right font-medium text-rose-600">{inr(v.outstanding)}</td><td className="px-4">{v.status}</td></tr>)}</tbody></table></div>
            )}

            {tab === "returns" && (
              <div className={`${card} overflow-x-auto`}><table className="w-full text-sm"><thead><tr className={th}><th className="px-4 py-2">Date</th><th>Return</th><th>Customer</th><th>Invoice</th><th>Part</th><th className="text-right">Pcs</th><th className="text-right">Value</th><th className="px-4">Reason</th></tr></thead><tbody>
                {rep!.returns.length === 0 && <tr><td colSpan={8} className="px-4 py-4 text-slate-500 dark:text-zinc-400">No customer returns in this period.</td></tr>}
                {rep!.returns.map((r) => <tr key={r.return_number} className="border-t border-slate-100 dark:border-zinc-800"><td className="px-4 py-2 whitespace-nowrap">{r.day}</td><td className="font-mono">{r.return_number}</td><td>{r.customer}</td><td className="font-mono">{r.invoice_number || "-"}</td><td>{r.part_number}</td><td className="text-right">{r.qty}</td><td className="text-right font-medium">{inr(r.value)}</td><td className="px-4 max-w-[280px] truncate" title={r.reason}>{r.reason}</td></tr>)}</tbody></table></div>
            )}

            {tab === "ready" && (
              <div className={`${card} overflow-x-auto`}><table className="w-full text-sm"><thead><tr className={th}><th className="px-4 py-2">Work order</th><th>Customer</th><th>PO</th><th>Part</th><th className="text-right">Order qty</th><th className="text-right">Ready</th><th className="text-right">Shipped</th><th className="px-4 text-right">Ready value</th></tr></thead><tbody>
                {rep!.ready.length === 0 && <tr><td colSpan={8} className="px-4 py-4 text-slate-500 dark:text-zinc-400">Nothing is waiting in the dispatch queue.</td></tr>}
                {rep!.ready.map((q) => <tr key={q.wo_number} className="border-t border-slate-100 dark:border-zinc-800"><td className="px-4 py-2 font-mono">{q.wo_number}</td><td>{q.customer}</td><td>{q.customer_po}</td><td>{q.part_number}</td><td className="text-right">{q.order_qty}</td><td className="text-right font-medium text-emerald-600">{q.ready}</td><td className="text-right">{q.shipped}</td><td className="px-4 text-right">{inr(q.value)}</td></tr>)}</tbody></table></div>
            )}
          </>
        )}
      </div>
    </AppShell>
  );
}
