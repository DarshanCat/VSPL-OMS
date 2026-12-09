"use client";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Loader2, RefreshCw, Search, Send, X } from "lucide-react";
import {
  approveDcIntent, cancelDcIntent, cancelDcTripWithDc, canCancelDcTrip, closeShortDcIntent, DcIntent, DcIntentStatus, listDcIntents, planningErrorText, resendDcIntent,
} from "@/lib/api";

// Vendor Tracking: dispatches sent to vendors through DC Software. The gate sends pieces and a receive gate (Production
// Entry); everything else comes from DC Software and is followed here:
// Requested -> DC created -> Outside -> Inside -> Received at gate -> MRB done -> SCM approved.

const STEPS: { key: DcIntentStatus; label: string; at: keyof DcIntent }[] = [
  { key: "PLANNED", label: "Requested", at: "planned_at" },
  { key: "DC_CREATED", label: "DC created", at: "dc_created_at" },
  { key: "AT_VENDOR", label: "Outside", at: "out_at" },
  { key: "SECURITY_IN", label: "Inside", at: "security_in_at" },
  { key: "RECEIVED", label: "Received", at: "received_at" },
  { key: "MRB_DONE", label: "MRB done", at: "mrb_done_at" },
  { key: "APPROVED", label: "SCM approved", at: "approved_at" },
];

const dt = (iso?: string | null) => {
  if (!iso) return "";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? "" : d.toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
};

// MRB position of a dispatch, for SCM: clear (every review of the returned pieces is decided), pending (pieces are back at
// the gate and MRB has not finished), or not applicable / not back yet.
type MrbKey = "CLEAR" | "PENDING" | "NA" | "WAITING";
function mrbOf(i: DcIntent): { key: MrbKey; label: string; cls: string } | null {
  if (i.status === "CANCELLED") return null;
  if (i.status === "MRB_DONE" || i.status === "APPROVED") {
    return i.mrb_applicable
      ? { key: "CLEAR", label: "MRB clear", cls: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300" }
      : { key: "NA", label: "No MRB needed", cls: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300" };
  }
  if (i.status === "RECEIVED") {
    return i.mrb_applicable
      ? { key: "PENDING", label: "MRB pending", cls: "bg-amber-100 text-amber-800 dark:bg-amber-950/50 dark:text-amber-300" }
      : { key: "NA", label: "No MRB needed", cls: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-300" };
  }
  return { key: "WAITING", label: "Not back yet", cls: "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300" };
}

function Progress({ i }: { i: DcIntent }) {
  if (i.status === "CANCELLED") {
    return <span className="rounded-md bg-zinc-200 dark:bg-zinc-800 px-2 py-0.5 text-[10px] font-bold uppercase text-zinc-600 dark:text-zinc-300" title={i.cancel_reason || ""}>Cancelled</span>;
  }
  const at = STEPS.findIndex((s) => s.key === i.status);
  return (
    <ol className="flex items-start gap-0.5" aria-label={`Status: ${i.status}`}>
      {STEPS.map((s, idx) => {
        const done = idx <= at;
        const when = dt(i[s.at] as string | null);
        return (
          <li key={s.key} className="flex flex-col items-center w-[58px] text-center" title={when ? `${s.label}: ${when}` : s.label}>
            <span className={`flex h-5 w-5 items-center justify-center rounded-full border text-[10px] font-bold ${
              done ? "bg-emerald-600 border-emerald-600 text-white" : "border-zinc-300 dark:border-zinc-700 text-zinc-400"}`}>
              {done ? <Check className="h-3 w-3" /> : idx + 1}
            </span>
            <span className={`mt-0.5 text-[9px] leading-tight ${idx === at ? "font-extrabold text-zinc-900 dark:text-zinc-100" : done ? "text-zinc-600 dark:text-zinc-300" : "text-zinc-400"}`}>{s.label}</span>
            {when && <span className="text-[8px] text-zinc-400 leading-tight">{when}</span>}
          </li>
        );
      })}
    </ol>
  );
}

export function DcDispatchesPanel() {
  const [tab, setTab] = useState<"OPEN" | "APPROVED" | "CANCELLED" | "ALL">("OPEN");
  const [rows, setRows] = useState<DcIntent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [ask, setAsk] = useState<{ kind: "cancel" | "cancel-dc" | "short"; row: DcIntent } | null>(null);
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [mrbFilter, setMrbFilter] = useState<"ALL" | "PENDING" | "CLEAR">("ALL");

  // Search across work order, part, DC number, vendor, process, gates and status. Every word typed must match.
  const shown = useMemo(() => {
    const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const base = mrbFilter === "ALL" ? rows : rows.filter((i) => {
      const k = mrbOf(i)?.key;
      return mrbFilter === "PENDING" ? k === "PENDING" : k === "CLEAR" || k === "NA";
    });
    if (words.length === 0) return base;
    return base.filter((i) => {
      const hay = [i.wo_number, i.part_number, i.dc_number, i.vendor_name, i.process_name, i.stage, i.target_return_stage, i.status, String(i.qty)]
        .filter(Boolean).join(" ").toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  }, [rows, q, mrbFilter]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows(await listDcIntents(tab));
      setError("");
    } catch (e: any) {
      setError(planningErrorText(e, "Could not load the DC Software dispatches."));
    } finally {
      setLoading(false);
    }
  }, [tab]);
  useEffect(() => { load(); }, [load]);
  // follow a dispatch while it moves through DC Software
  useEffect(() => {
    const t = setInterval(() => { listDcIntents(tab).then(setRows).catch(() => {}); }, 15000);
    return () => clearInterval(t);
  }, [tab]);

  const run = async (key: string, fn: () => Promise<DcIntent | void>, ok: string) => {
    setBusy(key); setError(""); setNotice("");
    try { await fn(); setNotice(ok); await load(); } catch (e: any) { setError(planningErrorText(e, "That did not work.")); } finally { setBusy(null); }
  };

  const confirm = async () => {
    if (!ask) return;
    const { kind, row } = ask;
    const reason = why.trim();
    setAsk(null); setWhy("");
    await run(`${kind}-${row.id}`,
      () => (kind === "cancel" ? cancelDcIntent(row.id, reason) : kind === "cancel-dc" ? cancelDcTripWithDc(row.id, reason) : closeShortDcIntent(row.id, reason)),
      kind === "cancel" ? `Cancelled ${row.wo_number}. The pieces are back at ${row.stage}.`
        : kind === "cancel-dc" ? `Cancelled the trip of ${row.wo_number} and removed DC ${row.dc_number}. The pieces are back at ${row.stage}.`
        : `Closed the ${row.missing_qty} missing pieces of ${row.wo_number} as scrap.`);
  };

  const inputCls = "w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 px-3 py-2 text-sm text-zinc-900 dark:text-zinc-100";
  return (
    <section className="rounded-2xl border border-purple-200 dark:border-purple-900/60 bg-white dark:bg-zinc-900 shadow-sm" aria-label="Dispatches through DC Software">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-3.5">
        <div>
          <h2 className="text-sm font-extrabold text-zinc-900 dark:text-zinc-100 flex items-center gap-1.5"><Send className="h-4 w-4 text-purple-600" /> Sent through DC Software</h2>
          <p className="text-[11px] text-zinc-500 dark:text-zinc-400">
            The gate sends pieces and a receive gate from Production Entry. Stores make the DC; this follows it to MRB and your approval.
          </p>
        </div>
        <div className="flex items-center gap-1 text-xs font-bold">
          {(["OPEN", "APPROVED", "CANCELLED", "ALL"] as const).map((t) => (
            <button key={t} type="button" onClick={() => setTab(t)}
              className={`rounded-lg px-2.5 py-1.5 ${tab === t ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900" : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800"}`}>
              {t === "OPEN" ? "In progress" : t === "APPROVED" ? "Approved" : t === "CANCELLED" ? "Cancelled" : "All"}
            </button>
          ))}
          <button type="button" onClick={load} aria-label="Refresh" className="rounded-lg border border-zinc-200 dark:border-zinc-700 p-1.5 hover:bg-zinc-100 dark:hover:bg-zinc-800">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          </button>
        </div>
      </div>

      <div className="px-4 pt-3 flex flex-wrap items-center gap-3">
        <div className="relative w-full max-w-sm">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search WO, part, DC no, vendor, gate..." aria-label="Search dispatches"
            className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 py-2 pl-9 pr-8 text-sm text-zinc-900 dark:text-zinc-100" />
          {q && (
            <button type="button" aria-label="Clear search" onClick={() => setQ("")} className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-zinc-400 hover:text-zinc-700">
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        <div className="flex items-center gap-1 text-xs font-bold" role="group" aria-label="Filter by MRB">
          {(["ALL", "PENDING", "CLEAR"] as const).map((f) => (
            <button key={f} type="button" onClick={() => setMrbFilter(f)}
              className={`rounded-lg px-2.5 py-1.5 ${mrbFilter === f ? "bg-purple-600 text-white" : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800"}`}>
              {f === "ALL" ? "All MRB" : f === "PENDING" ? "MRB pending" : "MRB clear"}
            </button>
          ))}
        </div>
        {(q.trim() || mrbFilter !== "ALL") && <span className="text-[11px] font-semibold text-zinc-500">Showing {shown.length} of {rows.length}</span>}
      </div>

      {error && (
        <div className="mx-4 mt-3 flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-900 dark:bg-rose-950/40 p-2.5 text-xs font-semibold text-rose-700 dark:text-rose-300" role="alert">
          <AlertTriangle className="h-4 w-4 shrink-0" /> <span className="flex-1">{error}</span>
          <button type="button" aria-label="Dismiss" onClick={() => setError("")}><X className="h-3.5 w-3.5" /></button>
        </div>
      )}
      {notice && (
        <div className="mx-4 mt-3 flex items-start justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50 dark:border-emerald-900 dark:bg-emerald-950/40 p-2.5 text-xs font-semibold text-emerald-800 dark:text-emerald-300">
          <span>{notice}</span><button type="button" aria-label="Dismiss" onClick={() => setNotice("")}><X className="h-3.5 w-3.5" /></button>
        </div>
      )}

      <div className="overflow-x-auto p-4">
        <table className="w-full min-w-[1140px] text-left text-xs">
          <thead>
            <tr className="border-b border-zinc-200 dark:border-zinc-800 text-[10px] font-extrabold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
              <th className="py-2 pr-3">Work order</th>
              <th className="py-2 px-3">Gate</th>
              <th className="py-2 px-3 text-right">Pieces</th>
              <th className="py-2 px-3">Vendor / process</th>
              <th className="py-2 px-3">DC</th>
              <th className="py-2 px-3">MRB</th>
              <th className="py-2 px-3">Progress</th>
              <th className="py-2 pl-3" />
            </tr>
          </thead>
          <tbody>
            {shown.length === 0 ? (
              <tr><td colSpan={8} className="py-8 text-center text-zinc-500">
                {loading ? "Loading..." : rows.length > 0 ? "No dispatch matches your search or filter." : "Nothing here yet. Send pieces to a vendor from Production Entry, At Vendor."}
              </td></tr>
            ) : shown.map((i) => (
              <tr key={i.id} className="border-b border-zinc-100 dark:border-zinc-800/60 last:border-0 align-top">
                <td className="py-3 pr-3">
                  <div className="font-mono font-extrabold text-zinc-900 dark:text-zinc-100">{i.wo_number}</div>
                  <div className="text-[10px] text-zinc-400">{i.part_number}</div>
                </td>
                <td className="py-3 px-3 whitespace-nowrap">
                  <span className="font-mono font-bold">{i.stage}</span> <span className="text-zinc-400">→</span>{" "}
                  <span className="font-mono font-bold text-purple-700 dark:text-purple-300" title="Receive at gate">{i.target_return_stage}</span>
                </td>
                <td className="py-3 px-3 text-right font-mono font-bold">
                  {i.qty}
                  {i.received_qty > 0 && <div className="text-[10px] font-normal text-emerald-600">{i.received_qty} counted</div>}
                  {i.missing_qty > 0 && <div className="text-[10px] font-semibold text-amber-600">{i.missing_qty} missing</div>}
                </td>
                <td className="py-3 px-3">
                  {i.vendor_name ? <div className="font-semibold text-zinc-800 dark:text-zinc-100">{i.vendor_name}</div> : <div className="text-zinc-400">waiting for Stores</div>}
                  <div className="text-[10px] text-zinc-500">{i.process_name || ""}</div>
                </td>
                <td className="py-3 px-3 font-mono">
                  {i.dc_number || <span className="text-zinc-400">not created yet</span>}
                  {i.status === "PLANNED" && (
                    i.dc_notify_error
                      ? <div className="mt-1 text-[10px] font-semibold text-rose-600" title={i.dc_notify_error}>DC Software not reached</div>
                      : <div className="mt-1 text-[10px] text-zinc-400">sent to DC Software</div>
                  )}
                  {i.outbound_pending > 0 && <div className="mt-1 text-[10px] font-semibold text-amber-600" title={i.outbound_error || ""}>{i.outbound_pending} message waiting for DC</div>}
                  {i.status === "MRB_DONE" && <div className="mt-1 text-[10px] font-sans text-zinc-500">Good {i.reviewed_ok}{i.reviewed_reject ? ` · rej ${i.reviewed_reject}` : ""}{i.reviewed_scrap ? ` · scrap ${i.reviewed_scrap}` : ""}</div>}
                </td>
                <td className="py-3 px-3">
                  {(() => { const m = mrbOf(i); return m ? <span className={`inline-block whitespace-nowrap rounded-md px-2 py-0.5 text-[10px] font-bold ${m.cls}`}>{m.label}</span> : null; })()}
                </td>
                <td className="py-3 px-3"><Progress i={i} /></td>
                <td className="py-3 pl-3 text-right whitespace-nowrap">
                  <div className="flex flex-col items-end gap-1">
                    {i.status === "MRB_DONE" && (
                      <button type="button" disabled={busy === `ok-${i.id}` || i.missing_qty > 0}
                        title={i.missing_qty > 0 ? "Close the missing pieces first" : "Approve the returned work"}
                        onClick={() => run(`ok-${i.id}`, () => approveDcIntent(i.id), `Approved ${i.wo_number}. DC Software moves on.`)}
                        className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 px-2.5 py-1 text-[10px] font-bold text-white">
                        {busy === `ok-${i.id}` && <Loader2 className="h-3 w-3 animate-spin" />} Approve
                      </button>
                    )}
                    {i.missing_qty > 0 && (
                      <button type="button" onClick={() => { setAsk({ kind: "short", row: i }); setWhy(""); }}
                        className="rounded-lg border border-amber-300 text-amber-700 dark:border-amber-800 dark:text-amber-300 px-2.5 py-1 text-[10px] font-bold hover:bg-amber-50 dark:hover:bg-amber-950/40">Close {i.missing_qty} short</button>
                    )}
                    {(i.dc_notify_error || i.outbound_pending > 0) && i.status !== "CANCELLED" && (
                      <button type="button" onClick={() => run(`re-${i.id}`, () => resendDcIntent(i.id), "Sent to DC Software again.")}
                        className="rounded-lg border border-zinc-200 dark:border-zinc-700 px-2.5 py-1 text-[10px] font-bold hover:bg-zinc-100 dark:hover:bg-zinc-800">Resend</button>
                    )}
                    {i.cancellable_with_dc && canCancelDcTrip() && (
                      <button type="button" onClick={() => { setAsk({ kind: "cancel-dc", row: i }); setWhy(""); }}
                        title="Nothing has been received. Cancels the trip and deletes its DC."
                        className="rounded-lg border border-rose-300 dark:border-rose-800 px-2.5 py-1 text-[10px] font-bold text-rose-700 hover:bg-rose-50 dark:hover:bg-rose-950/40">Cancel trip</button>
                    )}
                    {i.status === "PLANNED" && (
                      <button type="button" onClick={() => { setAsk({ kind: "cancel", row: i }); setWhy(""); }}
                        className="rounded-lg border border-zinc-200 dark:border-zinc-700 px-2.5 py-1 text-[10px] font-bold text-rose-700 hover:bg-rose-50 dark:hover:bg-rose-950/40">Cancel</button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {ask && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true" aria-label={ask.kind === "short" ? "Close missing pieces" : ask.kind === "cancel-dc" ? "Cancel trip and delete DC" : "Cancel dispatch"}>
          <div className="w-full max-w-sm rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-5 space-y-3 shadow-xl">
            <h3 className="text-sm font-extrabold text-zinc-900 dark:text-zinc-100">
              {ask.kind === "cancel" ? `Cancel ${ask.row.wo_number}?` : ask.kind === "cancel-dc" ? `Cancel the trip and delete DC ${ask.row.dc_number}?` : `Close ${ask.row.missing_qty} missing pieces of ${ask.row.wo_number}?`}
            </h3>
            <p className="text-[11px] text-zinc-500">
              {ask.kind === "cancel" ? "Only possible before Stores create the DC. The pieces go back to the gate."
                : ask.kind === "cancel-dc" ? `This will DELETE DC ${ask.row.dc_number} in DC Software and cancel the trip. The ${ask.row.qty} pieces go back to ${ask.row.stage}. It only works while nothing has been received and the DC has not been dispatched; otherwise nothing changes. A reason is required.`
                : "They are counted as scrap on the trip. A reason is required."}
            </p>
            <input value={why} onChange={(e) => setWhy(e.target.value)} placeholder="Reason" maxLength={500} className={inputCls} aria-label="Reason" autoFocus />
            <div className="flex items-center gap-2">
              <button type="button" onClick={confirm} disabled={why.trim().length < 3} className="rounded-xl bg-rose-600 hover:bg-rose-500 disabled:opacity-60 px-4 py-2 text-xs font-bold text-white">
                {ask.kind === "cancel" ? "Cancel dispatch" : ask.kind === "cancel-dc" ? "Cancel trip and delete DC" : "Close as scrap"}
              </button>
              <button type="button" onClick={() => setAsk(null)} className="rounded-xl px-3 py-2 text-xs font-bold text-zinc-600 dark:text-zinc-400 hover:bg-zinc-100 dark:hover:bg-zinc-800">Keep it</button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
