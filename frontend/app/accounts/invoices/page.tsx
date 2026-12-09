"use client";
import React, { useEffect, useMemo, useState } from "react";
import { FilePlus, RefreshCw, Settings, FileText, AlertTriangle, CheckCircle2 } from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import { Badge, BadgeVariant } from "@/app/components/ui/Badge";
import { Modal } from "@/app/components/ui/Modal";
import {
  CompanyProfile, EligibleInvoiceWO, SalesInvoice, SalesInvoiceListItem,
  cancelSalesInvoice, createInvoiceDraft, deleteInvoiceDraft, getCurrentUserRoles, getEligibleInvoiceWOs, getInvoiceCompany,
  getSalesInvoice, issueSalesInvoice, listSalesInvoices, openInvoicePdf, saveInvoiceCompany, setCustomerTax, setPartTax,
  updateInvoiceDraft,
} from "@/lib/api";

// Tax invoices raised before dispatch. Draft -> review -> Issue (numbered, frozen) -> PDF -> dispatch against it
// in the Dispatch Center. The backend enforces every rule; this page only shows what it says.

const STATUS: Record<string, [string, BadgeVariant]> = { DRAFT: ["Draft", "amber"], ISSUED: ["Issued", "green"], CANCELLED: ["Cancelled", "red"] };
const inr = (n?: number | null) => (n === null || n === undefined ? "—" : n.toLocaleString("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 }));
const inputCls = "mt-1 w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 px-3 py-2 text-xs focus:outline-none focus:border-blue-500";
const errText = (e: any, fallback: string) => {
  const d = e?.response?.data?.detail;
  return typeof d === "string" ? d : Array.isArray(d) ? d.map((x: any) => x.msg).join("; ") : fallback;
};

export default function InvoicesPage() {
  const roles = getCurrentUserRoles();
  const canIssue = roles.some((r) => ["admin", "accounts", "sales", "dispatch", "scm"].includes(r)) || roles.some((r) => r.includes("supervisor") || r.includes("manager"));
  const canCancel = roles.some((r) => ["admin", "accounts"].includes(r));
  const canSettings = roles.some((r) => ["admin", "accounts", "ceo"].includes(r));

  const [rows, setRows] = useState<SalesInvoiceListItem[]>([]);
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [builderOpen, setBuilderOpen] = useState(false);
  const [openInvoice, setOpenInvoice] = useState<SalesInvoice | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      setRows(await listSalesInvoices(filter || undefined));
    } catch (e: any) {
      setError(e?.response?.status === 403 ? "You don't have access to invoices." : "Could not load invoices.");
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [filter]);

  const view = async (id: string) => {
    try { setOpenInvoice(await getSalesInvoice(id)); } catch (e: any) { setError(errText(e, "Could not open the invoice.")); }
  };

  return (
    <AppShell>
      <div className="max-w-6xl mx-auto space-y-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <span className="rounded-md bg-emerald-600 px-2 py-0.5 text-[10px] font-bold text-white uppercase tracking-wider">Sales & Accounts</span>
            <h1 className="text-2xl font-extrabold tracking-tight text-zinc-900 dark:text-zinc-50 mt-1">Tax Invoices</h1>
            <p className="text-xs text-zinc-500 mt-0.5">Raise the GST invoice from packed work orders, issue it, then dispatch against it.</p>
          </div>
          <div className="flex gap-2">
            {canSettings && (
              <button onClick={() => setSettingsOpen(true)} className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-200 dark:border-zinc-800 px-3 py-2 text-xs font-semibold">
                <Settings className="h-3.5 w-3.5" /> Invoice settings
              </button>
            )}
            <button onClick={load} className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-200 dark:border-zinc-800 px-3 py-2 text-xs font-semibold">
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /> Refresh
            </button>
            {canIssue && (
              <button onClick={() => setBuilderOpen(true)} className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white hover:bg-blue-500">
                <FilePlus className="h-3.5 w-3.5" /> New invoice
              </button>
            )}
          </div>
        </div>

        {notice && <div className="flex items-center gap-1.5 rounded-lg bg-emerald-50 dark:bg-emerald-950/40 px-3 py-2 text-xs font-medium text-emerald-700 dark:text-emerald-400"><CheckCircle2 className="h-4 w-4" />{notice}</div>}
        {error && <div className="flex items-center gap-1.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 px-3 py-2 text-xs font-medium text-rose-600"><AlertTriangle className="h-4 w-4" />{error}</div>}

        <div className="flex gap-1.5">
          {[["", "All"], ["DRAFT", "Drafts"], ["ISSUED", "Issued"], ["CANCELLED", "Cancelled"]].map(([v, l]) => (
            <button key={v} onClick={() => setFilter(v)} className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${filter === v ? "bg-blue-600 text-white" : "bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-300"}`}>{l}</button>
          ))}
        </div>

        <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-[10px] uppercase tracking-wider text-zinc-500 border-b border-zinc-100 dark:border-zinc-800">
                <th className="p-3">Invoice</th><th className="p-3">Date</th><th className="p-3">Customer</th><th className="p-3 text-right">Lines</th><th className="p-3 text-right">Total</th><th className="p-3">Status</th><th className="p-3" />
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr><td colSpan={7} className="p-6 text-center text-zinc-500">{loading ? "Loading…" : "No invoices yet. Click New invoice."}</td></tr>
              )}
              {rows.map((r) => (
                <tr key={r.id} className="border-b border-zinc-50 dark:border-zinc-800/60 hover:bg-zinc-50 dark:hover:bg-zinc-800/40">
                  <td className="p-3 font-mono font-bold">{r.invoice_number || "Draft"}</td>
                  <td className="p-3">{r.invoice_date || "—"}</td>
                  <td className="p-3">{r.bill_to_name || r.customer_code}</td>
                  <td className="p-3 text-right">{r.lines_count}</td>
                  <td className="p-3 text-right font-semibold">{inr(r.grand_total)}</td>
                  <td className="p-3"><Badge variant={STATUS[r.status][1]}>{STATUS[r.status][0]}</Badge></td>
                  <td className="p-3 text-right whitespace-nowrap">
                    <button onClick={() => view(r.id)} className="rounded-lg bg-zinc-100 dark:bg-zinc-800 px-2.5 py-1 font-semibold mr-1.5">Open</button>
                    <button onClick={() => openInvoicePdf(r.id)} className="rounded-lg bg-zinc-100 dark:bg-zinc-800 px-2.5 py-1 font-semibold"><FileText className="inline h-3 w-3" /> PDF</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <BuilderModal
        isOpen={builderOpen}
        onClose={() => setBuilderOpen(false)}
        onCreated={async (inv) => { setBuilderOpen(false); await load(); setOpenInvoice(inv); }}
      />
      <InvoiceModal
        invoice={openInvoice}
        canIssue={canIssue}
        canCancel={canCancel}
        onClose={() => setOpenInvoice(null)}
        onChanged={async (inv, msg) => { setOpenInvoice(inv); if (msg) setNotice(msg); await load(); }}
        onDeleted={async () => { setOpenInvoice(null); setNotice("Draft deleted."); await load(); }}
      />
      <SettingsModal isOpen={settingsOpen} onClose={() => setSettingsOpen(false)} onSaved={() => setNotice("Invoice settings saved.")} />
    </AppShell>
  );
}

// --------------------------------------------------------------------------- new invoice
function BuilderModal({ isOpen, onClose, onCreated }: { isOpen: boolean; onClose: () => void; onCreated: (inv: SalesInvoice) => void }) {
  const [wos, setWos] = useState<EligibleInvoiceWO[]>([]);
  const [customer, setCustomer] = useState("");
  const [pick, setPick] = useState<Record<string, { qty: string; rate: string }>>({});
  const [transporter, setTransporter] = useState("");
  const [vehicle, setVehicle] = useState("");
  const [remarks, setRemarks] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    setCustomer(""); setPick({}); setErr(""); setTransporter(""); setVehicle(""); setRemarks("");
    getEligibleInvoiceWOs().then(setWos).catch((e) => setErr(errText(e, "Could not load work orders.")));
  }, [isOpen]);

  const customers = useMemo(() => Array.from(new Set(wos.filter((w) => w.available_qty > 0).map((w) => w.customer_code || ""))).filter(Boolean), [wos]);
  const list = wos.filter((w) => w.customer_code === customer && w.available_qty > 0);
  const chosen = list.filter((w) => pick[w.work_order_id]);

  const toggle = (w: EligibleInvoiceWO) =>
    setPick((p) => {
      const n = { ...p };
      if (n[w.work_order_id]) delete n[w.work_order_id];
      else n[w.work_order_id] = { qty: String(w.available_qty), rate: w.unit_price > 0 ? String(w.unit_price) : "" };
      return n;
    });

  const create = async () => {
    setErr("");
    setBusy(true);
    try {
      const inv = await createInvoiceDraft({
        transporter: transporter || undefined, vehicle_number: vehicle || undefined, remarks: remarks || undefined,
        lines: chosen.map((w) => ({
          work_order_id: w.work_order_id, qty: Number(pick[w.work_order_id].qty),
          rate: pick[w.work_order_id].rate !== "" ? Number(pick[w.work_order_id].rate) : undefined,
        })),
      });
      onCreated(inv);
    } catch (e: any) {
      setErr(errText(e, "Could not create the draft."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal isOpen={isOpen} onClose={onClose} title="New tax invoice" subtitle="One invoice covers one customer. Pick the packed work orders and quantities." maxWidth="2xl">
      <div className="space-y-4">
        {err && <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs font-semibold text-rose-500">{err}</div>}
        <div>
          <label className="text-xs font-bold">Customer</label>
          <select className={inputCls} value={customer} onChange={(e) => { setCustomer(e.target.value); setPick({}); }}>
            <option value="">Select customer with packed pieces…</option>
            {customers.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </div>
        {customer && (
          <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 overflow-x-auto">
            <table className="w-full text-xs">
              <thead><tr className="text-left text-[10px] uppercase text-zinc-500"><th className="p-2" /><th className="p-2">WO / OAR</th><th className="p-2">Part</th><th className="p-2 text-right">Free to invoice</th><th className="p-2">Qty</th><th className="p-2">Rate ₹/pc</th></tr></thead>
              <tbody>
                {list.map((w) => (
                  <tr key={w.work_order_id} className="border-t border-zinc-100 dark:border-zinc-800">
                    <td className="p-2"><input type="checkbox" disabled={!w.po_matched} checked={!!pick[w.work_order_id]} onChange={() => toggle(w)} /></td>
                    <td className="p-2 font-mono">{w.wo_number}<div className="text-[10px] text-zinc-400">{w.oar_number} · {w.customer_po}</div></td>
                    <td className="p-2">{w.part_number}</td>
                    <td className="p-2 text-right font-semibold">{w.available_qty}</td>
                    <td className="p-2">
                      {pick[w.work_order_id] && <input type="number" min={1} max={w.available_qty} className="w-20 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-2 py-1" value={pick[w.work_order_id].qty} onChange={(e) => setPick((p) => ({ ...p, [w.work_order_id]: { ...p[w.work_order_id], qty: e.target.value } }))} />}
                      {!w.po_matched && <span className="text-[10px] text-amber-600">{w.blocked_reason}</span>}
                    </td>
                    <td className="p-2">
                      {pick[w.work_order_id] && <input type="number" min={0} step="any" placeholder="from PO" className="w-24 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-2 py-1" value={pick[w.work_order_id].rate} onChange={(e) => setPick((p) => ({ ...p, [w.work_order_id]: { ...p[w.work_order_id], rate: e.target.value } }))} />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {chosen.length > 0 && (
          <div className="grid grid-cols-3 gap-3">
            <div><label className="text-xs font-bold">Transporter</label><input className={inputCls} value={transporter} onChange={(e) => setTransporter(e.target.value)} /></div>
            <div><label className="text-xs font-bold">Vehicle no.</label><input className={inputCls} value={vehicle} onChange={(e) => setVehicle(e.target.value)} /></div>
            <div><label className="text-xs font-bold">Remarks</label><input className={inputCls} value={remarks} onChange={(e) => setRemarks(e.target.value)} /></div>
          </div>
        )}
        <div className="flex justify-end gap-2 pt-1">
          <button onClick={onClose} className="rounded-xl px-4 py-2 text-xs font-semibold bg-zinc-100 dark:bg-zinc-800">Close</button>
          <button disabled={busy || chosen.length === 0} onClick={create} className="rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white disabled:opacity-50">{busy ? "Creating…" : "Create draft & review"}</button>
        </div>
      </div>
    </Modal>
  );
}

// --------------------------------------------------------------------------- review / issue / cancel
function InvoiceModal({ invoice, canIssue, canCancel, onClose, onChanged, onDeleted }: {
  invoice: SalesInvoice | null; canIssue: boolean; canCancel: boolean; onClose: () => void;
  onChanged: (inv: SalesInvoice, msg?: string) => void; onDeleted: () => void;
}) {
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [cancelReason, setCancelReason] = useState("");
  const [showCancel, setShowCancel] = useState(false);
  const [state, setState] = useState("");
  const [gst, setGst] = useState("");
  const [tax, setTax] = useState<Record<string, { hsn: string; rate: string }>>({});
  const [co, setCo] = useState({ legal_name: "", gstin: "", address: "", state_code: "", pan: "", bank_details: "", terms: "", series_prefix: "VSPL" });

  // Prefill the entry boxes with what is on the draft now, so nothing typed before is lost and edits are obvious.
  useEffect(() => {
    setErr(""); setShowCancel(false); setCancelReason("");
    setGst(invoice?.bill_to_gstin || ""); setState(/^\d{2}$/.test(invoice?.place_of_supply || "") ? (invoice?.place_of_supply as string) : "");
    const t: Record<string, { hsn: string; rate: string }> = {};
    (invoice?.lines || []).forEach((l) => { if (l.part_number && !t[l.part_number]) t[l.part_number] = { hsn: l.hsn_code || "", rate: l.gst_rate == null ? "" : String(l.gst_rate) }; });
    setTax(t);
    if (invoice?.status === "DRAFT") getInvoiceCompany().then((c) => c && setCo({ legal_name: c.legal_name || "", gstin: c.gstin || "", address: c.address || "", state_code: c.state_code || "", pan: c.pan || "", bank_details: c.bank_details || "", terms: c.terms || "", series_prefix: c.series_prefix || "VSPL" })).catch(() => {});
  }, [invoice?.id, invoice?.status]);
  if (!invoice) return <Modal isOpen={false} onClose={onClose} title="" children={null} />;
  const draft = invoice.status === "DRAFT";
  const parts = Array.from(new Set(invoice.lines.map((l) => l.part_number).filter(Boolean))) as string[];

  const run = async (fn: () => Promise<SalesInvoice | void>, msg?: string) => {
    setBusy(true); setErr("");
    try {
      const r = await fn();
      if (r) onChanged(r, msg);
    } catch (e: any) { setErr(errText(e, "That did not work.")); } finally { setBusy(false); }
  };
  const saveTax = () => run(async () => {
    if (invoice.customer_code && (state || gst)) await setCustomerTax(invoice.customer_code, { state_code: state || undefined, gst: gst || undefined });
    for (const p of parts) {
      const t = tax[p];
      if (t && (t.hsn || t.rate !== "")) await setPartTax(p, { hsn_code: t.hsn || undefined, gst_rate: t.rate !== "" ? Number(t.rate) : undefined });
    }
    return updateInvoiceDraft(invoice.id, {});            // re-reads the masters into the draft
  }, "Tax details saved.");

  const saveCompany = () => run(async () => {
    await saveInvoiceCompany(co as any);
    return updateInvoiceDraft(invoice.id, {});            // the draft picks up the company details
  }, "Company details saved.");

  return (
    <Modal isOpen={!!invoice} onClose={onClose} maxWidth="2xl"
      title={invoice.invoice_number ? `Invoice ${invoice.invoice_number}` : "Draft invoice"}
      subtitle={`${invoice.bill_to_name || ""} · ${STATUS[invoice.status][0]}${invoice.cancel_reason ? " · " + invoice.cancel_reason : ""}`}>
      <div className="space-y-4 text-xs">
        {err && <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 font-semibold text-rose-500">{err}</div>}

        {draft && invoice.issues.length > 0 && (
          <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 p-3">
            <div className="font-bold text-amber-700 dark:text-amber-400 mb-1">Fix these before you can issue:</div>
            <ul className="list-disc pl-4 space-y-0.5 text-amber-800 dark:text-amber-300">{invoice.issues.map((i) => <li key={i}>{i}</li>)}</ul>
          </div>
        )}


        {draft && canIssue && (
          <details open={invoice.issues.length > 0} className="rounded-xl border border-zinc-200 dark:border-zinc-800 p-3">
            <summary className="cursor-pointer font-bold">Enter or edit tax and company details</summary>
            <div className="mt-3 space-y-4">
              <div>
                <div className="mb-1 font-bold text-zinc-600 dark:text-zinc-300">Your company (the sender on the invoice)</div>
                <div className="grid grid-cols-2 gap-2">
                  <div><label className="font-bold">Legal name</label><input className={inputCls} value={co.legal_name} onChange={(e) => setCo({ ...co, legal_name: e.target.value })} /></div>
                  <div><label className="font-bold">GSTIN</label><input className={inputCls} value={co.gstin} onChange={(e) => setCo({ ...co, gstin: e.target.value.toUpperCase() })} /></div>
                  <div className="col-span-2"><label className="font-bold">Address</label><textarea rows={2} className={inputCls} value={co.address} onChange={(e) => setCo({ ...co, address: e.target.value })} /></div>
                  <div><label className="font-bold">State code (e.g. 29)</label><input className={inputCls} maxLength={2} value={co.state_code} onChange={(e) => setCo({ ...co, state_code: e.target.value })} /></div>
                  <div><label className="font-bold">PAN</label><input className={inputCls} value={co.pan} onChange={(e) => setCo({ ...co, pan: e.target.value.toUpperCase() })} /></div>
                  <div className="col-span-2"><label className="font-bold">Bank details</label><textarea rows={2} className={inputCls} value={co.bank_details} onChange={(e) => setCo({ ...co, bank_details: e.target.value })} /></div>
                </div>
                <button disabled={busy || !co.legal_name.trim()} onClick={saveCompany} className="mt-2 rounded-xl bg-blue-600 px-3 py-1.5 font-bold text-white disabled:opacity-50">Save company details</button>
              </div>
              <div className="border-t border-zinc-200 dark:border-zinc-800 pt-3">
                <div className="mb-1 font-bold text-zinc-600 dark:text-zinc-300">Customer and parts</div>
                <div className="grid grid-cols-2 gap-2">
                  <div><label className="font-bold">Customer GSTIN</label><input className={inputCls} placeholder="29AAAAA0000A1Z5" value={gst} onChange={(e) => setGst(e.target.value.toUpperCase())} /></div>
                  <div><label className="font-bold">Customer state code (place of supply)</label><input className={inputCls} maxLength={2} placeholder="29" value={state} onChange={(e) => setState(e.target.value)} /></div>
                </div>
                <div className="mt-2 space-y-2">
                  {parts.map((p) => (
                    <div key={p} className="grid grid-cols-3 gap-2 items-end">
                      <div className="font-mono font-bold pb-2">{p}</div>
                      <div><label className="font-bold">HSN code</label><input className={inputCls} value={tax[p]?.hsn || ""} onChange={(e) => setTax((t) => ({ ...t, [p]: { hsn: e.target.value, rate: t[p]?.rate ?? "" } }))} /></div>
                      <div><label className="font-bold">GST %</label><input type="number" min={0} className={inputCls} value={tax[p]?.rate ?? ""} onChange={(e) => setTax((t) => ({ ...t, [p]: { hsn: t[p]?.hsn || "", rate: e.target.value } }))} /></div>
                    </div>
                  ))}
                </div>
                <button disabled={busy} onClick={saveTax} className="mt-2 rounded-xl bg-amber-600 px-3 py-1.5 font-bold text-white disabled:opacity-50">Save customer and part tax details</button>
                <p className="mt-1 text-[11px] text-zinc-500">HSN and GST % are saved on the part, so every later invoice for that part uses them.</p>
              </div>
            </div>
          </details>
        )}

        <div className="grid grid-cols-2 gap-3 rounded-xl bg-zinc-50 dark:bg-zinc-900/60 p-3">
          <div><b>Bill to:</b> {invoice.bill_to_name}<br />GSTIN {invoice.bill_to_gstin || "—"}<br />Place of supply {invoice.place_of_supply || "—"}</div>
          <div><b>Customer PO:</b> {invoice.customer_po || "—"}<br /><b>Transporter:</b> {invoice.transporter || "—"} · {invoice.vehicle_number || "—"}<br /><b>Date:</b> {invoice.invoice_date || "—"}</div>
        </div>

        <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 overflow-x-auto">
          <table className="w-full">
            <thead><tr className="text-left text-[10px] uppercase text-zinc-500"><th className="p-2">PO / OAR / WO</th><th className="p-2">Part</th><th className="p-2">HSN</th><th className="p-2 text-right">Qty</th><th className="p-2 text-right">Rate</th><th className="p-2 text-right">GST %</th><th className="p-2 text-right">Amount</th></tr></thead>
            <tbody>
              {invoice.lines.map((l) => (
                <tr key={l.line_no} className="border-t border-zinc-100 dark:border-zinc-800">
                  <td className="p-2 font-mono text-[11px] leading-tight"><div>PO: {l.customer_po || "—"}</div><div>OAR: {l.oar_number || "—"}</div><div>WO: {l.wo_number}</div></td><td className="p-2">{l.part_number}</td><td className="p-2">{l.hsn_code || "—"}</td>
                  <td className="p-2 text-right">{l.qty}</td><td className="p-2 text-right">{inr(l.rate)}</td><td className="p-2 text-right">{l.gst_rate ?? "—"}</td><td className="p-2 text-right font-semibold">{inr(l.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="ml-auto w-64 space-y-0.5">
          <div className="flex justify-between"><span>Taxable value</span><b>{inr(invoice.taxable_total)}</b></div>
          {invoice.tax_mode === "INTER" && <div className="flex justify-between"><span>IGST</span><b>{inr(invoice.igst_total)}</b></div>}
          {invoice.tax_mode === "INTRA" && <><div className="flex justify-between"><span>CGST</span><b>{inr(invoice.cgst_total)}</b></div><div className="flex justify-between"><span>SGST</span><b>{inr(invoice.sgst_total)}</b></div></>}
          <div className="flex justify-between"><span>Round off</span><b>{inr(invoice.round_off)}</b></div>
          <div className="flex justify-between border-t border-zinc-300 dark:border-zinc-700 pt-1 text-sm"><span className="font-bold">Grand total</span><b>{inr(invoice.grand_total)}</b></div>
        </div>
        <div className="text-zinc-500">{invoice.amount_in_words}</div>

        {showCancel && (
          <div className="flex gap-2">
            <input className={inputCls} placeholder="Reason for cancelling (required)" value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} />
            <button disabled={busy || cancelReason.trim().length < 3} onClick={() => run(() => cancelSalesInvoice(invoice.id, cancelReason), "Invoice cancelled. Its number stays in the register.")} className="rounded-xl bg-rose-600 px-3 py-2 font-bold text-white disabled:opacity-50">Confirm cancel</button>
          </div>
        )}

        <div className="flex flex-wrap justify-end gap-2 pt-1">
          <button onClick={() => openInvoicePdf(invoice.id)} className="rounded-xl px-4 py-2 font-semibold bg-zinc-100 dark:bg-zinc-800"><FileText className="inline h-3.5 w-3.5" /> {draft ? "Preview PDF" : "Download PDF"}</button>
          {draft && canIssue && <button disabled={busy} onClick={() => run(async () => { await deleteInvoiceDraft(invoice.id); onDeleted(); })} className="rounded-xl px-4 py-2 font-semibold bg-zinc-100 dark:bg-zinc-800 text-rose-600">Delete draft</button>}
          {draft && canIssue && <button disabled={busy || invoice.issues.length > 0} onClick={() => run(() => issueSalesInvoice(invoice.id), "Invoice issued. You can now dispatch against it in the Dispatch Center.")} className="rounded-xl bg-emerald-600 px-4 py-2 font-bold text-white disabled:opacity-50">Issue invoice</button>}
          {invoice.status === "ISSUED" && canCancel && !showCancel && <button onClick={() => setShowCancel(true)} className="rounded-xl px-4 py-2 font-semibold bg-zinc-100 dark:bg-zinc-800 text-rose-600">Cancel invoice</button>}
          {invoice.status === "ISSUED" && <a href="/dispatch" className="rounded-xl bg-blue-600 px-4 py-2 font-bold text-white">Go to Dispatch</a>}
        </div>
      </div>
    </Modal>
  );
}

// --------------------------------------------------------------------------- seller details
function SettingsModal({ isOpen, onClose, onSaved }: { isOpen: boolean; onClose: () => void; onSaved: () => void }) {
  const empty: CompanyProfile = { legal_name: "", gstin: "", address: "", state_code: "", pan: "", bank_details: "", terms: "", series_prefix: "VSPL" };
  const [f, setF] = useState<CompanyProfile>(empty);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!isOpen) return;
    setErr("");
    getInvoiceCompany().then((c) => setF(c ? { ...empty, ...c, gstin: c.gstin || "", address: c.address || "", state_code: c.state_code || "", pan: c.pan || "", bank_details: c.bank_details || "", terms: c.terms || "" } : empty)).catch(() => setErr("Could not load settings."));
    // eslint-disable-next-line
  }, [isOpen]);
  const set = (k: keyof CompanyProfile) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF((p) => ({ ...p, [k]: e.target.value }));
  const save = async () => {
    setBusy(true); setErr("");
    try { await saveInvoiceCompany(f); onSaved(); onClose(); } catch (e: any) { setErr(errText(e, "Could not save.")); } finally { setBusy(false); }
  };
  return (
    <Modal isOpen={isOpen} onClose={onClose} title="Invoice settings" subtitle="Seller details printed on every invoice. The number prefix gives VSPL/26-27/0001." maxWidth="lg">
      <div className="space-y-3 text-xs">
        {err && <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 font-semibold text-rose-500">{err}</div>}
        <div className="grid grid-cols-2 gap-3">
          <div className="col-span-2"><label className="font-bold">Legal name *</label><input className={inputCls} value={f.legal_name} onChange={set("legal_name")} /></div>
          <div><label className="font-bold">GSTIN</label><input className={inputCls} value={f.gstin || ""} onChange={set("gstin")} /></div>
          <div><label className="font-bold">State code</label><input className={inputCls} maxLength={2} value={f.state_code || ""} onChange={set("state_code")} /></div>
          <div><label className="font-bold">PAN</label><input className={inputCls} value={f.pan || ""} onChange={set("pan")} /></div>
          <div><label className="font-bold">Invoice number prefix</label><input className={inputCls} value={f.series_prefix} onChange={set("series_prefix")} /></div>
          <div className="col-span-2"><label className="font-bold">Address</label><textarea rows={2} className={inputCls} value={f.address || ""} onChange={set("address")} /></div>
          <div className="col-span-2"><label className="font-bold">Bank details</label><textarea rows={2} className={inputCls} value={f.bank_details || ""} onChange={set("bank_details")} /></div>
        </div>
        <div className="flex justify-end gap-2">
          <button onClick={onClose} className="rounded-xl px-4 py-2 font-semibold bg-zinc-100 dark:bg-zinc-800">Close</button>
          <button disabled={busy || f.legal_name.trim().length < 2} onClick={save} className="rounded-xl bg-blue-600 px-4 py-2 font-bold text-white disabled:opacity-50">Save</button>
        </div>
      </div>
    </Modal>
  );
}
