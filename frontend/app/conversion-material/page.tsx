"use client";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, Boxes, CheckCircle2, RefreshCw, X } from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import { Badge } from "@/app/components/ui/Badge";
import { api } from "@/lib/api";

// Conversion Material: bought-in blocks and profiles Stores received on a GRN in MMS, counted in pieces.
// The Planner picks an existing work order (its OAR comes with it), picks a GRN lot and the pieces, and reserves them in MMS.
// Stores then issues exactly those pieces in MMS. Stock stays in MMS; nothing here changes it.

interface Lot {
  lot_entry_id: number;
  grn_number: string;
  received_date: string;
  pieces_remaining: string;
  pieces_reserved: string;
  pieces_available: string;
  weight_kg_on_grn: string | null;
}
interface StockItem {
  item_id: number;
  item_code: string;
  item_name: string;
  oms_part_number: string | null;
  uom_code: string | null;
  pieces_available: string;
  lots: Lot[];
}
interface Reservation {
  id: string;
  wo_number: string;
  oar_reference: string | null;
  item_code: string | null;
  item_name: string | null;
  grn_number: string | null;
  pieces: number;
  status: "RESERVED" | "ISSUED" | "CANCELLED";
  issue_slip_number: string | null;
  issued_at: string | null;
  cancel_reason: string | null;
  created_by: string | null;
  created_at: string | null;
}
interface WoInfo {
  wo_number: string;
  oar_reference: string | null;
  status: string;
  part_number: string | null;
  physical_wo_qty: number;
}

const num = (v: string | number) => Number(v);
const fmtDate = (iso: string | null) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString(undefined, { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
};
const errText = (e: unknown, fallback: string) => {
  const err = e as { response?: { status?: number; data?: { detail?: unknown } } };
  if (err.response?.status === 403) return "You do not have access to Conversion Material.";
  const d = err.response?.data?.detail;
  return typeof d === "string" ? d : fallback;
};

export default function ConversionMaterialPage() {
  const [stock, setStock] = useState<StockItem[]>([]);
  const [rows, setRows] = useState<Reservation[]>([]);
  const [enabled, setEnabled] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");

  const [woInput, setWoInput] = useState("");
  const [wo, setWo] = useState<WoInfo | null>(null);
  const [woError, setWoError] = useState("");
  const [pieces, setPieces] = useState<Record<number, string>>({}); // lot_entry_id -> pieces to reserve
  const [saving, setSaving] = useState(false);
  const [cancelling, setCancelling] = useState<Reservation | null>(null);
  const [reason, setReason] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      await api.post("/api/v1/conversion-material/sync").catch(() => undefined);
      const [r] = await Promise.all([api.get<{ enabled: boolean; items: Reservation[] }>("/api/v1/conversion-material/reservations")]);
      setRows(r.data.items);
      setEnabled(r.data.enabled);
      if (r.data.enabled) {
        const s = await api.get<{ items: StockItem[] }>("/api/v1/conversion-material/stock");
        setStock(s.data.items);
      }
    } catch (e: unknown) {
      setError(errText(e, "Could not load Conversion Material."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const findWo = async () => {
    setWo(null);
    setWoError("");
    if (!woInput.trim()) return;
    try {
      const res = await api.get<WoInfo>(`/api/v1/conversion-material/work-order/${encodeURIComponent(woInput.trim())}`);
      setWo(res.data);
    } catch (e: unknown) {
      setWoError(errText(e, "Work order not found."));
    }
  };

  const chosen = useMemo(() => {
    const out: { oms_part_number: string; lot_entry_id: number; pieces: number }[] = [];
    for (const it of stock)
      for (const l of it.lots) {
        const n = parseInt(pieces[l.lot_entry_id] || "0", 10);
        if (n > 0 && it.oms_part_number) out.push({ oms_part_number: it.oms_part_number, lot_entry_id: l.lot_entry_id, pieces: n });
      }
    return out;
  }, [pieces, stock]);

  const reserve = async () => {
    if (!wo || chosen.length === 0) return;
    setSaving(true);
    setError("");
    try {
      await api.post("/api/v1/conversion-material/reservations", { wo_number: wo.wo_number, lines: chosen });
      setToast(`Reserved ${chosen.reduce((a, c) => a + c.pieces, 0)} pieces for ${wo.wo_number}. Stores will issue them in MMS.`);
      setPieces({});
      await load();
    } catch (e: unknown) {
      setError(errText(e, "Could not reserve. Nothing was held."));
    } finally {
      setSaving(false);
    }
  };

  const cancel = async () => {
    if (!cancelling) return;
    try {
      await api.post(`/api/v1/conversion-material/reservations/${cancelling.id}/cancel`, { reason });
      setCancelling(null);
      setReason("");
      setToast("Reservation cancelled. The pieces are available again.");
      await load();
    } catch (e: unknown) {
      setError(errText(e, "Could not cancel."));
      setCancelling(null);
    }
  };

  return (
    <AppShell>
      <div className="p-6 space-y-5 max-w-7xl mx-auto">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-bold text-slate-900 dark:text-white flex items-center gap-2"><Boxes className="h-5 w-5 text-indigo-500" /> Conversion Material</h1>
            <p className="text-sm text-slate-500 dark:text-slate-400">Bought-in blocks and profiles in MMS stock, counted in pieces. Reserve pieces for a work order; Stores issues them.</p>
          </div>
          <button onClick={() => void load()} disabled={loading} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-3 py-2 text-sm font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-700 disabled:opacity-60">
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} /> Refresh
          </button>
        </div>

        {toast && (
          <div role="status" className="rounded-lg border border-emerald-300 bg-emerald-50 dark:bg-emerald-500/10 dark:border-emerald-500/30 px-4 py-3 text-sm text-emerald-800 dark:text-emerald-300 flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" /> <span>{toast}</span>
            <button className="ml-auto" aria-label="Dismiss" onClick={() => setToast("")}><X className="h-4 w-4" /></button>
          </div>
        )}
        {!enabled && (
          <div className="rounded-lg border border-amber-300 bg-amber-50 dark:bg-amber-500/10 dark:border-amber-500/30 px-4 py-3 text-sm text-amber-800 dark:text-amber-300 flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" /> The MMS link is switched off, so stock cannot be shown or reserved. Earlier reservations are listed below.
          </div>
        )}
        {error && <div role="alert" className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 dark:border-rose-500/30 px-4 py-3 text-sm text-rose-700 dark:text-rose-300">{error}</div>}

        {enabled && (
          <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 space-y-3">
            <h2 className="font-semibold text-slate-900 dark:text-white">1. Work order</h2>
            <div className="flex flex-wrap items-center gap-2">
              <input value={woInput} onChange={(e) => setWoInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void findWo()} placeholder="Work order number, e.g. WO-0123"
                className="w-64 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-3 py-2 text-sm" aria-label="Work order number" />
              <button onClick={() => void findWo()} className="rounded-lg bg-indigo-600 px-3 py-2 text-sm font-semibold text-white hover:bg-indigo-700">Find</button>
              {woError && <span className="text-sm text-rose-600">{woError}</span>}
            </div>
            {wo && (
              <div className="text-sm text-slate-700 dark:text-slate-300 flex flex-wrap gap-x-6 gap-y-1">
                <span><b>{wo.wo_number}</b> · {wo.status}</span>
                <span>OAR: <b>{wo.oar_reference || "—"}</b></span>
                <span>Part: {wo.part_number || "—"}</span>
                <span>WO qty: {wo.physical_wo_qty}</span>
              </div>
            )}

            <h2 className="font-semibold text-slate-900 dark:text-white pt-2">2. Pieces to reserve</h2>
            {stock.length === 0 ? (
              <p className="text-sm text-slate-500">No conversion material in stock. Stores receives it on a GRN in MMS and Management marks the item as conversion material.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full text-sm">
                  <thead className="text-left text-xs uppercase text-slate-500">
                    <tr><th className="py-2 pr-4">Item</th><th className="pr-4">GRN</th><th className="pr-4">Received</th><th className="pr-4 text-right">In stock</th><th className="pr-4 text-right">Reserved</th><th className="pr-4 text-right">Available</th><th className="pr-4 text-right">Weight (kg, GRN)</th><th>Reserve pieces</th></tr>
                  </thead>
                  <tbody>
                    {stock.flatMap((it) =>
                      it.lots.map((l) => {
                        const avail = num(l.pieces_available);
                        return (
                          <tr key={l.lot_entry_id} className="border-t border-slate-100 dark:border-slate-800">
                            <td className="py-2 pr-4"><div className="font-medium text-slate-900 dark:text-white">{it.item_name}</div><div className="text-xs text-slate-500">{it.item_code}{it.oms_part_number ? ` · ${it.oms_part_number}` : " · no OMS part linked"}</div></td>
                            <td className="pr-4">{l.grn_number}</td>
                            <td className="pr-4">{l.received_date}</td>
                            <td className="pr-4 text-right">{num(l.pieces_remaining)}</td>
                            <td className="pr-4 text-right">{num(l.pieces_reserved)}</td>
                            <td className="pr-4 text-right font-semibold">{avail}</td>
                            <td className="pr-4 text-right">{l.weight_kg_on_grn ?? "—"}</td>
                            <td>
                              <input type="number" min={0} max={avail} step={1} value={pieces[l.lot_entry_id] ?? ""} disabled={!wo || avail <= 0 || !it.oms_part_number}
                                onChange={(e) => setPieces({ ...pieces, [l.lot_entry_id]: e.target.value })} aria-label={`Pieces from ${l.grn_number}`}
                                className="w-24 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-2 py-1 text-sm disabled:opacity-50" />
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            )}
            <div className="flex items-center gap-3">
              <button onClick={() => void reserve()} disabled={!wo || chosen.length === 0 || saving} className="rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-50">
                {saving ? "Reserving…" : `Reserve ${chosen.reduce((a, c) => a + c.pieces, 0)} pieces`}
              </button>
              {!wo && <span className="text-xs text-slate-500">Find a work order first.</span>}
            </div>
          </div>
        )}

        <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-200 dark:border-slate-800 font-semibold text-slate-900 dark:text-white">Reservations</div>
          <div className="overflow-x-auto">
            <table className="min-w-full text-sm">
              <thead className="text-left text-xs uppercase text-slate-500">
                <tr><th className="px-4 py-2">Work order</th><th className="pr-4">OAR</th><th className="pr-4">Item</th><th className="pr-4">GRN</th><th className="pr-4 text-right">Pieces</th><th className="pr-4">Status</th><th className="pr-4">Issue slip</th><th className="pr-4">By / when</th><th /></tr>
              </thead>
              <tbody>
                {rows.length === 0 && <tr><td colSpan={9} className="px-4 py-6 text-center text-slate-500">No reservations yet.</td></tr>}
                {rows.map((r) => (
                  <tr key={r.id} className="border-t border-slate-100 dark:border-slate-800">
                    <td className="px-4 py-2 font-medium">{r.wo_number}</td>
                    <td className="pr-4">{r.oar_reference || "—"}</td>
                    <td className="pr-4">{r.item_name || r.item_code || "—"}</td>
                    <td className="pr-4">{r.grn_number || "—"}</td>
                    <td className="pr-4 text-right">{r.pieces}</td>
                    <td className="pr-4">
                      <Badge variant={r.status === "ISSUED" ? "green" : r.status === "CANCELLED" ? "gray" : "amber"}>{r.status === "RESERVED" ? "Waiting for Stores" : r.status === "ISSUED" ? "Issued" : "Cancelled"}</Badge>
                      {r.cancel_reason && <div className="text-xs text-slate-500">{r.cancel_reason}</div>}
                    </td>
                    <td className="pr-4">{r.issue_slip_number || "—"}</td>
                    <td className="pr-4 text-xs text-slate-500">{r.status === "ISSUED" ? fmtDate(r.issued_at) : `${r.created_by || ""} ${fmtDate(r.created_at)}`}</td>
                    <td className="pr-4">{r.status === "RESERVED" && <button onClick={() => setCancelling(r)} className="text-xs font-semibold text-rose-600 hover:underline">Cancel</button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {cancelling && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" role="dialog" aria-modal="true" aria-label="Cancel reservation">
          <div className="w-full max-w-md rounded-xl bg-white dark:bg-slate-900 p-5 space-y-3">
            <h3 className="font-semibold text-slate-900 dark:text-white">Cancel reservation of {cancelling.pieces} pieces for {cancelling.wo_number}?</h3>
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason (required)" rows={3} className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-800 px-3 py-2 text-sm" />
            <div className="flex justify-end gap-2">
              <button onClick={() => { setCancelling(null); setReason(""); }} className="rounded-lg border border-slate-300 px-3 py-2 text-sm">Keep</button>
              <button onClick={() => void cancel()} disabled={reason.trim().length < 3} className="rounded-lg bg-rose-600 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50">Cancel reservation</button>
            </div>
          </div>
        </div>
      )}
    </AppShell>
  );
}
