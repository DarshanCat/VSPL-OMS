"use client";
import React, { useEffect, useState } from "react";
import { AppShell } from "@/app/components/layout/AppShell";
import { getCurrentUser, saWoApply, saWoState, SAWoResult, SAWoState } from "@/lib/api";
import { ShieldCheck, Search, AlertTriangle, CheckCircle2, ArrowRightLeft } from "lucide-react";

const errText = (e: any) => (typeof e?.response?.data?.detail === "string" ? e.response.data.detail : e?.message || "Request failed");
const label = (t: string) => (t === "BSR_READY" ? "BSR (ready for dispatch)" : t);

export default function WorkOrderControlPage() {
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [q, setQ] = useState("");
  const [st, setSt] = useState<SAWoState | null>(null);
  const [mode, setMode] = useState<"place" | "set_quantity">("place");
  const [target, setTarget] = useState("");
  const [qty, setQty] = useState("");
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState<SAWoResult | null>(null);
  const [done, setDone] = useState<SAWoResult | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { getCurrentUser().then((u) => setAllowed(!!u.is_super_admin)).catch(() => setAllowed(false)); }, []);

  const load = async (wo = q) => {
    setErr(""); setPreview(null); setDone(null);
    if (!wo.trim()) return;
    try {
      const s = await saWoState(wo.trim().toUpperCase().startsWith("WO-") ? wo.trim().toUpperCase() : `WO-${wo.trim()}`);
      setSt(s); setTarget(s.targets[0]); setQty(String(s.quantity)); setReason("");
    } catch (e) { setSt(null); setErr(errText(e)); }
  };

  const run = async (dry: boolean) => {
    if (!st) return;
    setBusy(true); setErr("");
    try {
      const r = await saWoApply(st.wo_number, {
        action: mode, reason, expected_version: st.version, dry_run: dry,
        ...(mode === "place" ? { target } : { new_qty: Number(qty) }),
      });
      if (dry) setPreview(r); else { setDone(r); setSt(r.after); setPreview(null); setReason(""); }
    } catch (e) { setErr(errText(e)); setPreview(null); } finally { setBusy(false); }
  };

  if (allowed === null) return <AppShell><div className="p-6 text-xs text-zinc-500">Loading...</div></AppShell>;
  if (!allowed) return <AppShell><div className="p-6 text-sm text-rose-600">Work Order Control is for the Super Admin only.</div></AppShell>;

  const card = "rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900";
  const input = "rounded-lg border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-zinc-900 dark:text-zinc-100 px-3 py-2 text-xs";

  return (
    <AppShell>
      <div className="max-w-5xl mx-auto p-4 md:p-6 space-y-4">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-5 w-5 text-indigo-500" />
          <h1 className="text-lg font-bold text-zinc-900 dark:text-zinc-100">Work Order Control (Super Admin)</h1>
        </div>
        <p className="text-xs text-zinc-500 dark:text-zinc-400 max-w-3xl">
          Fix a mistake on a work order: change its quantity, or move the whole work order forward or backward to any stage (or straight into BSR).
          Stage balances, packing and status are recalculated and checked together; if they would not add up, nothing is saved. Preview first.
        </p>

        <div className="flex gap-2">
          <div className={`flex items-center gap-2 ${input}`}>
            <Search className="h-3.5 w-3.5 text-zinc-400" />
            <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && load()} placeholder="Work order number, e.g. 18134" className="bg-transparent outline-none w-56" />
          </div>
          <button onClick={() => load()} className="rounded-lg bg-indigo-600 text-white px-4 py-2 text-xs font-bold">Open</button>
        </div>

        {err && <div className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-950/30 p-3 text-xs text-rose-700 dark:text-rose-300 flex gap-2"><AlertTriangle className="h-4 w-4 shrink-0" />{err}</div>}

        {st && (
          <>
            <div className={`${card} p-4 space-y-3`}>
              <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-xs text-zinc-700 dark:text-zinc-300">
                <span className="font-mono text-sm font-bold text-zinc-900 dark:text-zinc-100">{st.wo_number}</span>
                <span>OAR {st.oar_number || "-"}</span><span>Part {st.part_number || "-"}</span>
                <span>Status <b>{st.status}</b></span><span>At <b>{st.current_stage}</b></span><span>Quantity <b>{st.quantity}</b></span>
                {st.packing && <span>BSR ready <b>{st.packing.ready}</b> / dispatched <b>{st.packing.dispatched}</b></span>}
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="text-[10px] uppercase text-zinc-500 dark:text-zinc-400"><tr>
                    {["Stage", "Entered", "OK", "In process", "On hand", "Rejected"].map((h) => <th key={h} className="text-left px-3 py-1.5">{h}</th>)}
                  </tr></thead>
                  <tbody className="text-zinc-800 dark:text-zinc-100">
                    {st.stages.map((s) => (
                      <tr key={s.stage} className={`border-t border-zinc-100 dark:border-zinc-800 ${s.stage === st.current_stage ? "bg-indigo-50/60 dark:bg-indigo-950/30" : ""}`}>
                        <td className="px-3 py-1.5 font-mono font-bold">{s.stage}</td><td className="px-3">{s.ent}</td><td className="px-3">{s.ok}</td>
                        <td className="px-3">{s.inproc}</td><td className="px-3">{s.onhand}</td><td className="px-3">{s.rejected}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {st.vendor_trips.length > 0 && <div className="text-[11px] text-amber-600 dark:text-amber-400">Vendor trips: {st.vendor_trips.map((t) => `${t.dc} ${t.status} (${t.received}/${t.sent})`).join(", ")}</div>}
              {st.merged && <div className="text-[11px] text-amber-600 dark:text-amber-400">Merged work order: change it in the Data Editor instead.</div>}
            </div>

            <div className={`${card} p-4 space-y-3`}>
              <div className="flex gap-2">
                {([["place", "Move / place at a stage"], ["set_quantity", "Change quantity"]] as const).map(([k, t]) => (
                  <button key={k} onClick={() => { setMode(k); setPreview(null); }} className={`rounded-lg px-3 py-1.5 text-xs font-bold border ${mode === k ? "bg-indigo-600 text-white border-indigo-600" : "border-zinc-300 dark:border-zinc-700 text-zinc-600 dark:text-zinc-300"}`}>{t}</button>
                ))}
              </div>
              {mode === "place" ? (
                <label className="block text-[11px] text-zinc-500 dark:text-zinc-400">
                  Place the work order at (all earlier stages are marked complete, later stages are cleared)
                  <select value={target} onChange={(e) => { setTarget(e.target.value); setPreview(null); }} className={`${input} block mt-1 w-72`}>
                    {st.targets.map((t) => <option key={t} value={t}>{label(t)}</option>)}
                  </select>
                </label>
              ) : (
                <label className="block text-[11px] text-zinc-500 dark:text-zinc-400">
                  New quantity
                  <input type="number" min={1} value={qty} onChange={(e) => { setQty(e.target.value); setPreview(null); }} className={`${input} block mt-1 w-40`} />
                </label>
              )}
              <label className="block text-[11px] text-zinc-500 dark:text-zinc-400">
                Reason (required, kept in the audit log)
                <input value={reason} onChange={(e) => { setReason(e.target.value); setPreview(null); }} placeholder="e.g. Wrong quantity entered at release" className={`${input} block mt-1 w-full`} />
              </label>

              {preview && (
                <div className="rounded-lg border border-indigo-200 dark:border-indigo-900/50 bg-indigo-50/50 dark:bg-indigo-950/20 p-3 text-xs space-y-1.5 text-zinc-800 dark:text-zinc-100">
                  <div className="font-bold text-indigo-700 dark:text-indigo-300">Preview: nothing has been saved yet</div>
                  {Object.entries(preview.changes).map(([k, v]) => (
                    <div key={k} className="font-mono"><b>{k}</b>: <span className="text-rose-600 line-through">{JSON.stringify(v.from)}</span> {"->"} <span className="text-emerald-600">{JSON.stringify(v.to)}</span></div>
                  ))}
                  {preview.notes.map((n, i) => <div key={i} className="text-zinc-600 dark:text-zinc-300">+ {n}</div>)}
                </div>
              )}
              {done && (
                <div className="rounded-lg border border-emerald-300 bg-emerald-50 dark:bg-emerald-950/30 p-3 text-xs text-emerald-800 dark:text-emerald-300 flex gap-2">
                  <CheckCircle2 className="h-4 w-4 shrink-0" /> Saved and confirmed in the database. {Object.keys(done.changes).length} value(s) changed.
                </div>
              )}
              <div className="flex gap-2 justify-end">
                <button onClick={() => run(true)} disabled={busy || reason.trim().length < 3} className="rounded-lg border border-indigo-300 text-indigo-700 dark:text-indigo-300 px-3 py-2 text-xs font-bold disabled:opacity-40">Preview impact</button>
                <button onClick={() => run(false)} disabled={busy || !preview} className="rounded-lg bg-indigo-600 text-white px-4 py-2 text-xs font-bold disabled:opacity-40 inline-flex items-center gap-1">
                  <ArrowRightLeft className="h-3.5 w-3.5" /> {busy ? "Saving..." : "Apply"}
                </button>
              </div>
            </div>
          </>
        )}
      </div>
    </AppShell>
  );
}
