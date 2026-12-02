"use client";
import React, { useEffect, useMemo, useState } from "react";
import { AlertTriangle, ArrowRightLeft, CheckCircle2, Flame, Loader2 } from "lucide-react";
import { Modal } from "@/app/components/ui/Modal";
import { api, getOarList } from "@/lib/api";

// The Planner decides what happens to a rejected lot once Stores has counted it: CONVERSION (a new work order is made from the
// pieces) or MELTING (the weight goes to MMS stores as rejected material for melting). The decision cannot be changed afterwards.

export interface DecisionLot {
  mrb_id: string;
  mrb_number: string;
  work_order_number: string | null;
  part_number: string | null;
  part_name: string | null;
  heat_number: string | null;
  defect_code: string | null;
  pieces_received: number | null;
  weight_kg: string | null;
}

interface Destination {
  id: string;
  destination_part_number: string;
  destination_customer_part_number?: string | null;
  destination_customer_name?: string | null;
  conversion_type: "PART_TO_PART" | "SAME_PART";
  conversion_factor?: number | null;
}

interface Options {
  source_part_number: string | null;
  source_part_description: string | null;
  pieces: number | null;
  weight_kg: string | null;
  tracking_record: { nc_number: string; remaining: number } | null;
  approved_destinations: Destination[];
  entry_stages: string[];
}

interface OarChoice {
  oar_number: string;
  customer_name: string;
  customer_po: string;
}

type Choice = "CONVERSION" | "MELTING";

const inputCls =
  "mt-1.5 w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 px-3 py-2 text-sm text-zinc-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-indigo-500";
const labelCls = "text-xs font-bold text-zinc-700 dark:text-zinc-300";

function apiError(e: unknown, fallback: string): string {
  const err = e as { response?: { data?: { detail?: unknown } } };
  const d = err.response?.data?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d) && d.length && typeof (d[0] as { msg?: string }).msg === "string") return (d[0] as { msg: string }).msg;
  return fallback;
}

export function DecisionDialog({ lot, onClose, onDone }: { lot: DecisionLot | null; onClose: () => void; onDone: (message: string) => void }) {
  const [options, setOptions] = useState<Options | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [choice, setChoice] = useState<Choice | null>(null);

  // conversion form
  const [convType, setConvType] = useState<"CONVERT_PART" | "SAME_PART">("CONVERT_PART");
  const [destPart, setDestPart] = useState("");
  const [oars, setOars] = useState<OarChoice[]>([]);
  const [oarsLoading, setOarsLoading] = useState(false);
  const [oar, setOar] = useState("");
  const [manualOar, setManualOar] = useState(false);
  const [stage, setStage] = useState("F1");
  const [cwo, setCwo] = useState("");
  const [reason, setReason] = useState("");
  const [remarks, setRemarks] = useState("");

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!lot) return;
    setOptions(null); setLoadError(""); setChoice(null); setConvType("CONVERT_PART"); setDestPart(""); setOars([]); setOar("");
    setManualOar(false); setStage("F1"); setCwo(""); setReason(""); setRemarks(""); setError(""); setSaving(false);
    setLoading(true);
    api.get<Options>(`/api/v1/rejection-stock/${lot.mrb_id}/options`)
      .then((r) => setOptions(r.data))
      .catch((e) => setLoadError(apiError(e, "Could not load this lot.")))
      .finally(() => setLoading(false));
  }, [lot]);

  const wantedType = convType === "SAME_PART" ? "SAME_PART" : "PART_TO_PART";
  const destinations = useMemo(
    () => (options?.approved_destinations ?? []).filter((d) => d.conversion_type === wantedType),
    [options, wantedType],
  );

  // changing the type or the destination part clears what depended on it
  useEffect(() => { setDestPart(destinations.length === 1 ? destinations[0].destination_part_number : ""); }, [destinations]);

  useEffect(() => {
    setOar(""); setOars([]); setManualOar(false);
    if (!destPart) return;
    let cancelled = false;
    setOarsLoading(true);
    getOarList({ search: destPart, limit: 100 })
      .then((rows) => { if (!cancelled) setOars(rows.filter((r) => r.part_number === destPart).map((r) => ({ oar_number: r.oar_number, customer_name: r.customer_name, customer_po: r.customer_po }))); })
      .catch(() => { if (!cancelled) setOars([]); })
      .finally(() => { if (!cancelled) setOarsLoading(false); });
    return () => { cancelled = true; };
  }, [destPart]);

  if (!lot) return null;

  const pieces = options?.pieces ?? lot.pieces_received ?? 0;
  const conversionProblem = (() => {
    if (!options?.tracking_record) return "No open Rejection Tracking record has these pieces left. Ask Quality to check Rejection Tracking.";
    if (!destPart) return "Choose the approved destination part.";
    if (!oar.trim()) return "Choose or enter the destination OAR.";
    if (!cwo.trim()) return "Enter the conversion work order name.";
    if (reason.trim().length < 3) return "Enter the reason for the conversion.";
    return "";
  })();
  const canSubmit = !saving && choice !== null && (choice === "MELTING" || conversionProblem === "");

  const submit = async () => {
    if (!canSubmit || !choice) return;
    setSaving(true);
    setError("");
    try {
      const body = choice === "MELTING"
        ? { decision: "MELTING", remarks: remarks.trim() || null }
        : { decision: "CONVERSION", conversion_type: convType, conversion_wo_number: cwo.trim(), destination_oar_number: oar.trim(), entry_stage: stage, reason: reason.trim(), remarks: remarks.trim() || null };
      const res = await api.post(`/api/v1/rejection-stock/${lot.mrb_id}/decision`, body);
      const d = res.data as { note?: string; conversion_wo_number?: string; sent_to_mms?: boolean };
      onDone(
        choice === "MELTING"
          ? `${lot.work_order_number ?? lot.mrb_number}: sent for melting. ${d.sent_to_mms ? "MMS Stores has it in stock now." : "It will reach MMS Stores shortly (use Resend if it stays pending)."}`
          : `${lot.work_order_number ?? lot.mrb_number}: converted. New work order ${d.conversion_wo_number} created.`,
      );
    } catch (e) {
      setError(apiError(e, "The decision could not be saved."));
    } finally {
      setSaving(false);
    }
  };

  const card = (c: Choice, title: string, text: string, icon: React.ReactNode) => (
    <button
      type="button"
      onClick={() => { setChoice(c); setError(""); }}
      className={`flex-1 text-left rounded-xl border p-4 transition ${
        choice === c ? "border-indigo-500 bg-indigo-500/10 ring-1 ring-indigo-500" : "border-zinc-200 dark:border-zinc-800 hover:border-zinc-400 dark:hover:border-zinc-600"
      }`}
    >
      <div className="flex items-center gap-2 font-bold text-sm text-zinc-900 dark:text-zinc-100">{icon}{title}</div>
      <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">{text}</p>
    </button>
  );

  return (
    <Modal isOpen onClose={() => !saving && onClose()} title="Decide what to do with this lot" subtitle={`${lot.work_order_number ?? "—"} · ${lot.mrb_number}`} maxWidth="2xl">
      <div className="space-y-5 max-h-[75vh] overflow-y-auto pr-1">
        {loading && <div className="flex items-center gap-2 text-sm text-zinc-500"><Loader2 className="h-4 w-4 animate-spin" /> Loading…</div>}
        {loadError && <div role="alert" className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 dark:border-rose-500/30 px-3 py-2 text-sm text-rose-700 dark:text-rose-300">{loadError}</div>}

        {options && (
          <>
            <dl className="grid grid-cols-2 sm:grid-cols-4 gap-3 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 p-4 text-sm">
              <div><dt className="text-[11px] uppercase tracking-wide text-zinc-500">Part</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100 break-words">{options.source_part_number ?? lot.part_number ?? "—"}</dd></div>
              <div><dt className="text-[11px] uppercase tracking-wide text-zinc-500">Heat</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100">{lot.heat_number ?? "—"}</dd></div>
              <div><dt className="text-[11px] uppercase tracking-wide text-zinc-500">Counted by Stores</dt><dd className="font-semibold text-amber-600 dark:text-amber-400">{pieces} pcs</dd></div>
              <div><dt className="text-[11px] uppercase tracking-wide text-zinc-500">Weight</dt><dd className="font-semibold text-zinc-900 dark:text-zinc-100">{options.weight_kg ? `${Number(options.weight_kg).toLocaleString(undefined, { maximumFractionDigits: 4 })} kg` : "—"}</dd></div>
            </dl>

            <div className="flex flex-col sm:flex-row gap-3">
              {card("CONVERSION", "Conversion", "Make a new work order from these pieces for another approved part (or the same part).", <ArrowRightLeft className="h-4 w-4 text-indigo-500" />)}
              {card("MELTING", "Melting", "Send the lot to MMS Stores as rejected material for melting. Stores will issue it to a department.", <Flame className="h-4 w-4 text-orange-500" />)}
            </div>

            {choice === "CONVERSION" && (
              <div className="space-y-4 rounded-xl border border-zinc-200 dark:border-zinc-800 p-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <label className={labelCls}>Conversion type *</label>
                    <select className={inputCls} value={convType} onChange={(e) => setConvType(e.target.value as "CONVERT_PART" | "SAME_PART")}>
                      <option value="CONVERT_PART">Convert to a different part</option>
                      <option value="SAME_PART">Rework as the same part</option>
                    </select>
                  </div>
                  <div>
                    <label className={labelCls}>Pieces to convert</label>
                    <input className={`${inputCls} font-mono font-bold`} value={`${pieces} pcs (all counted pieces)`} readOnly />
                  </div>
                </div>

                <div>
                  <label className={labelCls}>Destination part (approved in Conversion Part Mapping) *</label>
                  {destinations.length === 0 ? (
                    <div className="mt-1.5 flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 dark:bg-amber-500/10 dark:border-amber-500/30 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
                      <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                      <span>No approved destination exists for part {options.source_part_number ?? "—"}{convType === "SAME_PART" ? " as the same part" : ""}. Add one in the <strong>Conversion Part Mapping</strong> tab first.</span>
                    </div>
                  ) : (
                    <select className={inputCls} value={destPart} onChange={(e) => setDestPart(e.target.value)}>
                      <option value="">Select the destination part…</option>
                      {destinations.map((d) => (
                        <option key={d.id} value={d.destination_part_number}>
                          {d.destination_part_number}{d.destination_customer_name ? ` · ${d.destination_customer_name}` : ""}{d.conversion_factor ? ` · factor ${d.conversion_factor}` : ""}
                        </option>
                      ))}
                    </select>
                  )}
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                  <div className="sm:col-span-2">
                    <label className={labelCls}>Destination OAR *</label>
                    {oarsLoading ? (
                      <div className="mt-2 text-xs text-zinc-500">Loading orders…</div>
                    ) : oars.length > 0 && !manualOar ? (
                      <select className={inputCls} value={oar} onChange={(e) => setOar(e.target.value)} disabled={!destPart}>
                        <option value="">Select the order…</option>
                        {oars.map((o) => <option key={o.oar_number} value={o.oar_number}>{o.oar_number} · {o.customer_name} · PO {o.customer_po}</option>)}
                      </select>
                    ) : (
                      <input className={`${inputCls} font-mono`} value={oar} onChange={(e) => setOar(e.target.value)} placeholder={destPart ? "Type the OAR number, e.g. OAR-0002" : "Choose the destination part first"} disabled={!destPart} />
                    )}
                    {destPart && oars.length > 0 && (
                      <button type="button" className="mt-1 text-[11px] font-semibold text-indigo-600 dark:text-indigo-400 hover:underline" onClick={() => { setManualOar((v) => !v); setOar(""); }}>
                        {manualOar ? "Pick from the list instead" : "Enter an OAR number by hand"}
                      </button>
                    )}
                  </div>
                  <div>
                    <label className={labelCls}>Entry stage *</label>
                    <select className={inputCls} value={stage} onChange={(e) => setStage(e.target.value)}>
                      {options.entry_stages.map((s) => <option key={s} value={s}>Stage {s}</option>)}
                    </select>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <label className={labelCls}>Conversion work order name *</label>
                    <input className={`${inputCls} font-mono font-bold text-indigo-600 dark:text-indigo-400`} value={cwo} onChange={(e) => setCwo(e.target.value)} placeholder="e.g. C-0021" />
                  </div>
                  <div>
                    <label className={labelCls}>Reason for the conversion *</label>
                    <input className={inputCls} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Same alloy, urgent customer order" />
                  </div>
                </div>

                <div className={`rounded-lg px-3 py-2 text-xs ${options.tracking_record ? "bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-300" : "bg-rose-50 dark:bg-rose-500/10 text-rose-700 dark:text-rose-300 border border-rose-300 dark:border-rose-500/30"}`}>
                  {options.tracking_record
                    ? <>The pieces are taken from Rejection Tracking record <strong>{options.tracking_record.nc_number}</strong> ({options.tracking_record.remaining} pieces left), so they cannot be converted twice.</>
                    : <>No open Rejection Tracking record has {pieces} pieces left for this lot. Ask Quality to check Rejection Tracking before converting.</>}
                </div>
              </div>
            )}

            {choice === "MELTING" && (
              <div className="rounded-xl border border-orange-300 dark:border-orange-500/30 bg-orange-50 dark:bg-orange-500/10 p-4 text-sm text-orange-900 dark:text-orange-200 space-y-1">
                <div className="font-semibold">What happens next</div>
                <ul className="list-disc ml-5 text-xs space-y-0.5">
                  <li>The weight Stores booked ({options.weight_kg ? `${Number(options.weight_kg).toLocaleString(undefined, { maximumFractionDigits: 4 })} kg` : "—"}) is added to MMS stock as <em>Rejected Castings for Melting</em>.</li>
                  <li>Stores then issues it to the melting department with a Material Issue slip.</li>
                  <li>Rejection Tracking shows these pieces as scrap sent for melting.</li>
                </ul>
              </div>
            )}

            {choice && (
              <div>
                <label className={labelCls}>Remarks (optional)</label>
                <input className={inputCls} value={remarks} onChange={(e) => setRemarks(e.target.value)} placeholder="Anything the team should know" />
              </div>
            )}

            {error && <div role="alert" className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 dark:border-rose-500/30 px-3 py-2 text-sm text-rose-700 dark:text-rose-300">{error}</div>}
            {choice === "CONVERSION" && conversionProblem && !error && <p className="text-xs text-zinc-500">{conversionProblem}</p>}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-200 dark:border-zinc-800 pt-4">
              <p className="text-xs text-zinc-500 dark:text-zinc-400 max-w-sm">A decision is final: it cannot be changed or undone.</p>
              <div className="flex gap-2">
                <button type="button" onClick={onClose} disabled={saving} className="rounded-lg border border-zinc-300 dark:border-zinc-700 px-4 py-2 text-sm font-medium text-zinc-700 dark:text-zinc-200 hover:bg-zinc-50 dark:hover:bg-zinc-800">Cancel</button>
                <button type="button" onClick={submit} disabled={!canSubmit} className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-bold text-white hover:bg-indigo-500 disabled:opacity-50">
                  {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <CheckCircle2 className="h-4 w-4" />}
                  {choice === "MELTING" ? "Confirm melting" : choice === "CONVERSION" ? "Confirm conversion" : "Choose an option"}
                </button>
              </div>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}
