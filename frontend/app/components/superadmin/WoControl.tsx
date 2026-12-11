"use client";
import React, { useEffect, useState } from "react";
import { saDcSyncResend, saWoApply, saWoState, SAWoResult, SAWoState } from "@/lib/api";
import { AlertTriangle, CheckCircle2, ArrowRightLeft } from "lucide-react";

const errText = (e: any) => (typeof e?.response?.data?.detail === "string" ? e.response.data.detail : e?.message || "Request failed");
const label = (t: string) => (t === "BSR_READY" ? "BSR (ready for dispatch)" : t);

// Super admin: change a work order's quantity, or move the whole work order to any stage / into BSR. Shown inside the Data Editor.
export function WoControl({ woNumber }: { woNumber: string }) {
  const [st, setSt] = useState<SAWoState | null>(null);
  const [mode, setMode] = useState<"place" | "set_quantity">("place");
  const [target, setTarget] = useState("");
  const [qty, setQty] = useState("");
  const [alsoTarget, setAlsoTarget] = useState("");   // "Change quantity" tab: optionally also place at a stage
  const [alsoQty, setAlsoQty] = useState("");         // "Move" tab: optionally also change the quantity
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState<SAWoResult | null>(null);
  const [done, setDone] = useState<SAWoResult | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [alloc, setAlloc] = useState<Record<string, string>>({});
  const [forcePay, setForcePay] = useState(false);
  const [dcSync, setDcSync] = useState(false);       // "Change quantity" tab: the vendor returned the extra pieces, tell DC Software

  const load = async () => {
    setErr(""); setPreview(null); setDone(null); setSt(null);
    try {
      const s = await saWoState(woNumber);
      setSt(s); setTarget(s.targets[0]); setQty(String(s.quantity)); setAlsoTarget(""); setAlsoQty(""); setReason(""); setForcePay(false);
      setAlloc(Object.fromEntries(s.allocations.map((a) => [a.order_id, String(a.qty)])));
    } catch (e) { setErr(errText(e)); }
  };
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [woNumber]);

  // merged work order: when the total changes, the last OAR gives up / takes the difference first (you can edit each OAR)
  const respread = (total: number) => {
    if (!st || st.allocations.length < 2) return;
    let diff = total - st.quantity;
    const next: Record<string, number> = Object.fromEntries(st.allocations.map((a) => [a.order_id, a.qty]));
    for (const a of [...st.allocations].reverse()) {
      if (diff < 0) { const c = Math.min(-diff, next[a.order_id]); next[a.order_id] -= c; diff += c; }
      else if (diff > 0) { next[a.order_id] += diff; diff = 0; }
    }
    setAlloc(Object.fromEntries(Object.entries(next).map(([k, v]) => [k, String(v)])));
  };
  const allocSum = Object.values(alloc).reduce((n, v) => n + (Number(v) || 0), 0);
  const merged = !!st && st.allocations.length > 1;

  const qtyAlso = mode === "place" && alsoQty.trim() !== "" && Number(alsoQty) !== st?.quantity;
  const allocBody = Object.fromEntries(Object.entries(alloc).map(([k, v]) => [k, Number(v) || 0]));

  // a quantity increase on a work order whose DC trip is already closed: the admin can say the vendor really returned the extra pieces
  const closedDcTrip = !!st && st.vendor_trips.some((t) => t.dc && t.status === "RECEIVED") && !st.vendor_trips.some((t) => (t.at_vendor || 0) > 0);
  const showDcSync = mode === "set_quantity" && closedDcTrip && !!st && Number(qty) > st.quantity;

  const run = async (dry: boolean) => {
    if (!st) return;
    setBusy(true); setErr("");
    try {
      const r = await saWoApply(st.wo_number, {
        action: mode, reason, expected_version: st.version, dry_run: dry, force_payments: forcePay, ...(showDcSync && dcSync ? { dc_sync: true } : {}),
        ...(mode === "place"
          ? { target, ...(qtyAlso ? { new_qty: Number(alsoQty), ...(merged ? { allocations: allocBody } : {}) } : {}) }
          : { new_qty: Number(qty), ...(alsoTarget ? { target: alsoTarget } : {}), ...(merged ? { allocations: allocBody } : {}) }),
      });
      if (dry) setPreview(r); else { setDone(r); setSt(r.after); setPreview(null); setReason(""); }
    } catch (e) { setErr(errText(e)); setPreview(null); } finally { setBusy(false); }
  };

  const card = "rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900";
  const input = "rounded-lg border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-zinc-900 dark:text-zinc-100 px-3 py-2 text-xs";

  return (
    <div className="space-y-3">
      <div className="text-sm font-bold text-zinc-900 dark:text-zinc-100">Work order controls: change quantity or move it to any stage</div>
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
              {st.vendor_trips.length > 0 && <div className="text-[11px] text-amber-600 dark:text-amber-400">Vendor trips: {st.vendor_trips.map((t) => `${t.dc} ${t.status} from ${t.stage} (${t.received}/${t.sent} back${t.at_vendor ? `, ${t.at_vendor} at vendor` : ""})`).join(", ")}</div>}
              {(st.dc_sync || []).length > 0 && (
                <div className="space-y-1 text-[11px]">
                  <div className="font-bold text-zinc-700 dark:text-zinc-200">DC Software updates from the Data Editor</div>
                  {(st.dc_sync || []).map((d) => (
                    <div key={d.event_id} className={d.status === "SENT" ? "text-emerald-600" : d.status === "REFUSED" ? "text-rose-600" : "text-amber-600"}>
                      DC {d.dc_number}: {d.counted_qty} pcs counted back, {d.status === "SENT" ? "recorded in DC Software" : d.status === "REFUSED" ? `refused by DC Software: ${d.error}` : `waiting for DC Software${d.error ? ` (${d.error})` : ""}`}
                      {d.status !== "SENT" && <button onClick={async () => { try { await saDcSyncResend(d.event_id); setSt(await saWoState(st.wo_number)); } catch (e) { setErr(errText(e)); } }} className="ml-2 underline font-bold">Send again</button>}
                    </div>
                  ))}
                </div>
              )}
              {st.merged && <div className="text-[11px] text-zinc-500 dark:text-zinc-400">Merged work order: {st.allocations.map((a) => `${a.oar || "OAR"} ${a.qty}`).join(" + ")}</div>}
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
                  <span className="block mt-2">Also change the quantity (optional, leave empty to keep {st.quantity})</span>
                  <input type="number" min={1} value={alsoQty} placeholder={String(st.quantity)}
                    onChange={(e) => { setAlsoQty(e.target.value); setPreview(null); respread(Number(e.target.value) || 0); }} className={`${input} block mt-1 w-40`} />
                </label>
              ) : (
                <label className="block text-[11px] text-zinc-500 dark:text-zinc-400">
                  New quantity
                  <input type="number" min={1} value={qty} onChange={(e) => { setQty(e.target.value); setPreview(null); respread(Number(e.target.value) || 0); }} className={`${input} block mt-1 w-40`} />
                  <span className="block mt-2">Also move to a stage (optional; otherwise the work order stays where it is)</span>
                  <select value={alsoTarget} onChange={(e) => { setAlsoTarget(e.target.value); setPreview(null); }} className={`${input} block mt-1 w-72`}>
                    <option value="">Keep where it is</option>
                    {st.targets.map((t) => <option key={t} value={t}>{label(t)}</option>)}
                  </select>
                </label>
              )}
              {(mode === "set_quantity" || qtyAlso) && merged && (
                <div className="rounded-lg border border-zinc-200 dark:border-zinc-700 p-3 space-y-1.5">
                  <div className="text-[11px] text-zinc-500 dark:text-zinc-400">Quantity per OAR (the last OAR changes first; you can edit each one). Total must be {(mode === "place" ? alsoQty : qty) || 0}: now {allocSum}.</div>
                  {st.allocations.map((a) => (
                    <label key={a.order_id} className="flex items-center gap-2 text-xs text-zinc-800 dark:text-zinc-100">
                      <span className="w-40 font-mono">{a.oar || a.order_id.substring(0, 8)}</span>
                      <input type="number" min={0} value={alloc[a.order_id] ?? ""} onChange={(e) => { setAlloc({ ...alloc, [a.order_id]: e.target.value }); setPreview(null); }} className={`${input} w-28`} />
                    </label>
                  ))}
                </div>
              )}
              {showDcSync && (
                <label className="flex items-center gap-2 text-xs text-indigo-700 dark:text-indigo-300">
                  <input type="checkbox" checked={dcSync} onChange={(e) => { setDcSync(e.target.checked); setPreview(null); }} />
                  The extra {Number(qty) - (st?.quantity || 0)} piece(s) came back from the vendor: also record them on the DC in DC Software.
                </label>
              )}
              {mode === "place" && st.payments_total > 0 && (
                <label className="flex items-center gap-2 text-xs text-amber-700 dark:text-amber-300">
                  <input type="checkbox" checked={forcePay} onChange={(e) => { setForcePay(e.target.checked); setPreview(null); }} />
                  This work order has dispatches with payments recorded (Rs {st.payments_total.toLocaleString("en-IN")}). Also remove those payments together with the dispatch.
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
  );
}
