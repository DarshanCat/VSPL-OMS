"use client";

import React, { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock, Loader2, Send } from "lucide-react";
import { F1OutcomeBoard, F1OutcomeHeat, F1OutcomeWO, getF1Outcomes, saveF1Remark } from "@/lib/api";

const BADGE: Record<string, string> = {
  DONE: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300",
  NOT_DONE: "bg-rose-100 text-rose-800 dark:bg-rose-950/60 dark:text-rose-300",
  PENDING: "bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300",
};
const LABEL: Record<string, string> = { DONE: "Done", NOT_DONE: "Not done", PENDING: "Not yet" };

function HeatRow({ setupNumber, wo, h, onSaved }: { setupNumber: string; wo: F1OutcomeWO; h: F1OutcomeHeat; onSaved: () => void }) {
  const [text, setText] = useState(h.remarks || "");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { setText(h.remarks || ""); }, [h.remarks]);

  const save = async () => {
    setSaving(true); setErr(""); setMsg("");
    try {
      const r = await saveF1Remark(setupNumber, wo.wo_number, h.heat_number, text);
      setMsg(r.notified ? "Saved. PPC and Sales have been notified." : "Saved.");
      onSaved();
    } catch (e: any) {
      setErr(String(e?.response?.data?.detail || e?.message || "Could not save the remark."));
    } finally { setSaving(false); }
  };

  const changed = text.trim() !== (h.remarks || "").trim();
  return (
    <div className="grid grid-cols-1 md:grid-cols-[170px_1fr] gap-2 border-t border-zinc-100 dark:border-zinc-800 py-2.5">
      <div className="flex md:flex-col items-start gap-1.5">
        <span className="font-mono text-xs font-bold text-zinc-800 dark:text-zinc-200">Heat {h.heat_number}</span>
        <span className={`rounded-full px-2 py-0.5 text-[10px] font-extrabold uppercase ${BADGE[h.status]}`}>{LABEL[h.status]}</span>
        <span className="text-[10px] text-zinc-400">{h.f1_qty} pcs at F1</span>
      </div>
      {h.status === "DONE" ? (
        <p className="text-xs text-emerald-700 dark:text-emerald-400 self-center">Done at F1. {h.remarks ? `Earlier remark: ${h.remarks}` : ""}</p>
      ) : (
        <div className="space-y-1.5">
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={2} maxLength={2000}
            placeholder={h.status === "NOT_DONE" ? "Why was this heat not done? (pouring not done, no mould, furnace down...)" : "Optional now: a note on this heat. It goes to PPC and Sales once the setup day is over."}
            className={`w-full rounded-lg border bg-white dark:bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-orange-500 ${h.status === "NOT_DONE" && !h.remarks ? "border-rose-300 dark:border-rose-800" : "border-zinc-200 dark:border-zinc-800"}`} />
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" onClick={save} disabled={saving || !changed || text.trim().length < 3}
              className="inline-flex items-center gap-1.5 rounded-lg bg-orange-600 hover:bg-orange-500 disabled:opacity-40 px-3 py-1.5 text-[11px] font-bold text-white">
              {saving ? <Loader2 className="h-3 w-3 animate-spin" /> : <Send className="h-3 w-3" />} Save remark
            </button>
            {h.remarks_by && <span className="text-[10px] text-zinc-400">by {h.remarks_by}{h.remarks_at ? `, ${new Date(h.remarks_at).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}` : ""}</span>}
            {msg && <span className="text-[11px] font-semibold text-emerald-700 dark:text-emerald-400">{msg}</span>}
            {err && <span className="text-[11px] font-semibold text-rose-600">{err}</span>}
          </div>
        </div>
      )}
    </div>
  );
}

/** F1 outcome of a setup, heat by heat: what is done is shown, what is not done asks PPC for a remark. */
export function F1OutcomePanel({ setupNumber }: { setupNumber: string }) {
  const [data, setData] = useState<F1OutcomeBoard | null>(null);
  const [err, setErr] = useState("");
  const load = useCallback(() => {
    getF1Outcomes(setupNumber).then((d) => { setData(d); setErr(""); })
      .catch((e: any) => setErr(String(e?.response?.data?.detail || e?.message || "Could not load the F1 outcome.")));
  }, [setupNumber]);
  useEffect(() => { load(); }, [load]);

  if (err) return <div className="rounded-xl border border-rose-200 bg-rose-50 dark:border-rose-900 dark:bg-rose-950/40 p-3 text-xs text-rose-700 dark:text-rose-300">{err}</div>;
  if (!data) return <div className="flex items-center gap-2 p-4 text-xs text-zinc-500"><Loader2 className="h-4 w-4 animate-spin" /> Checking F1...</div>;
  if (data.work_orders.length === 0) return null;
  const c = data.counts;

  return (
    <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-4 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-extrabold text-zinc-900 dark:text-zinc-50">F1 outcome by heat</h2>
        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-100 dark:bg-emerald-950/60 px-2.5 py-0.5 text-[11px] font-extrabold text-emerald-800 dark:text-emerald-300"><CheckCircle2 className="h-3 w-3" /> {c.done} done</span>
        {c.not_done > 0 && <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 dark:bg-rose-950/60 px-2.5 py-0.5 text-[11px] font-extrabold text-rose-800 dark:text-rose-300"><AlertTriangle className="h-3 w-3" /> {c.not_done} not done</span>}
        {c.remark_missing > 0 && <span className="rounded-full border border-rose-300 px-2.5 py-0.5 text-[11px] font-extrabold text-rose-700 dark:text-rose-300">{c.remark_missing} need a remark</span>}
        {c.pending > 0 && <span className="inline-flex items-center gap-1 rounded-full bg-zinc-100 dark:bg-zinc-800 px-2.5 py-0.5 text-[11px] font-extrabold text-zinc-600 dark:text-zinc-300"><Clock className="h-3 w-3" /> {c.pending} not yet</span>}
        <span className="ml-auto text-[11px] text-zinc-400">{data.setup.day_over ? "Setup day is over: heats without F1 entries count as not done." : "Setup day is not over yet."}</span>
      </div>
      <p className="text-[11px] text-zinc-500 dark:text-zinc-400">Done follows the F1 production entries of each heat. For a heat that is not done, write why; PPC and Sales get a bell notification.</p>
      <div className="space-y-3">
        {data.work_orders.map((wo) => (
          <div key={wo.wo_number} className="rounded-xl border border-zinc-200 dark:border-zinc-800 px-3 pt-2.5">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 pb-1.5">
              <span className="font-mono text-sm font-extrabold text-orange-700 dark:text-orange-400">{wo.wo_number}</span>
              <span className="text-xs text-zinc-600 dark:text-zinc-300">{[wo.customer, wo.part, wo.qty != null ? `${wo.qty} pcs` : null, wo.due ? `due ${wo.due}` : null].filter(Boolean).join(" · ")}</span>
            </div>
            {wo.heats.map((h) => <HeatRow key={h.heat_number} setupNumber={setupNumber} wo={wo} h={h} onSaved={load} />)}
          </div>
        ))}
      </div>
    </div>
  );
}
