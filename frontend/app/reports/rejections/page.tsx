"use client";
import React, { useEffect, useState } from "react";
import { Download, RefreshCw, AlertTriangle } from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import {
  getRejectionValueReport,
  getRejectionValueXlsxUrl,
  downloadFile,
  RejectionValueReportResponse,
} from "@/lib/api";

// Plant day = India time, so "today" does not flip at the wrong hour for a browser in another timezone.
const istToday = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
const inr = (n: number) => "₹" + n.toLocaleString("en-IN", { maximumFractionDigits: 2 });

export default function RejectionValueReportPage() {
  const [fromDate, setFromDate] = useState<string>(istToday());
  const [toDate, setToDate] = useState<string>(istToday());
  const [report, setReport] = useState<RejectionValueReportResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      setReport(await getRejectionValueReport({ from_date: fromDate, to_date: toDate }));
    } catch (err: any) {
      setError(
        err?.response?.status === 403
          ? "This report is only for Admin and Accounts."
          : err?.response?.data?.detail || "Failed to load the report."
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromDate, toDate]);

  const exportCsv = async () => {
    setDownloading(true);
    try {
      await downloadFile(getRejectionValueXlsxUrl({ from_date: fromDate, to_date: toDate }), `Rejection_Value_Report_${fromDate}_${toDate}.xlsx`);
    } catch (err: any) {
      alert("Failed to download Excel: " + (err?.message || "Unknown error"));
    } finally {
      setDownloading(false);
    }
  };

  const setRange = (days: number) => {
    const end = istToday();
    const d = new Date(end + "T00:00:00");
    d.setDate(d.getDate() - (days - 1));
    setFromDate(d.toLocaleDateString("en-CA"));
    setToDate(end);
  };

  return (
    <AppShell>
      <div className="space-y-6 max-w-7xl mx-auto pb-12">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold text-slate-900 dark:text-white flex items-center gap-2">
              <AlertTriangle className="h-6 w-6 text-rose-500" /> Daily Rejection Value
            </h1>
            <p className="text-sm text-slate-500 mt-1">
              Rejected pieces (after Quality decision) valued at product price. Day = India plant day of the decision.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button onClick={() => setRange(1)} className="rounded-md border px-3 py-1.5 text-xs font-semibold">Today</button>
            <button onClick={() => setRange(7)} className="rounded-md border px-3 py-1.5 text-xs font-semibold">Last 7 days</button>
            <button onClick={() => setRange(30)} className="rounded-md border px-3 py-1.5 text-xs font-semibold">Last 30 days</button>
            <input type="date" value={fromDate} max={toDate} onChange={(e) => e.target.value && setFromDate(e.target.value)} className="rounded-md border px-2 py-1.5 text-sm" />
            <span className="text-slate-400">to</span>
            <input type="date" value={toDate} min={fromDate} onChange={(e) => e.target.value && setToDate(e.target.value)} className="rounded-md border px-2 py-1.5 text-sm" />
            <button onClick={load} className="rounded-md border p-2" title="Refresh"><RefreshCw className="h-4 w-4" /></button>
            <button onClick={exportCsv} disabled={downloading} className="inline-flex items-center gap-1 rounded-md bg-indigo-600 px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-60">
              <Download className="h-4 w-4" /> Excel
            </button>
          </div>
        </div>

        {error && <div className="rounded-md border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">{error}</div>}
        {loading && !report && <div className="text-sm text-slate-500">Loading...</div>}

        {report && (
          <>
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="rounded-lg border p-4"><div className="text-xs text-slate-500">Rejection value</div><div className="text-2xl font-bold text-rose-600" data-testid="total-value">{inr(report.total_value)}</div></div>
              <div className="rounded-lg border p-4"><div className="text-xs text-slate-500">Rejected pieces</div><div className="text-2xl font-bold">{report.total_pieces.toLocaleString("en-IN")}</div></div>
              <div className="rounded-lg border p-4"><div className="text-xs text-slate-500">Quality tickets</div><div className="text-2xl font-bold">{report.total_tickets}</div></div>
              <div className="rounded-lg border p-4"><div className="text-xs text-slate-500">Pieces without a price</div><div className={`text-2xl font-bold ${report.unpriced_pieces ? "text-amber-600" : ""}`}>{report.unpriced_pieces}</div></div>
            </div>
            {report.unpriced_pieces > 0 && (
              <div className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
                {report.unpriced_pieces} rejected pieces have no price in PO Master or Schedule, so they are NOT in the value total. Rows marked "No price" below.
              </div>
            )}

            <div className="grid md:grid-cols-2 gap-4">
              <div className="rounded-lg border overflow-x-auto">
                <div className="px-4 py-2 font-semibold text-sm border-b">By day</div>
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-xs text-slate-500"><th className="px-4 py-2">Date</th><th className="px-2 text-right">Tickets</th><th className="px-2 text-right">Pieces</th><th className="px-4 text-right">Value</th></tr></thead>
                  <tbody>
                    {report.daily.length === 0 && <tr><td colSpan={4} className="px-4 py-4 text-slate-500">No rejections decided in this period.</td></tr>}
                    {report.daily.map((d) => (
                      <tr key={d.day} className="border-t"><td className="px-4 py-2">{d.day}</td><td className="px-2 text-right">{d.tickets}</td><td className="px-2 text-right">{d.pieces}</td><td className="px-4 text-right font-medium">{inr(d.value)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="rounded-lg border overflow-x-auto">
                <div className="px-4 py-2 font-semibold text-sm border-b">By defect</div>
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-xs text-slate-500"><th className="px-4 py-2">Defect</th><th className="px-2 text-right">Pieces</th><th className="px-4 text-right">Value</th></tr></thead>
                  <tbody>
                    {report.by_defect.length === 0 && <tr><td colSpan={3} className="px-4 py-4 text-slate-500">Nothing to show.</td></tr>}
                    {report.by_defect.map((d, i) => (
                      <tr key={(d.defect_code || "none") + i} className="border-t"><td className="px-4 py-2">{d.defect_name || d.defect_code || "Not recorded"}</td><td className="px-2 text-right">{d.pieces}</td><td className="px-4 text-right font-medium">{inr(d.value)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="rounded-lg border overflow-x-auto">
              <div className="px-4 py-2 font-semibold text-sm border-b">Rejection details</div>
              <table className="w-full text-sm">
                <thead><tr className="text-left text-xs text-slate-500">
                  <th className="px-4 py-2">Date</th><th>MRB</th><th>Work order</th><th>Customer</th><th>Part</th><th>Defect</th>
                  <th className="text-right">Pieces</th><th className="text-right">Unit price</th><th className="px-4 text-right">Value</th>
                </tr></thead>
                <tbody>
                  {report.items.length === 0 && <tr><td colSpan={9} className="px-4 py-4 text-slate-500">No rejections decided in this period.</td></tr>}
                  {report.items.map((i) => (
                    <tr key={i.mrb_number} className="border-t">
                      <td className="px-4 py-2 whitespace-nowrap">{i.day}</td><td>{i.mrb_number}</td><td>{i.work_order_number || "-"}</td><td>{i.customer || "-"}</td>
                      <td>{i.part_number || "-"}</td><td>{i.defect_name || i.defect_code || "-"}</td><td className="text-right">{i.pieces}</td>
                      <td className="text-right">{i.unit_price == null ? <span className="text-amber-600">No price</span> : inr(i.unit_price)}</td>
                      <td className="px-4 text-right font-medium">{inr(i.value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </AppShell>
  );
}
