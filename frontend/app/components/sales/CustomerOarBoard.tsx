"use client";
import React, { useMemo, useState } from "react";
import { Card, Column, DataTable, dmy, inrCompact, inrFull } from "@/app/components/sales/SalesUi";
import type { CustomerOarRow, OarBucket, OarMonthCell, SalesOrderStatus, SalesStatusItem } from "@/lib/api";

// BDA view: for every customer, the pending value split into "OAR done" (an accepted order, still to dispatch) and
// "OAR pending" (PO line / schedule pieces with no OAR yet). Every figure opens the detailed lines below it.
// Read-only: it only reshapes what the Sales Order Status report already returns.

type Kind = "all" | "done" | "pending" | "overdue";
type Drill = { customer: string | null; kind: Kind; oar?: string; month?: string; monthLabel?: string };   // customer null = every customer

const KIND_LABEL: Record<Kind, string> = { all: "All open lines", done: "OAR done", pending: "OAR pending", overdue: "Overdue" };
const n0 = (x: number) => x.toLocaleString("en-IN");
const pct = (x?: number) => `${(x ?? 0).toFixed(x && x % 1 === 0 ? 0 : 1)}%`;

function Fig({ b, tone, onClick, label }: { b: OarBucket; tone: string; onClick: () => void; label: string }) {
  const empty = b.count === 0;
  return (
    <button
      type="button" onClick={onClick} disabled={empty} aria-label={label}
      className={`block w-full rounded-lg px-2 py-1 text-right leading-tight transition ${empty ? "cursor-default opacity-40" : "hover:bg-zinc-100 dark:hover:bg-zinc-800"}`}
    >
      <span className={`block text-sm font-extrabold tabular-nums ${tone}`}>{n0(b.count)}</span>
      <span className="block text-[11px] font-semibold tabular-nums text-zinc-700 dark:text-zinc-200" title={inrFull(b.value)}>{inrCompact(b.value)}</span>
      <span className="block text-[10px] tabular-nums text-zinc-500">{pct(b.pct_value)} of value</span>
    </button>
  );
}

/** Month-wise: for one customer (or all), how many OARs are done and how many lines are pending in each plan month. */
function MonthCard({ cells, customers, value, onPick, onOpen }: {
  cells: OarMonthCell[]; customers: string[]; value: string; onPick: (c: string) => void;
  onOpen: (month: string, label: string, kind: Kind) => void;
}) {
  const mine = cells.filter((c) => (value ? c.customer === value : c.customer === null));
  const tot = mine.reduce((a, c) => ({
    count: a.count + c.total.count, qty: a.qty + c.total.qty, value: a.value + c.total.value,
    dc: a.dc + c.done.count, dq: a.dq + c.done.qty, dv: a.dv + c.done.value,
    nc: a.nc + c.not_done.count, nq: a.nq + c.not_done.qty, nv: a.nv + c.not_done.value, od: a.od + c.overdue_count,
  }), { count: 0, qty: 0, value: 0, dc: 0, dq: 0, dv: 0, nc: 0, nq: 0, nv: 0, od: 0 });
  const Btn = ({ children, onClick, off }: { children: React.ReactNode; onClick: () => void; off?: boolean }) => (
    <button type="button" onClick={onClick} disabled={off} className={`rounded-lg px-2 py-1 text-right leading-tight ${off ? "cursor-default opacity-40" : "hover:bg-zinc-100 dark:hover:bg-zinc-800"}`}>{children}</button>
  );
  const part = (count: number, qty: number, val: number, p: number | undefined, tone: string, onClick: () => void) => (
    <Btn onClick={onClick} off={count === 0}>
      <span className={`block text-sm font-extrabold tabular-nums ${tone}`}>{n0(count)} <span className="text-[10px] font-semibold text-zinc-500">{count === 1 ? "line" : "lines"}</span></span>
      <span className="block text-[11px] font-semibold tabular-nums text-zinc-700 dark:text-zinc-200" title={inrFull(val)}>{inrCompact(val)} · {n0(qty)} pcs</span>
      {p !== undefined && <span className="block text-[10px] tabular-nums text-zinc-500">{pct(p)}</span>}
    </Btn>
  );
  return (
    <Card
      title="OARs by plan month"
      hint="Month each line is planned for: revised commitment date, else the commitment date the team assigned, else the delivery / required date (PO lines and schedules). Click a figure for the lines."
      right={
        <select value={value} onChange={(e) => onPick(e.target.value)} aria-label="Customer for the month-wise view"
          className="no-print max-w-[16rem] rounded-xl border border-zinc-200 bg-zinc-50 px-2 py-1.5 text-xs dark:border-zinc-700 dark:bg-zinc-950">
          <option value="">All customers</option>
          {customers.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
      }
    >
      <div className="overflow-x-auto">
        <table className="min-w-full text-xs">
          <thead>
            <tr className="border-b border-zinc-200 text-[10px] uppercase tracking-wider text-zinc-500 dark:border-zinc-800">
              <th className="px-3 py-2 text-left font-bold">Month</th>
              <th className="px-3 py-2 text-right font-bold">Open lines</th>
              <th className="px-3 py-2 text-right font-bold">Pending value</th>
              <th className="px-3 py-2 text-right font-bold text-emerald-600">OAR done</th>
              <th className="px-3 py-2 text-right font-bold text-rose-600">OAR pending</th>
              <th className="px-3 py-2 text-right font-bold text-red-600">Overdue</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
            {mine.map((c) => (
              <tr key={c.month} className="hover:bg-zinc-50/70 dark:hover:bg-zinc-800/30">
                <td className="px-3 py-2 font-bold">
                  <button type="button" onClick={() => onOpen(c.month, c.label, "all")} className="text-blue-700 hover:underline dark:text-blue-300">{c.label}</button>
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{n0(c.total.count)}</td>
                <td className="px-3 py-2 text-right font-bold tabular-nums" title={inrFull(c.total.value)}>{inrCompact(c.total.value)}<span className="block text-[10px] font-normal text-zinc-500">{n0(c.total.qty)} pcs</span></td>
                <td className="px-1 py-1">{part(c.done.count, c.done.qty, c.done.value, c.done.pct_value, "text-emerald-600", () => onOpen(c.month, c.label, "done"))}</td>
                <td className="px-1 py-1">{part(c.not_done.count, c.not_done.qty, c.not_done.value, c.not_done.pct_value, "text-rose-600", () => onOpen(c.month, c.label, "pending"))}</td>
                <td className="px-3 py-2 text-right tabular-nums font-semibold text-red-600">{c.overdue_count ? n0(c.overdue_count) : "—"}</td>
              </tr>
            ))}
            {!mine.length && <tr><td colSpan={6} className="px-3 py-6 text-center text-zinc-400">No open lines.</td></tr>}
            {mine.length > 1 && (
              <tr className="bg-zinc-50 font-bold dark:bg-zinc-800/50">
                <td className="px-3 py-2">Total</td>
                <td className="px-3 py-2 text-right tabular-nums">{n0(tot.count)}</td>
                <td className="px-3 py-2 text-right tabular-nums">{inrCompact(tot.value)}<span className="block text-[10px] font-normal text-zinc-500">{n0(tot.qty)} pcs</span></td>
                <td className="px-3 py-2 text-right tabular-nums text-emerald-600">{n0(tot.dc)} <span className="block text-[11px] text-zinc-700 dark:text-zinc-200">{inrCompact(tot.dv)} · {n0(tot.dq)} pcs</span></td>
                <td className="px-3 py-2 text-right tabular-nums text-rose-600">{n0(tot.nc)} <span className="block text-[11px] text-zinc-700 dark:text-zinc-200">{inrCompact(tot.nv)} · {n0(tot.nq)} pcs</span></td>
                <td className="px-3 py-2 text-right tabular-nums text-red-600">{tot.od ? n0(tot.od) : "—"}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

export function CustomerOarBoard({ data }: { data: SalesOrderStatus }) {
  const [drill, setDrill] = useState<Drill | null>(null);
  const [monthCust, setMonthCust] = useState<string>("");     // "" = all customers
  const board = data.oar_by_customer;
  const rows = board?.rows || [];

  const open = (d: Drill) => {
    setDrill(d);
    setTimeout(() => document.getElementById("bda-oar-detail")?.scrollIntoView({ behavior: "smooth", block: "start" }), 60);
  };

  const detail = useMemo(() => {
    if (!drill) return [];
    return data.items.filter((i) => {
      if (drill.customer !== null && (i.customer || "(no customer)") !== drill.customer) return false;
      if (drill.month && (i.plan_month || "NODATE") !== drill.month) return false;
      if (drill.oar) return i.oar_number === drill.oar;
      if (drill.kind === "done") return !!i.oar_done;
      if (drill.kind === "pending") return !i.oar_done;
      if (drill.kind === "overdue") return !!i.overdue;
      return true;
    });
  }, [drill, data.items]);

  const columns: Column<SalesStatusItem>[] = useMemo(() => [
    { key: "customer", label: "Customer", value: (r) => r.customer },
    { key: "po", label: "PO / Schedule ref", value: (r) => r.po, render: (r) => <span className="font-mono font-semibold">{r.po || "—"}</span> },
    { key: "line", label: "PO line", align: "right", value: (r) => r.line_no ?? null, render: (r) => (r.line_no ? `#${r.line_no}` : "—") },
    { key: "part", label: "Part", value: (r) => r.part },
    { key: "description", label: "Part description", value: (r) => r.description || "", render: (r) => <span className="text-zinc-600 dark:text-zinc-300">{r.description || "—"}</span> },
    { key: "qty", label: "Pending qty", align: "right", value: (r) => r.pending_qty, render: (r) => n0(r.pending_qty) },
    { key: "price", label: "Unit price", align: "right", value: (r) => r.unit_price, render: (r) => (r.unit_price ? n0(r.unit_price) : <span className="font-semibold text-amber-600">no price</span>) },
    { key: "value", label: "Pending value", align: "right", value: (r) => r.value, render: (r) => <span className="font-bold">{inrFull(r.value)}</span> },
    {
      key: "date", label: "Delivery", align: "right", value: (r) => r.date,
      render: (r) => (
        <span className="inline-flex items-center justify-end gap-1.5 whitespace-nowrap">
          {dmy(r.date)}
          {r.overdue && <span className="rounded-md bg-red-100 px-1.5 py-0.5 text-[10px] font-bold text-red-700 dark:bg-red-950/50 dark:text-red-300">Overdue</span>}
        </span>
      ),
    },
    {
      key: "commit", label: "Commitment", align: "right", value: (r) => r.revised_commitment_date || r.commitment_date || null,
      render: (r) => (
        <span className="whitespace-nowrap">
          {r.commitment_date ? dmy(r.commitment_date) : <span className="text-zinc-400">—</span>}
          {r.revised_commitment_date && <span className="block text-[10px] font-semibold text-amber-600">revised {dmy(r.revised_commitment_date)}</span>}
        </span>
      ),
    },
    { key: "month", label: "Plan month", value: (r) => r.plan_month || "", render: (r) => <span className="font-semibold">{r.plan_month_label || "—"}</span> },
    {
      key: "oarno", label: "OAR no.", value: (r) => r.oar_number || "",
      render: (r) => r.oar_number
        ? <button type="button" onClick={() => open({ customer: r.customer || "(no customer)", kind: "all", oar: r.oar_number })} className="font-mono font-semibold text-blue-600 hover:underline" title="Show only this OAR">{r.oar_number}</button>
        : <span className="text-zinc-400">—</span>,
    },
    {
      key: "oar", label: "OAR status", value: (r) => r.oar_status || "",
      render: (r) => {
        const st = r.oar_status || (r.source === "OAR" ? "Done" : "Not done");
        const tone = st === "Done" ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300"
          : st.startsWith("Partly") ? "bg-amber-100 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300"
          : "bg-rose-100 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300";
        return <span className={`whitespace-nowrap rounded-md px-1.5 py-0.5 text-[10px] font-bold ${tone}`}>{st}</span>;
      },
    },
  // eslint-disable-next-line react-hooks/exhaustive-deps
  ], []);

  if (!board || !rows.length) {
    return <Card title="OAR done vs pending by customer" hint="BDA view"><p className="py-6 text-center text-xs text-zinc-400">No open orders to show.</p></Card>;
  }

  const Row = ({ r, strong }: { r: CustomerOarRow; strong?: boolean }) => {
    const cust = strong ? null : r.customer;
    const donePct = r.done.pct_value ?? 0;
    const isActive = drill && drill.customer === cust && !drill.oar;
    return (
      <tr className={`${strong ? "bg-zinc-50 dark:bg-zinc-800/50 font-bold" : "hover:bg-zinc-50/70 dark:hover:bg-zinc-800/30"} ${isActive ? "ring-1 ring-inset ring-blue-400" : ""}`}>
        <td className="px-3 py-2">
          <button type="button" onClick={() => { setMonthCust(cust ?? ""); open({ customer: cust, kind: "all" }); }} className="text-left font-bold text-blue-700 hover:underline dark:text-blue-300" title="Show every open line and the month-wise split">
            {r.customer}
          </button>
          <span className="block text-[10px] font-normal text-zinc-500">{n0(r.total.count)} open lines · {n0(r.oar_count)} {r.oar_count === 1 ? "OAR" : "OARs"} done</span>
        </td>
        <td className="px-3 py-2 text-right tabular-nums">
          <button type="button" onClick={() => open({ customer: cust, kind: "all" })} className="rounded-lg px-2 py-1 text-right hover:bg-zinc-100 dark:hover:bg-zinc-800" aria-label={`All open lines ${r.customer}`}>
            <span className="block text-sm font-extrabold text-zinc-900 dark:text-zinc-50" title={inrFull(r.total.value)}>{inrCompact(r.total.value)}</span>
            <span className="block text-[10px] font-normal text-zinc-500">{n0(r.total.qty)} pcs</span>
          </button>
        </td>
        <td className="px-1 py-1"><Fig b={r.done} tone="text-emerald-600" label={`OAR done ${r.customer}`} onClick={() => open({ customer: cust, kind: "done" })} /></td>
        <td className="px-1 py-1"><Fig b={r.not_done} tone="text-rose-600" label={`OAR pending ${r.customer}`} onClick={() => open({ customer: cust, kind: "pending" })} /></td>
        <td className="hidden px-3 py-2 sm:table-cell" style={{ minWidth: 110 }}>
          <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-rose-200 dark:bg-rose-950/60" title={`${pct(donePct)} of pending value has an OAR`}>
            <div className="h-full bg-emerald-500" style={{ width: `${Math.min(100, donePct)}%` }} />
          </div>
          <span className="mt-0.5 block text-[10px] text-zinc-500">{pct(donePct)} covered by OAR</span>
        </td>
        <td className="px-1 py-1">
          <Fig
            b={{ count: r.total.overdue_count, qty: 0, value: r.total.overdue_value, overdue_count: 0, overdue_value: 0, pct_value: r.total.value ? Math.round((r.total.overdue_value * 1000) / r.total.value) / 10 : 0 }}
            tone="text-red-600" label={`Overdue ${r.customer}`} onClick={() => open({ customer: cust, kind: "overdue" })}
          />
        </td>
      </tr>
    );
  };

  return (
    <>
      <Card
        title="BDA view: OAR done vs pending, by customer"
        hint="OAR done = accepted order still to dispatch. OAR pending = PO-line / schedule pieces with no OAR yet. Click any customer or figure for the lines behind it."
      >
        <div className="overflow-x-auto">
          <table className="min-w-full text-xs">
            <thead>
              <tr className="border-b border-zinc-200 text-[10px] uppercase tracking-wider text-zinc-500 dark:border-zinc-800">
                <th className="px-3 py-2 text-left font-bold">Customer</th>
                <th className="px-3 py-2 text-right font-bold">Pending value</th>
                <th className="px-3 py-2 text-right font-bold text-emerald-600">OAR done<span className="block normal-case tracking-normal font-normal">orders · value</span></th>
                <th className="px-3 py-2 text-right font-bold text-rose-600">OAR pending<span className="block normal-case tracking-normal font-normal">lines · value</span></th>
                <th className="hidden px-3 py-2 text-left font-bold sm:table-cell">Coverage</th>
                <th className="px-3 py-2 text-right font-bold text-red-600">Overdue<span className="block normal-case tracking-normal font-normal">lines · value</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800">
              {rows.map((r) => <Row key={r.customer} r={r} />)}
              {rows.length > 1 && <Row r={board.total} strong />}
            </tbody>
          </table>
        </div>
      </Card>

      <MonthCard
        cells={data.oar_by_month || []}
        customers={rows.map((r) => r.customer)}
        value={monthCust}
        onPick={setMonthCust}
        onOpen={(month, monthLabel, kind) => open({ customer: monthCust || null, kind, month, monthLabel })}
      />

      <div id="bda-oar-detail" className="scroll-mt-4" />
      {drill && (
        <DataTable
          title={`${drill.oar ? `OAR ${drill.oar}` : KIND_LABEL[drill.kind]}${drill.monthLabel ? ` · ${drill.monthLabel}` : ""} — ${drill.customer ?? "all customers"}`}
          rows={detail}
          columns={columns}
          filterLabel={`${drill.oar ? "One OAR" : KIND_LABEL[drill.kind]}${drill.monthLabel ? ` · ${drill.monthLabel}` : ""}${drill.customer ? ` · ${drill.customer}` : ""}`}
          onClearFilter={() => setDrill(null)}
          rowKey={(r, i) => `${r.source}-${r.ref}-${r.part}-${i}`}
        />
      )}
    </>
  );
}
