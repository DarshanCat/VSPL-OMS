"use client";
import React, { useEffect, useMemo, useState } from "react";
import { FileText, Layers, Loader2, X, CheckCircle2, AlertTriangle } from "lucide-react";
import { createSetup, listSetups, mapWorkOrdersToSetup, planningErrorText, SetupSummary, WorkOrderListItem } from "@/lib/api";

/**
 * Actions on every work order in the current search result: push them all to one setup, and print all their
 * route cards in one go. Meant for a batch (heat / bath number): search the number, then use these.
 */
export function BatchActions({ workOrders: listed, searchText, selected, onSelectAll, onClear }: {
  workOrders: WorkOrderListItem[]; searchText: string; selected: Set<string>; onSelectAll: () => void; onClear: () => void;
}) {
  // Tick work orders to choose them; with nothing ticked the buttons act on every work order listed.
  const workOrders = useMemo(() => {
    const picked = listed.filter((w) => selected.has(w.wo_number));
    return picked.length > 0 ? picked : listed;
  }, [listed, selected]);
  const picking = listed.some((w) => selected.has(w.wo_number));
  const [pasteOpen, setPasteOpen] = useState(false);
  const [pasteText, setPasteText] = useState("");
  const [open, setOpen] = useState(false);
  const [setups, setSetups] = useState<SetupSummary[]>([]);
  const [setupNumber, setSetupNumber] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<{ mapped: string[]; errors: { wo_number: string; message: string }[]; setup: string } | null>(null);

  const woNumbers = useMemo(() => workOrders.map((w) => w.wo_number), [workOrders]);
  // A batch: every result carries the same heat number.
  const commonHeat = useMemo(() => {
    const heats = Array.from(new Set(workOrders.map((w) => (w.heat_number || "").trim())));
    return heats.length === 1 && heats[0] ? heats[0] : "";
  }, [workOrders]);
  const label = commonHeat || (/^\d{5,}$/.test(searchText.trim()) ? searchText.trim() : "");

  useEffect(() => {
    if (!open) return;
    setSetupNumber((s) => s || label);
    setReason((r) => r || (label ? `Batch ${label}` : ""));
    setResult(null);
    setError("");
    listSetups("OPEN").then(setSetups).catch(() => setSetups([]));
  }, [open, label]);

  const pastedList = useMemo(
    () => Array.from(new Set(pasteText.split(/[\s,;]+/).map((t) => t.trim().toUpperCase()).filter(Boolean).map((t) => (/^\d+$/.test(t) ? `WO-${t}` : t)))),
    [pasteText]
  );
  const printPasted = () => {
    if (pastedList.length === 0) return;
    window.open(`/planning/route-card/batch?wos=${encodeURIComponent(pastedList.join(","))}`, "_blank");
    setPasteOpen(false);
  };

  if (listed.length === 0 && !pasteOpen) {
    return (
      <div className="flex justify-end">
        <button type="button" onClick={() => setPasteOpen(true)} className="text-xs font-bold text-blue-600 hover:underline">Print route cards for a list of WO IDs</button>
      </div>
    );
  }

  const openCards = () => {
    const url = `/planning/route-card/batch?wos=${encodeURIComponent(woNumbers.join(","))}${label ? `&label=${encodeURIComponent(label)}` : ""}`;
    window.open(url, "_blank");
  };

  const push = async () => {
    const target = setupNumber.trim();
    if (!target) { setError("Enter the setup number."); return; }
    if (reason.trim().length < 3) { setError("Give a short reason (at least 3 characters)."); return; }
    setBusy(true);
    setError("");
    try {
      const exists = setups.some((s) => s.setup_number.toLowerCase() === target.toLowerCase());
      if (!exists) await createSetup({ setup_number: target, remarks: label ? `Batch ${label}` : undefined });
      // the server accepts up to 200 at a time
      const mapped: string[] = [];
      const errors: { wo_number: string; message: string }[] = [];
      for (let i = 0; i < woNumbers.length; i += 200) {
        const r = await mapWorkOrdersToSetup(target, { wo_numbers: woNumbers.slice(i, i + 200), reason: reason.trim() });
        mapped.push(...r.mapped);
        errors.push(...r.errors);
      }
      setResult({ mapped, errors, setup: target });
    } catch (err: any) {
      setError(planningErrorText(err, "Could not push the work orders to the setup."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-sky-200 dark:border-sky-900 bg-sky-50/70 dark:bg-sky-950/30 px-4 py-3">
        <div className="text-xs text-zinc-700 dark:text-zinc-300">
          <span className="font-extrabold text-sky-700 dark:text-sky-300">
            {picking ? `${workOrders.length} selected of ${listed.length} listed` : `${workOrders.length} work orders listed`}
          </span>
          {commonHeat ? <> · batch <b className="font-mono">{commonHeat}</b></> : null}
          <span className="text-zinc-500"> · {picking ? "the buttons act on the ticked ones" : "tick work orders to choose, or the buttons act on all listed"}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" onClick={onSelectAll} className="rounded-xl border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-3 py-2 text-xs font-bold text-zinc-700 dark:text-zinc-200">Select all</button>
          {picking && <button type="button" onClick={onClear} className="rounded-xl border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-3 py-2 text-xs font-bold text-zinc-700 dark:text-zinc-200">Clear</button>}
          <button type="button" onClick={() => setPasteOpen(true)} className="rounded-xl border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-3 py-2 text-xs font-bold text-zinc-700 dark:text-zinc-200">Paste WO IDs</button>
          <button type="button" onClick={() => setOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 hover:bg-purple-700 px-3.5 py-2 text-xs font-bold text-white">
            <Layers className="h-3.5 w-3.5" /> Push all to setup
          </button>
          <button type="button" onClick={openCards}
            className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 px-3.5 py-2 text-xs font-bold text-white">
            <FileText className="h-3.5 w-3.5" /> Download all route cards
          </button>
        </div>
      </div>

      {pasteOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true">
          <div className="w-full max-w-lg rounded-2xl bg-white dark:bg-zinc-900 p-5 shadow-xl">
            <div className="flex items-start justify-between">
              <h3 className="text-base font-extrabold text-zinc-900 dark:text-zinc-100">Print route cards for a list of WO IDs</h3>
              <button type="button" onClick={() => setPasteOpen(false)} aria-label="Close" className="text-zinc-500 hover:text-zinc-800"><X className="h-4 w-4" /></button>
            </div>
            <textarea value={pasteText} onChange={(e) => setPasteText(e.target.value)} rows={6} autoFocus
              placeholder={"Paste WO IDs, one per line or separated by commas\nWO-18266\n18267"}
              className="mt-3 w-full rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-sm font-mono" />
            <p className="mt-1 text-[11px] text-zinc-500">{pastedList.length} work order{pastedList.length === 1 ? "" : "s"} found. A bare number such as 18267 is read as WO-18267.</p>
            <div className="mt-3 flex justify-end gap-2">
              <button type="button" onClick={() => setPasteOpen(false)} className="rounded-xl bg-zinc-100 dark:bg-zinc-800 px-3.5 py-2 text-xs font-bold text-zinc-700 dark:text-zinc-200">Cancel</button>
              <button type="button" onClick={printPasted} disabled={pastedList.length === 0}
                className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 px-3.5 py-2 text-xs font-bold text-white disabled:opacity-50">
                <FileText className="h-3.5 w-3.5" /> Open route cards
              </button>
            </div>
          </div>
        </div>
      )}

      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true">
          <div className="w-full max-w-lg rounded-2xl bg-white dark:bg-zinc-900 p-5 shadow-xl">
            <div className="flex items-start justify-between">
              <h3 className="text-base font-extrabold text-zinc-900 dark:text-zinc-100">Push {workOrders.length} work orders to a setup</h3>
              <button type="button" onClick={() => setOpen(false)} aria-label="Close" className="text-zinc-500 hover:text-zinc-800"><X className="h-4 w-4" /></button>
            </div>
            {!result ? (
              <div className="mt-4 space-y-3">
                <label className="block text-xs font-bold text-zinc-600 dark:text-zinc-300">Setup number
                  <input list="batch-setups" value={setupNumber} onChange={(e) => setSetupNumber(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-sm font-mono" placeholder="e.g. 11202617" />
                  <datalist id="batch-setups">{setups.map((s) => <option key={s.setup_number} value={s.setup_number} />)}</datalist>
                  <span className="mt-1 block text-[11px] font-normal text-zinc-500">
                    {setupNumber.trim() && !setups.some((s) => s.setup_number.toLowerCase() === setupNumber.trim().toLowerCase())
                      ? "This setup does not exist yet and will be created."
                      : "Pick an open setup, or type a new number to create it."}
                  </span>
                </label>
                <label className="block text-xs font-bold text-zinc-600 dark:text-zinc-300">Reason
                  <input value={reason} onChange={(e) => setReason(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-sm" />
                </label>
                <p className="text-[11px] text-zinc-500">Only released, open work orders can be mapped. Any that cannot are listed afterwards with the reason; nothing else changes.</p>
                {error && <div className="flex items-start gap-1.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 px-3 py-2 text-xs font-semibold text-rose-700 dark:text-rose-300"><AlertTriangle className="h-4 w-4 shrink-0" />{error}</div>}
                <div className="flex justify-end gap-2 pt-1">
                  <button type="button" onClick={() => setOpen(false)} className="rounded-xl bg-zinc-100 dark:bg-zinc-800 px-3.5 py-2 text-xs font-bold text-zinc-700 dark:text-zinc-200">Cancel</button>
                  <button type="button" onClick={push} disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-xl bg-purple-600 hover:bg-purple-700 px-3.5 py-2 text-xs font-bold text-white disabled:opacity-60">
                    {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />} Push to setup
                  </button>
                </div>
              </div>
            ) : (
              <div className="mt-4 space-y-3 text-xs">
                <div className="flex items-center gap-2 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 px-3 py-2 font-semibold text-emerald-700 dark:text-emerald-300">
                  <CheckCircle2 className="h-4 w-4" /> {result.mapped.length} work order{result.mapped.length === 1 ? "" : "s"} pushed to setup {result.setup}.
                </div>
                {result.errors.length > 0 && (
                  <div className="rounded-lg border border-amber-200 dark:border-amber-900 bg-amber-50 dark:bg-amber-950/30 p-3">
                    <div className="font-bold text-amber-800 dark:text-amber-300">{result.errors.length} not pushed:</div>
                    <ul className="mt-1 max-h-40 list-disc overflow-auto pl-5 text-amber-900 dark:text-amber-200">
                      {result.errors.map((e) => <li key={e.wo_number}><b className="font-mono">{e.wo_number}</b> — {e.message}</li>)}
                    </ul>
                  </div>
                )}
                <div className="flex justify-end gap-2">
                  <a href={`/planning/setups/${encodeURIComponent(result.setup)}`} className="rounded-xl bg-purple-600 px-3.5 py-2 text-xs font-bold text-white">Open setup</a>
                  <button type="button" onClick={() => setOpen(false)} className="rounded-xl bg-zinc-100 dark:bg-zinc-800 px-3.5 py-2 text-xs font-bold text-zinc-700 dark:text-zinc-200">Close</button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </>
  );
}
