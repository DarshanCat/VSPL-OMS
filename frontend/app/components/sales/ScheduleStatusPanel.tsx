"use client";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  BarList, Card, Column, CustomerPicker, CustomerStrip, DataTable, dmy, EditPriceButton, ErrorBanner, inrCompact, inrFull, Kpi, Loading, MonthChart, PeriodTable,
  PriceEditDialog, PriceEditRow, ReportHeader, ShareBar,
} from "@/app/components/sales/SalesUi";
import { downloadScheduleStatusExcel, getScheduleStatus, ScheduleStatus, ScheduleStatusItem } from "@/lib/api";

const STATUS_STYLE: Record<string, { badge: string; dot: string }> = {
  scheduled: { badge: "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300", dot: "#71717a" },
  awaiting_po: { badge: "bg-amber-100 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300", dot: "#f59e0b" },
  po_received: { badge: "bg-blue-100 text-blue-700 dark:bg-blue-950/50 dark:text-blue-300", dot: "#2563eb" },
  matched: { badge: "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300", dot: "#10b981" },
  cancelled: { badge: "bg-rose-100 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300", dot: "#f43f5e" },
};
const STATUS_LABEL: Record<string, string> = {
  scheduled: "Scheduled", awaiting_po: "Awaiting PO", po_received: "PO received", matched: "Matched", cancelled: "Cancelled",
};

/** Customer Schedule Status: schedules not yet turned into an order, by required month (one tab of the PO Master dashboard). */
export function ScheduleStatusPanel() {
  const [data, setData] = useState<ScheduleStatus | null>(null);
  const [bucket, setBucket] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [downloading, setDownloading] = useState(false);
  const [editRow, setEditRow] = useState<PriceEditRow | null>(null);
  const [notice, setNotice] = useState("");
  const [customer, setCustomer] = useState("");   // "" = every customer

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setData(await getScheduleStatus());
    } catch (e: any) {
      const d = e?.response?.data?.detail;
      setError(typeof d === "string" ? d : e?.message || "Could not load the report.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const download = async () => {
    setDownloading(true);
    setError("");
    try {
      await downloadScheduleStatusExcel();
    } catch (e: any) {
      setError(e?.message || "Download failed.");
    } finally {
      setDownloading(false);
    }
  };

  const items = useMemo(() => {
    if (!data) return [];
    const all = customer ? data.items.filter((i) => i.customer === customer) : data.items;
    if (!bucket) return all;
    if (bucket === "__overdue") return all.filter((i) => !!i.date && i.date < data.as_of);
    if (bucket === "__awaiting") return all.filter((i) => i.status === "awaiting_po");
    if (bucket === "__noprice") return all.filter((i) => !i.has_price);
    if (bucket === "__oar_done") return all.filter((i) => i.oar_qty > 0);
    if (bucket === "__oar_not_done") return all.filter((i) => i.not_oar_qty > 0);
    return all.filter((i) => i.bucket === bucket);
  }, [data, bucket, customer]);
  const bucketLabel =
    bucket === "__overdue" ? "Overdue schedules" : bucket === "__awaiting" ? "Awaiting PO" : bucket === "__noprice" ? "Schedules without price"
      : bucket === "__oar_done" ? "Schedules with an OAR" : bucket === "__oar_not_done" ? "Schedules with pieces not yet in an OAR"
      : data?.buckets.find((b) => b.key === bucket)?.label;
  const openView = (key: string | null) => {
    setBucket(key);
    setTimeout(() => document.getElementById("schedules-open-list")?.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
  };
  const chartRows = useMemo(() => (data?.buckets || []).map((b) => ({ key: b.key, label: b.label.replace(" Delivery", ""), value: b.value })), [data]);
  const statusTotal = useMemo(() => (data?.status_split || []).reduce((a, s) => a + s.count, 0), [data]);

  const columns: Column<ScheduleStatusItem>[] = useMemo(
    () => [
      { key: "schedule", label: "Schedule", value: (r) => r.schedule, render: (r) => <span className="font-mono font-semibold">{r.schedule}</span> },
      { key: "customer", label: "Customer", value: (r) => r.customer },
      { key: "ref", label: "Customer ref", value: (r) => r.customer_ref },
      { key: "part", label: "Part", value: (r) => r.part },
      { key: "qty", label: "Qty", align: "right", value: (r) => r.qty, render: (r) => r.qty.toLocaleString("en-IN") },
      {
        key: "price", label: "Unit price", align: "right", value: (r) => r.unit_price,
        render: (r) => (
          <span className="inline-flex items-center justify-end gap-1.5 whitespace-nowrap">
            {r.unit_price ? r.unit_price.toLocaleString("en-IN") : <span className="text-amber-600 font-semibold">no price</span>}
            <EditPriceButton
              compact
              target={r.price_target}
              onClick={() => r.price_target && setEditRow({ ref: r.schedule, customer: r.customer, part: r.part, qty: r.qty, unitPrice: r.unit_price, target: r.price_target })}
            />
          </span>
        ),
      },
      { key: "value", label: "Value", align: "right", value: (r) => r.value, render: (r) => <span className="font-bold">{inrFull(r.value)}</span> },
      { key: "status", label: "Status", value: (r) => STATUS_LABEL[r.status] || r.status, render: (r) => <span className={`rounded-md px-1.5 py-0.5 text-[10px] font-bold ${STATUS_STYLE[r.status]?.badge || ""}`}>{STATUS_LABEL[r.status] || r.status}</span> },
      { key: "date", label: "Required", align: "right", value: (r) => r.date, render: (r) => dmy(r.date) },
      { key: "oardone", label: "OAR done", align: "right", value: (r) => r.oar_qty, render: (r) => r.oar_qty.toLocaleString("en-IN") },
      {
        key: "oarnot", label: "Not in OAR", align: "right", value: (r) => r.not_oar_qty,
        render: (r) => <span className={r.not_oar_qty ? "font-semibold text-amber-600" : ""}>{r.not_oar_qty.toLocaleString("en-IN")}</span>,
      },
    ],
    [],
  );

  return (
    <>
      <div className="max-w-6xl mx-auto space-y-5">
        <ReportHeader
          eyebrow="Sales"
          title="Customer Schedule Status"
          subtitle="Schedules not yet converted to an order, by required month"
          asOf={data?.as_of}
          backHref="/masters/schedules"
          backLabel="Schedule Master"
          hideBack
          loading={loading}
          downloading={downloading}
          canDownload={!!data}
          onRefresh={load}
          onDownload={download}
        />
        <div className="no-print flex flex-wrap items-center gap-2 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2">
          <span className="text-xs font-bold text-zinc-600 dark:text-zinc-300">Customer</span>
          <CustomerPicker customers={data?.customers || []} value={customer} onChange={setCustomer} countLabel="schedules" />
          <span className="text-[11px] text-zinc-500">{customer ? "The Open schedules table below shows only this customer." : "Search a customer to see how many pieces are allocated to them."}</span>
        </div>
        {customer && (data?.customers || []).find((c) => c.customer === customer) && (
          <CustomerStrip countLabel="schedules" c={(data?.customers || []).find((c) => c.customer === customer)!} />
        )}
        <ErrorBanner message={error} onClose={() => setError("")} />
        {notice && (
          <div className="no-print flex items-start justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50 dark:border-emerald-900 dark:bg-emerald-950/40 p-3 text-xs font-semibold text-emerald-800 dark:text-emerald-300">
            <span>{notice}</span>
            <button type="button" aria-label="Dismiss" onClick={() => setNotice("")}>×</button>
          </div>
        )}

        {!data ? (
          <Loading />
        ) : (
          <>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Kpi tone="hero" label="Open schedule value" onClick={() => openView(null)} active={!bucket} money={data.total.value} sub={`${data.total.count.toLocaleString("en-IN")} open schedules`} foot={`${data.total.qty.toLocaleString("en-IN")} pcs scheduled`} />
              <Kpi tone="amber" label="Awaiting PO" onClick={() => openView("__awaiting")} active={bucket === "__awaiting"} money={data.awaiting_po.value} sub={`${data.awaiting_po.count.toLocaleString("en-IN")} schedules without a PO`} />
              <Kpi tone="red" label="Overdue" onClick={() => openView("__overdue")} active={bucket === "__overdue"} money={data.overdue.value} sub={`${data.overdue.count.toLocaleString("en-IN")} schedules past required date`} />
              <Kpi tone="neutral" label="Schedules without price" onClick={() => openView("__noprice")} active={bucket === "__noprice"} count={data.no_price_count} sub={data.no_price_count ? "counted as ₹0 value" : "every schedule is priced"} />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Kpi tone="blue" label="OAR done · pieces" onClick={() => openView("__oar_done")} active={bucket === "__oar_done"} count={data.oar.done.qty}
                sub={`${data.oar.done.count.toLocaleString("en-IN")} ${data.oar.done.count === 1 ? "schedule" : "schedules"} · ${inrCompact(data.oar.done.value)}`} foot="Scheduled pieces already in an OAR" />
              <Kpi tone="amber" label="OAR not done · pieces" onClick={() => openView("__oar_not_done")} active={bucket === "__oar_not_done"} count={data.oar.not_done.qty}
                sub={`${data.oar.not_done.count.toLocaleString("en-IN")} ${data.oar.not_done.count === 1 ? "schedule" : "schedules"} · ${inrCompact(data.oar.not_done.value)}`} foot="Scheduled pieces with no OAR yet" />
            </div>

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
              <Card className="lg:col-span-2" title="Schedule value by required month" hint="Click a column to filter the schedules below">
                <MonthChart rows={chartRows} series={[{ key: "value", label: "Schedule value", color: "#2563eb" }]} activeKey={bucket} onSelect={setBucket} />
              </Card>
              <Card title="By status" hint="All schedules, including converted and cancelled">
                <ul className="space-y-3">
                  {data.status_split.map((s) => (
                    <li key={s.status}>
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="inline-flex items-center gap-2 font-semibold text-zinc-800 dark:text-zinc-100">
                          <span className="h-2.5 w-2.5 rounded-sm" style={{ background: STATUS_STYLE[s.status]?.dot }} /> {s.label}
                        </span>
                        <span className="whitespace-nowrap tabular-nums text-zinc-500">
                          <b className="text-zinc-900 dark:text-zinc-50" title={inrFull(s.value)}>{inrCompact(s.value)}</b> · {s.count}
                        </span>
                      </div>
                      <div className="mt-1"><ShareBar pct={statusTotal ? (s.count / statusTotal) * 100 : 0} color={STATUS_STYLE[s.status]?.dot} /></div>
                    </li>
                  ))}
                </ul>
              </Card>
            </div>

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
              <Card className="lg:col-span-2" title="Summary by period" hint="Click a row to filter the schedules below">
                <PeriodTable rows={data.buckets} activeKey={bucket} onSelect={setBucket} total={data.total} countLabel="Schedules" />
              </Card>
              <Card title="Top customers" hint="By open schedule value">
                <BarList rows={data.top_customers.map((c) => ({ label: c.customer, value: c.value, sub: `${c.count} schedules` }))} />
              </Card>
            </div>

            <div id="schedules-open-list" className="scroll-mt-4" />
            <DataTable
              title="Open schedules"
              rows={items}
              columns={columns}
              filterLabel={bucketLabel || null}
              onClearFilter={() => setBucket(null)}
              rowKey={(r, i) => `${r.schedule}-${i}`}
            />
          </>
        )}
      </div>
      {editRow && (
        <PriceEditDialog
          row={editRow}
          onClose={() => setEditRow(null)}
          onSaved={async (msg) => { setEditRow(null); setNotice(msg); await load(); }}
        />
      )}
    </>
  );
}
