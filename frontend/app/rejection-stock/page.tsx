"use client";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { AlertOctagon, AlertTriangle, ArrowRightLeft, CheckCircle2, Clock, Flame, Gavel, RefreshCw, Search, Send, X } from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import { Badge } from "@/app/components/ui/Badge";
import { api } from "@/lib/api";
import { ConversionModulePanel } from "@/app/components/conversion/ConversionModulePanel";
import { ConversionMappingPanel } from "@/app/components/conversion/ConversionMappingPanel";
import { DecisionDialog, DecisionLot } from "./DecisionDialog";

// Rejection Stock: lots the MRB rejected, reported to MMS, counted by Stores (GRN) and then DECIDED by the Planner:
//   Conversion -> a new work order is made from the pieces;   Melting -> the lot goes into MMS stock as rejected material for melting.
// The GRN is created in MMS and arrives through the MMS link. The Conversion Module and Conversion Part Mapping live in the other tabs.

interface LotRow {
  mrb_id: string;
  mrb_number: string;
  work_order_number: string | null;
  part_number: string | null;
  part_name: string | null;
  heat_number: string | null;
  pieces_notified: number;
  defect_code: string | null;
  reason: string | null;
  decided_by: string | null;
  notified_at: string | null;
  sent_to_mms: boolean;
  send_error: string | null;
  grn_status: "AWAITING_GRN" | "GRN_DONE";
  grn_number: string | null;
  pieces_received: number | null;
  weight_kg: string | null;
  difference: number | null;
  remarks: string | null;
  grn_by: string | null;
  grn_at: string | null;
  decision: "CONVERSION" | "MELTING" | null;
  decision_by: string | null;
  decided_at: string | null;
  decision_remarks: string | null;
  conversion_wo_number: string | null;
  destination_part_number: string | null;
  decision_note: string | null;
  decision_sent_to_mms: boolean | null;
  decision_send_error: string | null;
}

interface Summary {
  total: number;
  awaiting_grn: number;
  grn_done: number;
  not_sent_to_mms: number;
  to_decide: number;
  conversion: number;
  melting: number;
}

interface Payload {
  enabled: boolean;
  can_decide: boolean;
  summary: Summary;
  items: LotRow[];
}

type Filter = "ALL" | "AWAITING_GRN" | "TO_DECIDE" | "DECIDED";
type Section = "lots" | "conversion" | "mapping";

const TABS: { key: Filter; label: string }[] = [
  { key: "ALL", label: "All lots" },
  { key: "AWAITING_GRN", label: "Awaiting GRN" },
  { key: "TO_DECIDE", label: "Ready to decide" },
  { key: "DECIDED", label: "Decided" },
];

function fmtDate(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString(undefined, { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function fmtKg(v: string | null): string {
  if (v === null) return "—";
  const n = Number(v);
  return Number.isFinite(n) ? `${n.toLocaleString(undefined, { maximumFractionDigits: 4 })} kg` : "—";
}

function SummaryCard({ label, value, tone, icon }: { label: string; value: number | string; tone: string; icon: React.ReactNode }) {
  return (
    <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 flex items-center gap-3">
      <div className={`h-10 w-10 rounded-lg flex items-center justify-center ${tone}`}>{icon}</div>
      <div>
        <div className="text-2xl font-bold text-slate-900 dark:text-white leading-none">{value}</div>
        <div className="text-xs text-slate-500 dark:text-slate-400 mt-1">{label}</div>
      </div>
    </div>
  );
}

export default function RejectionStockPage() {
  const [data, setData] = useState<Payload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<Filter>("ALL");
  const [query, setQuery] = useState("");
  const [section, setSection] = useState<Section>("lots");
  const [deciding, setDeciding] = useState<DecisionLot | null>(null);
  const [toast, setToast] = useState("");
  const [resending, setResending] = useState(false);

  // the section can be opened by address (the old Conversion pages redirect here)
  useEffect(() => {
    const t = new URLSearchParams(window.location.search).get("tab");
    if (t === "conversion" || t === "mapping") setSection(t);
  }, []);
  const openSection = (next: Section) => {
    setSection(next);
    window.history.replaceState(null, "", next === "lots" ? "/rejection-stock" : `/rejection-stock?tab=${next}`);
  };

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    setError("");
    try {
      const res = await api.get<Payload>("/api/v1/rejection-stock");
      setData(res.data);
    } catch (e: unknown) {
      const err = e as { response?: { status?: number; data?: { detail?: string } } };
      setError(err.response?.status === 403 ? "You do not have access to Rejection Stock." : err.response?.data?.detail || "Could not load Rejection Stock.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(true), 30000);   // a GRN booked in MMS shows up without a manual refresh
    return () => clearInterval(timer);
  }, [load]);

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (data?.items ?? []).filter((r) => {
      if (tab === "AWAITING_GRN" && r.grn_status !== "AWAITING_GRN") return false;
      if (tab === "TO_DECIDE" && !(r.grn_status === "GRN_DONE" && r.decision === null)) return false;
      if (tab === "DECIDED" && r.decision === null) return false;
      if (!q) return true;
      return [r.mrb_number, r.work_order_number, r.part_number, r.part_name, r.heat_number, r.grn_number, r.defect_code, r.conversion_wo_number]
        .some((v) => (v ?? "").toLowerCase().includes(q));
    });
  }, [data, tab, query]);

  const s = data?.summary;
  const unsent = (s?.not_sent_to_mms ?? 0) + (data?.items.filter((r) => r.decision !== null && r.decision_sent_to_mms === false).length ?? 0);
  const canDecide = !!data?.can_decide;

  const resend = async () => {
    setResending(true);
    setError("");
    try {
      await api.post("/api/v1/rejection-stock/resend");
      await api.post("/api/v1/mms-link/notices/retry").catch(() => null);   // the lot notices themselves, if any are still waiting
      await load(true);
      setToast("Resent to MMS. Anything MMS could not take stays marked 'Not sent' with the reason.");
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } } };
      setError(err.response?.data?.detail || "Could not resend to MMS.");
    } finally {
      setResending(false);
    }
  };

  return (
    <AppShell>
      <div className="p-4 sm:p-6 lg:p-8 space-y-5 max-w-[1600px] mx-auto">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <AlertOctagon className="h-7 w-7 text-rose-500" />
              <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">Rejection Stock</h1>
            </div>
            <p className="text-sm text-slate-500 dark:text-slate-400 mt-1 max-w-3xl">
              Lots the Material Review Board rejected. Each lot is sent to MMS, where Stores counts it and books a rejection GRN. Once the GRN is
              done, the Planner decides: <strong>Conversion</strong> (a new work order) or <strong>Melting</strong> (MMS Stores issues it to the melting department).
            </p>
          </div>
          <div className="flex gap-2">
            {canDecide && unsent > 0 && (
              <button
                onClick={() => void resend()}
                disabled={resending}
                className="inline-flex items-center gap-2 rounded-lg border border-rose-300 dark:border-rose-500/40 bg-rose-50 dark:bg-rose-500/10 px-3 py-2 text-sm font-medium text-rose-700 dark:text-rose-300 hover:bg-rose-100 disabled:opacity-60"
              >
                <Send className="h-4 w-4" /> {resending ? "Sending…" : `Resend to MMS (${unsent})`}
              </button>
            )}
            <button
              onClick={() => void load()}
              disabled={loading}
              className="inline-flex items-center gap-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-3 py-2 text-sm font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-700 disabled:opacity-60"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} /> Refresh
            </button>
          </div>
        </div>

        {canDecide && (
          <div className="flex gap-1 rounded-lg bg-slate-100 dark:bg-slate-800 p-1 w-fit max-w-full overflow-x-auto" role="tablist" aria-label="Rejection Stock sections">
            {([["lots", "Rejected Lots"], ["conversion", "Work Order Conversion"], ["mapping", "Conversion Part Mapping"]] as [Section, string][]).map(([k, label]) => (
              <button
                key={k}
                role="tab"
                aria-selected={section === k}
                onClick={() => openSection(k)}
                className={`px-4 py-2 text-sm font-semibold rounded-md whitespace-nowrap transition ${
                  section === k ? "bg-white dark:bg-slate-700 text-slate-900 dark:text-white shadow-sm" : "text-slate-500 dark:text-slate-400 hover:text-slate-700"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        )}

        {toast && (
          <div role="status" className="rounded-lg border border-emerald-300 bg-emerald-50 dark:bg-emerald-500/10 dark:border-emerald-500/30 px-4 py-3 text-sm text-emerald-800 dark:text-emerald-300 flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" /> <span>{toast}</span>
            <button className="ml-auto" aria-label="Dismiss" onClick={() => setToast("")}><X className="h-4 w-4" /></button>
          </div>
        )}

        {data && !data.enabled && (
          <div className="rounded-lg border border-amber-300 bg-amber-50 dark:bg-amber-500/10 dark:border-amber-500/30 px-4 py-3 text-sm text-amber-800 dark:text-amber-300 flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" /> The MMS link is switched off, so new rejections are not being sent. Lots already sent are shown below.
          </div>
        )}
        {error && (
          <div role="alert" className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 dark:border-rose-500/30 px-4 py-3 text-sm text-rose-700 dark:text-rose-300">
            {error}
          </div>
        )}

        {section === "lots" && (<>
        <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
          <SummaryCard label="Rejected lots" value={s?.total ?? 0} tone="bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300" icon={<AlertOctagon className="h-5 w-5" />} />
          <SummaryCard label="Awaiting GRN in MMS" value={s?.awaiting_grn ?? 0} tone="bg-amber-100 dark:bg-amber-500/15 text-amber-600" icon={<Clock className="h-5 w-5" />} />
          <SummaryCard label="Ready to decide" value={s?.to_decide ?? 0} tone="bg-indigo-100 dark:bg-indigo-500/15 text-indigo-600" icon={<Gavel className="h-5 w-5" />} />
          <SummaryCard label="Converted / Melting" value={`${s?.conversion ?? 0} / ${s?.melting ?? 0}`} tone="bg-emerald-100 dark:bg-emerald-500/15 text-emerald-600" icon={<ArrowRightLeft className="h-5 w-5" />} />
          <SummaryCard label="Not yet sent to MMS" value={unsent} tone="bg-rose-100 dark:bg-rose-500/15 text-rose-600" icon={<Send className="h-5 w-5" />} />
        </div>

        <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 border-b border-slate-200 dark:border-slate-800">
            <div className="flex gap-1 rounded-lg bg-slate-100 dark:bg-slate-800 p-1">
              {TABS.map((t) => (
                <button
                  key={t.key}
                  onClick={() => setTab(t.key)}
                  className={`px-3 py-1.5 text-xs font-semibold rounded-md transition ${
                    tab === t.key ? "bg-white dark:bg-slate-700 text-slate-900 dark:text-white shadow-sm" : "text-slate-500 dark:text-slate-400 hover:text-slate-700"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>
            <div className="relative">
              <Search className="h-4 w-4 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search MRB, work order, part, heat, GRN…"
                className="pl-8 pr-3 py-1.5 text-sm rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 text-slate-900 dark:text-white w-72 max-w-full focus:outline-none focus:ring-1 focus:ring-rose-500"
              />
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wide text-slate-500 dark:text-slate-400 bg-slate-50 dark:bg-slate-800/50">
                  <th className="px-4 py-3 font-semibold">MRB / Work order</th>
                  <th className="px-4 py-3 font-semibold">Part · Heat</th>
                  <th className="px-4 py-3 font-semibold text-right">Rejected pcs</th>
                  <th className="px-4 py-3 font-semibold">Defect / reason</th>
                  <th className="px-4 py-3 font-semibold">Sent to MMS</th>
                  <th className="px-4 py-3 font-semibold">GRN</th>
                  <th className="px-4 py-3 font-semibold text-right">Counted pcs</th>
                  <th className="px-4 py-3 font-semibold text-right">Weight</th>
                  <th className="px-4 py-3 font-semibold">GRN date</th>
                  <th className="px-4 py-3 font-semibold">Decision</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {rows.length === 0 && (
                  <tr>
                    <td colSpan={10} className="px-4 py-12 text-center text-slate-500 dark:text-slate-400">
                      {loading ? "Loading…" : data && data.summary.total === 0 ? "No rejected lots have been reported to MMS yet." : "No lots match this filter."}
                    </td>
                  </tr>
                )}
                {rows.map((r) => (
                  <tr key={r.mrb_id} className="align-top hover:bg-slate-50 dark:hover:bg-slate-800/40">
                    <td className="px-4 py-3">
                      <div className="font-semibold text-slate-900 dark:text-white">{r.mrb_number}</div>
                      <div className="text-xs text-slate-500 dark:text-slate-400">{r.work_order_number ?? "—"}</div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="text-slate-800 dark:text-slate-200">{r.part_number ?? "—"}</div>
                      <div className="text-xs text-slate-500 dark:text-slate-400">{r.part_name ?? ""}{r.heat_number ? ` · ${r.heat_number}` : ""}</div>
                    </td>
                    <td className="px-4 py-3 text-right font-semibold text-slate-900 dark:text-white">{r.pieces_notified}</td>
                    <td className="px-4 py-3 max-w-[260px]">
                      <div className="text-slate-800 dark:text-slate-200">{r.defect_code ?? "—"}</div>
                      {r.reason && <div className="text-xs text-slate-500 dark:text-slate-400 break-words">{r.reason}</div>}
                    </td>
                    <td className="px-4 py-3">
                      {r.sent_to_mms ? (
                        <Badge variant="green" size="sm">Sent</Badge>
                      ) : (
                        <div>
                          <Badge variant="red" size="sm">Not sent</Badge>
                          {r.send_error && <div className="text-[11px] text-rose-600 dark:text-rose-400 mt-1 max-w-[200px] break-words">{r.send_error}</div>}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      {r.grn_status === "GRN_DONE" ? (
                        <div>
                          <Badge variant="green" size="sm">GRN done</Badge>
                          <div className="text-xs font-mono text-slate-600 dark:text-slate-300 mt-1">{r.grn_number}</div>
                        </div>
                      ) : (
                        <Badge variant="amber" size="sm">Awaiting GRN</Badge>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {r.pieces_received === null ? "—" : (
                        <div>
                          <span className="font-semibold text-slate-900 dark:text-white">{r.pieces_received}</span>
                          {r.difference ? <div className="text-[11px] text-rose-600 dark:text-rose-400">{r.difference} short</div> : null}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap">{fmtKg(r.weight_kg)}</td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      <div className="text-slate-800 dark:text-slate-200">{fmtDate(r.grn_at)}</div>
                      {r.grn_by && <div className="text-xs text-slate-500 dark:text-slate-400">{r.grn_by}</div>}
                      {r.remarks && <div className="text-xs text-slate-500 dark:text-slate-400 whitespace-normal max-w-[200px] break-words">{r.remarks}</div>}
                    </td>
                    <td className="px-4 py-3 min-w-[190px]">
                      {r.decision === "CONVERSION" ? (
                        <div>
                          <Badge variant="purple" size="sm"><ArrowRightLeft className="h-3 w-3" /> Conversion</Badge>
                          <div className="text-xs font-mono text-slate-700 dark:text-slate-300 mt-1">{r.conversion_wo_number}</div>
                          {r.destination_part_number && <div className="text-[11px] text-slate-500 dark:text-slate-400">to {r.destination_part_number}</div>}
                        </div>
                      ) : r.decision === "MELTING" ? (
                        <div>
                          <Badge variant="amber" size="sm"><Flame className="h-3 w-3" /> Melting</Badge>
                          <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-1">MMS Stores · rejected castings</div>
                        </div>
                      ) : r.grn_status === "GRN_DONE" ? (
                        canDecide ? (
                          <button
                            onClick={() => setDeciding(r)}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-indigo-500"
                          >
                            <Gavel className="h-3.5 w-3.5" /> Decide
                          </button>
                        ) : (
                          <span className="text-xs text-slate-500 dark:text-slate-400">Waiting for the Planner</span>
                        )
                      ) : (
                        <span className="text-xs text-slate-400">After the GRN</span>
                      )}
                      {r.decision && (
                        <div className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                          {r.decision_by ? `by ${r.decision_by}` : ""} {r.decided_at ? `· ${fmtDate(r.decided_at)}` : ""}
                          <div className={r.decision_sent_to_mms ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}>
                            {r.decision_sent_to_mms ? "✓ Sent to MMS" : `Not yet sent to MMS${r.decision_send_error ? ` — ${r.decision_send_error}` : ""}`}
                          </div>
                          {r.decision_note && <div className="whitespace-normal max-w-[260px] break-words">{r.decision_note}</div>}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        </>)}

        {section === "conversion" && canDecide && <ConversionModulePanel />}
        {section === "mapping" && canDecide && <ConversionMappingPanel />}
      </div>

      <DecisionDialog
        lot={deciding}
        onClose={() => setDeciding(null)}
        onDone={(message) => { setDeciding(null); setToast(message); void load(true); }}
      />
    </AppShell>
  );
}
