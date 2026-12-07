"use client";
import React, { useEffect, useState } from "react";
import { AppShell } from "@/app/components/layout/AppShell";
import { RecordEditor } from "@/app/components/superadmin/RecordEditor";
import { WoControl } from "@/app/components/superadmin/WoControl";
import { getCurrentUser, saEntities, saHistory, saList, saSearch, SACorrection } from "@/lib/api";
import { ShieldCheck, Search, History } from "lucide-react";

export default function DataEditorPage() {
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [entities, setEntities] = useState<{ entity: string; columns: number }[]>([]);
  const [entity, setEntity] = useState("*");   // "*" = everything
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<{ id: string; values: Record<string, any> }[]>([]);
  const [total, setTotal] = useState(0);
  const [editId, setEditId] = useState<string | null>(null);
  const [editEntity, setEditEntity] = useState("");
  const [groups, setGroups] = useState<{ entity: string; more: boolean; rows: { id: string; values: Record<string, any> }[] }[]>([]);
  const [searched, setSearched] = useState("");
  const [log, setLog] = useState<SACorrection[]>([]);
  const [tab, setTab] = useState<"records" | "log">("records");
  const [err, setErr] = useState("");

  useEffect(() => {
    getCurrentUser().then((u) => setAllowed(!!u.is_super_admin)).catch(() => setAllowed(false));
  }, []);
  useEffect(() => { if (allowed) saEntities().then(setEntities).catch(() => {}); }, [allowed]);

  const load = async () => {
    setErr("");
    try {
      if (entity === "*") {
        setRows([]); setTotal(0);
        if (q.trim().length < 2) { setGroups([]); setSearched(""); return; }
        setGroups(await saSearch(q.trim())); setSearched(q.trim());
        return;
      }
      setGroups([]);
      const r = await saList(entity, q);
      setRows(r.rows); setTotal(r.total);
    } catch (e: any) { setErr(e?.response?.data?.detail || "Could not load"); setRows([]); setGroups([]); }
  };
  const woMatch = entity === "*" ? searched.match(/^\s*(?:wo-)?(\d{3,})\s*$/i) : null;
  useEffect(() => { if (allowed && tab === "records") load(); /* eslint-disable-next-line */ }, [allowed, entity, tab]);
  useEffect(() => { if (allowed && tab === "log") saHistory().then(setLog).catch(() => {}); }, [allowed, tab]);

  if (allowed === null) return <AppShell><div className="p-6 text-xs text-zinc-500">Loading...</div></AppShell>;
  if (!allowed) return <AppShell><div className="p-6 text-sm text-rose-600">The Data Editor is for the Super Admin only.</div></AppShell>;

  const cols = rows[0] ? Object.keys(rows[0].values).filter((k) => k !== "id").slice(0, 7) : [];

  return (
    <AppShell>
      <div className="max-w-7xl mx-auto p-4 md:p-6 space-y-4">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-5 w-5 text-indigo-500" />
          <h1 className="text-lg font-bold text-zinc-900 dark:text-zinc-100">Super Admin Data Editor</h1>
        </div>
        <p className="text-xs text-zinc-500 max-w-3xl">
          Correct any record. Every change is checked, saved as one all-or-nothing transaction, logged with your reason, and anything linked
          (invoice numbers, quantities, totals, stage balances) adapts automatically. Use Preview impact before you apply.
        </p>
        <div className="flex gap-2">
          {(["records", "log"] as const).map((t) => (
            <button key={t} onClick={() => setTab(t)} className={`rounded-lg px-3 py-1.5 text-xs font-bold border ${tab === t ? "bg-indigo-600 text-white border-indigo-600" : "border-zinc-300 dark:border-zinc-700 text-zinc-600"}`}>
              {t === "records" ? "Records" : "Correction log"}
            </button>
          ))}
        </div>

        {tab === "records" ? (
          <>
            <div className="flex flex-wrap gap-2 items-center">
              <select value={entity} onChange={(e) => setEntity(e.target.value)} className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs font-mono">
                <option value="*">Everything (all tables)</option>
                {entities.map((e) => <option key={e.entity} value={e.entity}>{e.entity}</option>)}
              </select>
              <div className="flex items-center gap-2 rounded-lg border border-zinc-200 dark:border-zinc-700 px-3 py-2">
                <Search className="h-3.5 w-3.5 text-zinc-400" />
                <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && load()} placeholder="Search everything: WO number, invoice, PO, part, customer, id..." className="bg-transparent text-xs outline-none w-64" />
              </div>
              <button onClick={load} className="rounded-lg bg-indigo-600 text-white px-3 py-2 text-xs font-bold">Search</button>
              {entity !== "*" && <span className="text-[11px] text-zinc-500">{total} record(s)</span>}
            </div>
            {err && <div className="text-xs text-rose-600">{err}</div>}
            {entity === "*" && !searched && <div className="text-xs text-zinc-500">Type anything above (a work order number, invoice number, PO, part, customer...) and press Search. Every table is searched.</div>}
            {woMatch && <div className="rounded-2xl border border-indigo-200 dark:border-indigo-900/50 bg-white dark:bg-zinc-900 p-4"><WoControl woNumber={`WO-${woMatch[1]}`} /></div>}
            {entity === "*" && searched && groups.length === 0 && !err && <div className="text-xs text-zinc-500">Nothing found for "{searched}".</div>}
            {groups.map((g) => {
              const cols = Object.keys(g.rows[0].values).filter((k) => k !== "id").slice(0, 6);
              return (
                <div key={g.entity} className="rounded-2xl border border-zinc-200 dark:border-zinc-800 overflow-x-auto bg-white dark:bg-zinc-900">
                  <div className="px-3 py-2 text-xs font-bold text-zinc-800 dark:text-zinc-100 border-b border-zinc-100 dark:border-zinc-800 flex items-center justify-between">
                    <span className="font-mono">{g.entity}</span>
                    <button className="text-[11px] text-indigo-600 dark:text-indigo-300 font-bold" onClick={() => { setEntity(g.entity); }}>{g.more ? "Show all in this table" : "Open table"}</button>
                  </div>
                  <table className="w-full text-xs">
                    <thead className="text-[10px] uppercase text-zinc-500 dark:text-zinc-400"><tr>{cols.map((c) => <th key={c} className="text-left px-3 py-1.5">{c}</th>)}<th /></tr></thead>
                    <tbody className="text-zinc-800 dark:text-zinc-100">
                      {g.rows.map((r) => (
                        <tr key={r.id} className="border-t border-zinc-100 dark:border-zinc-800">
                          {cols.map((c) => <td key={c} className="px-3 py-1.5 font-mono truncate max-w-[170px]" title={String(r.values[c] ?? "")}>{String(r.values[c] ?? "")}</td>)}
                          <td className="px-3 py-1.5 text-right"><button onClick={() => { setEditEntity(g.entity); setEditId(r.id); }} className="rounded-lg bg-indigo-50 dark:bg-indigo-950/40 border border-indigo-200 dark:border-indigo-900/40 px-2.5 py-1 font-bold text-indigo-700 dark:text-indigo-300">Edit</button></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              );
            })}
            <div className="overflow-x-auto rounded-2xl border border-zinc-200 dark:border-zinc-800">
              <table className="w-full text-xs">
                <thead className="bg-zinc-50 dark:bg-zinc-900 text-zinc-500 uppercase text-[10px]"><tr>
                  {cols.map((c) => <th key={c} className="text-left px-3 py-2">{c}</th>)}<th className="px-3 py-2" />
                </tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className="border-t border-zinc-100 dark:border-zinc-800">
                      {cols.map((c) => <td key={c} className="px-3 py-2 font-mono truncate max-w-[180px]" title={String(r.values[c] ?? "")}>{String(r.values[c] ?? "")}</td>)}
                      <td className="px-3 py-2 text-right"><button onClick={() => { setEditEntity(entity); setEditId(r.id); }} className="rounded-lg bg-indigo-50 dark:bg-indigo-950/40 border border-indigo-200 dark:border-indigo-900/40 px-2.5 py-1 font-bold text-indigo-700 dark:text-indigo-300">Edit</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <div className="space-y-2">
            {log.length === 0 && <div className="text-xs text-zinc-500">No corrections yet.</div>}
            {log.map((c) => (
              <div key={c.id} className="rounded-xl border border-zinc-200 dark:border-zinc-800 p-3 text-xs space-y-1">
                <div className="flex items-center gap-2 text-zinc-500"><History className="h-3.5 w-3.5" />{c.created_at?.substring(0, 19).replace("T", " ")} by <b>{c.actor_name}</b> on <span className="font-mono">{c.entity}/{c.record_id.substring(0, 8)}</span></div>
                <div className="text-zinc-700 dark:text-zinc-300">Reason: {c.reason}</div>
                {Object.entries(c.changes).map(([k, v]) => <div key={k} className="font-mono"><b>{k}</b>: {String(v.from ?? "(empty)")} {"->"} {String(v.to ?? "(empty)")}</div>)}
                {c.cascades.map((x, i) => <div key={i} className="text-zinc-500">+ {x}</div>)}
              </div>
            ))}
          </div>
        )}
        {editId && <RecordEditor entity={editEntity || entity} id={editId} onClose={() => setEditId(null)} onSaved={load} />}
      </div>
    </AppShell>
  );
}
