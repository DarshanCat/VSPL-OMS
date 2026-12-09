"use client";
import React, { useEffect, useState } from "react";
import { AppShell } from "@/app/components/layout/AppShell";
import {
  getCurrentUser, rmGates, rmApply, rmAutoMap, rmBulkMap, rmOpenCount, rmDiscard, rmExceptions, rmFamilies, rmFamily, rmImports, rmMapPart, rmParts, rmStages, rmSummary, rmUndo, rmUpload,
  RMFamily, RMImport, RMPart, RMSummary,
} from "@/lib/api";
import { Route, Upload, CheckCircle2, AlertTriangle, Info, Search } from "lucide-react";

const card = "rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-900";
const ctl = "rounded-md border border-slate-300 dark:border-zinc-600 bg-white dark:bg-zinc-900 text-slate-900 dark:text-zinc-100 px-2.5 py-1.5 text-xs [color-scheme:light] dark:[color-scheme:dark]";
const th = "text-left text-[10px] uppercase tracking-wide text-slate-500 dark:text-zinc-400 px-3 py-2";
const td = "px-3 py-2 text-xs text-slate-800 dark:text-zinc-100";
const errText = (e: any) => (typeof e?.response?.data?.detail === "string" ? e.response.data.detail : e?.message || "Request failed");
const STATUS_STYLE: Record<string, string> = {
  MAPPED: "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300", SUGGESTED: "bg-amber-100 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300",
  UNMAPPED: "bg-slate-100 text-slate-600 dark:bg-zinc-800 dark:text-zinc-300", NEEDS_REVIEW: "bg-orange-100 text-orange-700 dark:bg-orange-950/50 dark:text-orange-300",
  CONFLICT: "bg-rose-100 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300",
};
const HOW_LABEL: Record<string, string> = { FILE: "From the file", AUTO_SUGGESTION: "Auto: file's suggestion", AUTO_CUSTOMER: "Auto: customer pattern", AUTO_CUSTOMER_WEAKER: "Auto: customer majority (weaker)", MANUAL: "By hand", NOT_MAPPED: "No data to map" };
type Tab = "families" | "stages" | "parts" | "exceptions" | "load";

export default function RoutingMasterPage() {
  const [tab, setTab] = useState<Tab>("families");
  const [sum, setSum] = useState<RMSummary | null>(null);
  const [canEdit, setCanEdit] = useState(false);
  const [err, setErr] = useState("");
  const reloadSummary = () => rmSummary().then(setSum).catch((e) => setErr(errText(e)));
  useEffect(() => {
    reloadSummary();
    getCurrentUser().then((u) => { const r = (u.roles && u.roles.length ? u.roles : [u.role]).map((x) => String(x).toLowerCase()); setCanEdit(r.some((x) => ["admin", "planner", "engineering"].includes(x))); }).catch(() => {});
  }, []);
  const tabs: { k: Tab; label: string }[] = [
    { k: "families", label: `Families${sum ? ` (${sum.families})` : ""}` }, { k: "stages", label: `Gates${sum ? ` (${sum.gates})` : ""}` },
    { k: "parts", label: `Parts${sum ? ` (${sum.parts.toLocaleString("en-IN")})` : ""}` }, { k: "exceptions", label: `Exceptions${sum ? ` (${sum.exceptions})` : ""}` },
    ...(canEdit ? [{ k: "load" as Tab, label: "Load workbook" }] : []),
  ];
  return (
    <AppShell>
      <div className="max-w-7xl mx-auto space-y-4 pb-12">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 dark:text-white flex items-center gap-2"><Route className="h-6 w-6 text-indigo-500" /> Routing Master</h1>
          <p className="text-sm text-slate-500 dark:text-zinc-400 mt-1 max-w-3xl">
            Which gates and stages each part family goes through, and which family each part belongs to. This is reference information: work order generation, production entry and dispatch do not read it.
          </p>
        </div>
        {err && <div className="rounded-md border border-rose-200 dark:border-rose-900/60 bg-rose-50 dark:bg-rose-950/40 p-3 text-sm text-rose-700 dark:text-rose-300">{err}</div>}
        {sum && !sum.loaded && (
          <div className="rounded-md border border-amber-200 dark:border-amber-900/60 bg-amber-50 dark:bg-amber-950/40 p-3 text-sm text-amber-800 dark:text-amber-200">
            No Routing Master has been loaded yet. {canEdit ? "Open \"Load workbook\" and upload the Routing Master Excel." : "Ask Planning to load it."}
          </div>
        )}
        {sum?.loaded && (
          <div className="grid grid-cols-2 md:grid-cols-6 gap-3">
            {([["Families", sum.families], ["Stages", sum.stages], ["Part codes", sum.parts.toLocaleString("en-IN")], ["Mapped to a family", (sum.mapping_status.MAPPED || 0).toLocaleString("en-IN")], ["Mapped automatically", ((sum.how_mapped?.AUTO_SUGGESTION || 0) + (sum.how_mapped?.AUTO_CUSTOMER || 0) + (sum.how_mapped?.AUTO_CUSTOMER_WEAKER || 0)).toLocaleString("en-IN")], ["No data to map", (sum.how_mapped?.NOT_MAPPED || 0).toLocaleString("en-IN")]] as const).map(([l, v]) => (
              <div key={l} className={`${card} p-3`}><div className="text-[11px] text-slate-500 dark:text-zinc-400">{l}</div><div className="text-xl font-bold text-slate-900 dark:text-white">{v}</div></div>
            ))}
          </div>
        )}
        <div className="flex flex-wrap gap-2">
          {tabs.map((t) => <button key={t.k} onClick={() => setTab(t.k)} className={`rounded-lg px-3 py-1.5 text-xs font-bold border ${tab === t.k ? "bg-indigo-600 text-white border-indigo-600" : "border-slate-300 dark:border-zinc-700 text-slate-600 dark:text-zinc-300"}`}>{t.label}</button>)}
        </div>
        {tab === "families" && <Families />}
        {tab === "stages" && <Stages />}
        {tab === "parts" && <Parts canEdit={canEdit} onChanged={reloadSummary} />}
        {tab === "exceptions" && <Exceptions />}
        {tab === "load" && canEdit && <Load onApplied={reloadSummary} />}
      </div>
    </AppShell>
  );
}

function Families() {
  const [rows, setRows] = useState<RMFamily[]>([]);
  const [open, setOpen] = useState<RMFamily | null>(null);
  useEffect(() => { rmFamilies().then(setRows).catch(() => {}); }, []);
  return (
    <div className="space-y-3">
      <div className={`${card} overflow-x-auto`}>
        <table className="w-full"><thead><tr><th className={th}>Code</th><th className={th}>Family</th><th className={th}>Gate path</th><th className={th}>Stages</th><th className={th}>Mapped parts</th><th className={th}>As an OMS route</th></tr></thead>
          <tbody>{rows.map((f) => (
            <tr key={f.family_code} onClick={() => rmFamily(f.family_code).then(setOpen)} className="border-t border-slate-100 dark:border-zinc-800 cursor-pointer hover:bg-slate-50 dark:hover:bg-zinc-800/60">
              <td className={`${td} font-mono`}>{f.family_code}</td><td className={`${td} font-semibold`}>{f.name}</td><td className={`${td} font-mono`}>{f.gates.join(" > ")}</td>
              <td className={td}>{f.stage_count}</td><td className={td}>{f.parts.toLocaleString("en-IN")}</td>
              <td className={td}>{f.usable_as_oms_route ? <span className="text-emerald-600 dark:text-emerald-400 font-mono">{f.oms_route!.join(" > ")}</span> : <span className="text-amber-600 dark:text-amber-400" title={f.route_issues.join(" ")}>not directly usable</span>}</td>
            </tr>))}</tbody></table>
        {rows.length === 0 && <div className="p-4 text-xs text-slate-500 dark:text-zinc-400">Nothing loaded yet.</div>}
      </div>
      {open && (
        <div className={`${card} p-4 space-y-3`}>
          <div className="flex items-center justify-between"><div className="text-sm font-bold text-slate-900 dark:text-white">{open.family_code} · {open.name}</div><button className="text-xs text-slate-500" onClick={() => setOpen(null)}>Close</button></div>
          {open.route_issues.length > 0 && <div className="text-xs text-amber-700 dark:text-amber-300">{open.route_issues.join(" ")}</div>}
          {open.gate_path && open.gate_path !== open.gates.join(" > ") && <div className="text-xs text-slate-500 dark:text-zinc-400">Gate path as written in the file: <span className="font-mono">{open.gate_path}</span></div>}
          <table className="w-full"><thead><tr><th className={th}>Seq</th><th className={th}>Stage code</th><th className={th}>Stage</th><th className={th}>Gate</th></tr></thead>
            <tbody>{open.stages?.map((s) => <tr key={s.seq} className="border-t border-slate-100 dark:border-zinc-800"><td className={td}>{s.seq}</td><td className={`${td} font-mono`}>{s.stage_code}</td><td className={td}>{s.stage}</td><td className={`${td} font-mono`}>{s.gate}</td></tr>)}</tbody></table>
        </div>
      )}
    </div>
  );
}

function Stages() {
  const [rows, setRows] = useState<Awaited<ReturnType<typeof rmGates>>>([]);
  useEffect(() => { rmGates().then(setRows).catch(() => {}); }, []);
  return (
    <div className="space-y-3">
      <div className={`${card} overflow-x-auto`}>
        <table className="w-full"><thead><tr><th className={th}>Gate</th><th className={th}>Name</th><th className={th}>Order</th><th className={th}>OMS stage</th><th className={th}>Stages in it</th><th className={th}>Family routes</th></tr></thead>
          <tbody>{rows.map((g) => (
            <tr key={g.code} className="border-t border-slate-100 dark:border-zinc-800">
              <td className={`${td} font-mono font-bold`}>{g.code}</td><td className={`${td} font-semibold`}>{g.name}</td><td className={td}>{g.standard_order}</td>
              <td className={`${td} font-mono`}>{g.oms_stage || <span className="text-amber-600 dark:text-amber-400">none</span>}</td><td className={td}>{g.stages}</td><td className={td}>{g.family_routes}</td>
            </tr>))}</tbody></table>
        {rows.length === 0 && <div className="p-4 text-xs text-slate-500 dark:text-zinc-400">Nothing loaded yet.</div>}
      </div>
      <div className="text-[11px] text-slate-500 dark:text-zinc-400">The gates every family route passes through, in standard order. Open a family on the Families tab to see its stages gate by gate.</div>
    </div>
  );
}

function Parts({ canEdit, onChanged }: { canEdit: boolean; onChanged: () => void }) {
  const [q, setQ] = useState(""); const [st, setSt] = useState(""); const [fam, setFam] = useState(""); const [how, setHow] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [data, setData] = useState<{ total: number; rows: RMPart[] }>({ total: 0, rows: [] });
  const [off, setOff] = useState(0); const [families, setFamilies] = useState<RMFamily[]>([]); const [msg, setMsg] = useState("");
  const [pick, setPick] = useState<Record<string, string>>({});
  const [openCount, setOpenCount] = useState(0); const [bulkFam, setBulkFam] = useState("");
  const refreshOpen = () => ((q.trim() || st) && st !== "MAPPED" ? rmOpenCount(q, st).then(setOpenCount).catch(() => setOpenCount(0)) : setOpenCount(0));
  const load = (o = off) => rmParts({ q: q || undefined, mapping_status: st || undefined, family_code: fam || undefined, how: how || undefined, offset: o }).then((d) => { setData(d); setOff(o); }).catch((e) => setMsg(errText(e)));
  useEffect(() => { rmFamilies().then(setFamilies).catch(() => {}); load(0); refreshOpen(); /* eslint-disable-next-line */ }, [st, fam, how]);
  const autoMap = async () => {
    setMsg("");
    try {
      const r = await rmAutoMap(["High", "Medium", "Low"]);
      setMsg(r.total ? `Mapped ${r.total.toLocaleString("en-IN")} more part(s): ${r.suggestions.total} from the file's suggestions, ${r.customer_pattern.total} by customer pattern. ${r.customer_pattern.no_data_left} part(s) have no data to go on.` : "Nothing more to map automatically.");
      await load(0); await refreshOpen(); onChanged();
    } catch (e) { setMsg(errText(e)); }
  };
  const bulkMap = async () => {
    if (!bulkFam || !openCount) return;
    if (!confirm(`Map ${openCount.toLocaleString("en-IN")} part(s) matching "${q || st}" to ${bulkFam}? Parts that are already mapped are not touched.`)) return;
    setMsg("");
    try { const r = await rmBulkMap({ family_code: bulkFam, q: q || undefined, mapping_status: st || undefined, expected_count: openCount }); setMsg(`${r.mapped.toLocaleString("en-IN")} part(s) mapped to ${r.family_code} ${r.family}.`); await load(0); await refreshOpen(); onChanged(); }
    catch (e) { setMsg(errText(e)); await refreshOpen(); }
  };
  const map = async (p: RMPart, code: string) => {
    setMsg("");
    try { await rmMapPart(p.part_code, code); setMsg(`${p.part_code} mapped to ${code}.`); await load(); onChanged(); } catch (e) { setMsg(errText(e)); }
  };
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2 items-center">
        <div className={`flex items-center gap-2 ${ctl}`}><Search className="h-3.5 w-3.5 text-slate-400" /><input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && load(0)} placeholder="Part code, internal ID, customer, customer part no." className="bg-transparent outline-none w-72" /></div>
        <select value={st} onChange={(e) => setSt(e.target.value)} className={ctl}><option value="">All statuses</option>{["MAPPED", "SUGGESTED", "UNMAPPED", "NEEDS_REVIEW", "CONFLICT"].map((s) => <option key={s} value={s}>{s}</option>)}</select>
        <select value={how} onChange={(e) => setHow(e.target.value)} className={ctl}><option value="">How mapped: any</option><option value="FILE">From the file</option><option value="AUTO_SUGGESTION">Auto: file's suggestion</option><option value="AUTO_CUSTOMER">Auto: customer pattern</option><option value="AUTO_CUSTOMER_WEAKER">Auto: customer majority (weaker)</option><option value="MANUAL">By hand</option><option value="NOT_MAPPED">Not mapped (no data)</option></select>
        <select value={fam} onChange={(e) => setFam(e.target.value)} className={ctl}><option value="">All families</option>{families.map((f) => <option key={f.family_code} value={f.family_code}>{f.family_code} {f.name}</option>)}</select>
        <button onClick={() => { load(0); refreshOpen(); }} className="rounded-md bg-indigo-600 text-white px-3 py-1.5 text-xs font-bold">Search</button>
        <span className="text-[11px] text-slate-500 dark:text-zinc-400">{data.total.toLocaleString("en-IN")} part code(s)</span>
        {canEdit && <button onClick={autoMap} className="ml-auto rounded-md border border-emerald-400 text-emerald-700 dark:text-emerald-300 px-3 py-1.5 text-xs font-bold" title="Run the automatic mapping again on what is loaded (it changes nothing that is already mapped)">Run automatic mapping again</button>}
      </div>
      {canEdit && openCount > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-indigo-200 dark:border-indigo-900/60 bg-indigo-50/60 dark:bg-indigo-950/30 p-2.5 text-xs text-slate-800 dark:text-zinc-100">
          <span><b>{openCount.toLocaleString("en-IN")}</b> not-yet-mapped part(s) match this search.</span>
          <select value={bulkFam} onChange={(e) => setBulkFam(e.target.value)} className={ctl}><option value="">Map all of them to...</option>{families.map((f) => <option key={f.family_code} value={f.family_code}>{f.family_code} {f.name}</option>)}</select>
          <button disabled={!bulkFam} onClick={bulkMap} className="rounded-md bg-emerald-600 text-white px-3 py-1.5 font-bold disabled:opacity-40">Map all {openCount.toLocaleString("en-IN")}</button>
        </div>
      )}
      {msg && <div className="text-xs text-slate-700 dark:text-zinc-200">{msg}</div>}
      <div className={`${card} overflow-x-auto`}>
        <table className="w-full"><thead><tr><th className={th}>Part code</th><th className={th}>Internal ID</th><th className={th}>Customer</th><th className={th}>Customer part no.</th><th className={th}>Family</th><th className={th}>How mapped</th>{canEdit && <th className={th} />}</tr></thead>
          <tbody>{data.rows.map((p) => (
            <tr key={p.part_code} className="border-t border-slate-100 dark:border-zinc-800">
              <td className={`${td} font-mono`}>{p.part_code}</td><td className={`${td} font-mono`} title={p.in_oms_part_master ? "In OMS Part Master" : "Not in OMS Part Master"}>{p.internal_id}{p.in_oms_part_master ? "" : " *"}</td>
              <td className={td}>{p.customer}</td><td className={`${td} max-w-[200px] truncate`} title={p.customer_part_number || ""}>{p.customer_part_number}</td>
              <td className={td}>{p.family_code ? `${p.family_code} ${p.family || ""}` : "-"}</td>
              <td className={td} title={p.mapped_by || p.suggestion_basis || ""}><span className={`rounded px-1.5 py-0.5 text-[10px] font-bold ${p.how === "NOT_MAPPED" ? STATUS_STYLE.UNMAPPED : p.how === "AUTO_CUSTOMER_WEAKER" ? STATUS_STYLE.SUGGESTED : STATUS_STYLE.MAPPED}`}>{HOW_LABEL[p.how] || p.how}</span></td>
              {canEdit && <td className={td}>{(p.how === "NOT_MAPPED" || editing === p.part_code) ? (
                <div className="flex gap-1">
                  <select value={pick[p.part_code] ?? ""} onChange={(e) => setPick({ ...pick, [p.part_code]: e.target.value })} className={`${ctl} w-40`}><option value="">Choose family</option>{families.map((f) => <option key={f.family_code} value={f.family_code}>{f.family_code} {f.name}</option>)}</select>
                  <button disabled={!pick[p.part_code]} onClick={() => { map(p, pick[p.part_code]); setEditing(null); }} className="rounded-md bg-emerald-600 text-white px-2 py-1 text-[11px] font-bold disabled:opacity-40">Map</button>
                </div>) : <button onClick={() => setEditing(p.part_code)} className="text-[11px] text-slate-400 hover:text-indigo-500" title="Change this part's family">Change</button>}</td>}
            </tr>))}</tbody></table>
      </div>
      <div className="flex items-center gap-2 text-xs text-slate-600 dark:text-zinc-300">
        <button disabled={off === 0} onClick={() => load(Math.max(off - 50, 0))} className={`${ctl} disabled:opacity-40`}>Previous</button>
        <span>{data.total ? `${off + 1}-${Math.min(off + 50, data.total)} of ${data.total.toLocaleString("en-IN")}` : "0"}</span>
        <button disabled={off + 50 >= data.total} onClick={() => load(off + 50)} className={`${ctl} disabled:opacity-40`}>Next</button>
        <span className="ml-3 text-[11px] text-slate-500 dark:text-zinc-400">* internal ID is not in the OMS Part Master</span>
      </div>
    </div>
  );
}

function Exceptions() {
  const [rows, setRows] = useState<Awaited<ReturnType<typeof rmExceptions>>>([]);
  useEffect(() => { rmExceptions().then(setRows).catch(() => {}); }, []);
  return (
    <div className={`${card} overflow-x-auto`}>
      <table className="w-full"><thead><tr><th className={th}>Type</th><th className={th}>Key</th><th className={th}>Detail</th><th className={th}>Action needed</th></tr></thead>
        <tbody>{rows.map((e, i) => <tr key={i} className="border-t border-slate-100 dark:border-zinc-800"><td className={`${td} font-mono`}>{e.type}</td><td className={`${td} font-semibold`}>{e.key}</td><td className={td}>{e.detail}</td><td className={td}>{e.action_needed}</td></tr>)}</tbody></table>
      {rows.length === 0 && <div className="p-4 text-xs text-slate-500 dark:text-zinc-400">No exceptions.</div>}
    </div>
  );
}

function Load({ onApplied }: { onApplied: () => void }) {
  const [imp, setImp] = useState<RMImport | null>(null);
  const [hist, setHist] = useState<RMImport[]>([]);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState("");
  const loadHist = () => rmImports().then(setHist).catch(() => {});
  useEffect(() => { loadHist(); }, []);
  const run = async (fn: () => Promise<RMImport>, keep = true) => {
    setBusy(true); setErr("");
    try { const r = await fn(); setImp(keep ? r : null); await loadHist(); onApplied(); } catch (e) { setErr(errText(e)); } finally { setBusy(false); }
  };
  const lvl = (l: string) => (l === "ERROR" ? "text-rose-600 dark:text-rose-400" : l === "WARNING" ? "text-amber-600 dark:text-amber-400" : "text-slate-500 dark:text-zinc-400");
  const latestApplied = hist.find((h) => h.status === "APPLIED");
  return (
    <div className="space-y-4">
      <div className={`${card} p-4 space-y-2`}>
        <div className="text-sm font-bold text-slate-900 dark:text-white">1. Upload the Routing Master workbook (.xlsx)</div>
        <div className="text-xs text-slate-500 dark:text-zinc-400">Sheets read: Gate, Family, Stage, Family_Gate, Family_Stage, Part_Family, Exceptions. The "Default Responsible" columns are never read or stored. The file is only checked; nothing changes until you press Apply.</div>
        <label className="inline-flex items-center gap-2 rounded-md bg-indigo-600 text-white px-3 py-2 text-xs font-bold cursor-pointer w-fit"><Upload className="h-4 w-4" /> Choose workbook
          <input type="file" accept=".xlsx" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) run(() => rmUpload(f)); e.target.value = ""; }} /></label>
        {busy && <div className="text-xs text-slate-500">Working...</div>}
        {err && <div className="text-xs text-rose-600 dark:text-rose-400">{err}</div>}
      </div>
      {imp && (
        <div className={`${card} p-4 space-y-3`}>
          <div className="text-sm font-bold text-slate-900 dark:text-white">2. Review: {imp.file_name} <span className="ml-2 text-xs font-normal text-slate-500">({imp.status})</span></div>
          <div className="flex flex-wrap gap-4 text-xs text-slate-700 dark:text-zinc-200">
            {Object.entries(imp.rows).map(([k, v]) => <span key={k}><b>{v.toLocaleString("en-IN")}</b> {k}</span>)}
          </div>
          <div className="flex flex-wrap gap-4 text-xs"><span className="text-rose-600 dark:text-rose-400"><b>{imp.errors}</b> error(s)</span><span className="text-amber-600 dark:text-amber-400"><b>{imp.warnings}</b> warning(s)</span>
            {Object.entries(imp.mapping_status).map(([k, v]) => <span key={k} className="text-slate-600 dark:text-zinc-300">{k}: <b>{v.toLocaleString("en-IN")}</b></span>)}</div>
          {imp.status === "REVIEW" && imp.auto_map_preview && Object.keys(imp.auto_map_preview).length > 0 && (
            <div className="text-xs text-slate-700 dark:text-zinc-200">On Apply, parts are mapped automatically: {Object.entries(imp.auto_map_preview).map(([k, v]) => `${k} ${v.toLocaleString("en-IN")}`).join(", ")}. Flagged parts (needs review / conflict) and parts of customers with no mapped part are left alone.</div>
          )}
          {imp.auto_mapped && <div className="text-xs text-emerald-600 dark:text-emerald-400">Auto-mapped on Apply: {imp.auto_mapped.total.toLocaleString("en-IN")} ({imp.auto_mapped.suggestions.total} from the file's suggestions, {imp.auto_mapped.customer_pattern.total} by customer pattern); {imp.auto_mapped.customer_pattern.no_data_left} left with no data.</div>}
          <div className="max-h-72 overflow-auto rounded-md border border-slate-200 dark:border-zinc-700">
            {(imp.issues || []).length === 0 && <div className="p-3 text-xs text-emerald-600 dark:text-emerald-400 flex gap-1 items-center"><CheckCircle2 className="h-4 w-4" /> No issues.</div>}
            {(imp.issues || []).map((i, n) => <div key={n} className="px-3 py-1.5 text-xs border-b border-slate-100 dark:border-zinc-800 flex gap-2"><span className={`font-bold w-16 shrink-0 ${lvl(i.level)}`}>{i.level}</span><span className="text-slate-500 dark:text-zinc-400 w-28 shrink-0">{i.sheet}{i.row ? ` row ${i.row}` : ""}</span><span className="text-slate-800 dark:text-zinc-100">{i.message}</span></div>)}
          </div>
          {imp.status === "REVIEW" && (
            <div className="flex gap-2">
              <button disabled={!imp.can_apply || busy} onClick={() => run(() => rmApply(imp.id))} className="rounded-md bg-emerald-600 text-white px-4 py-2 text-xs font-bold disabled:opacity-40" title={imp.can_apply ? "Replace the Routing Master with this file" : "Fix the errors and upload again"}>Apply (replaces the whole master)</button>
              <button disabled={busy} onClick={() => run(() => rmDiscard(imp.id))} className="rounded-md border border-slate-300 dark:border-zinc-600 text-slate-700 dark:text-zinc-200 px-4 py-2 text-xs font-bold">Discard</button>
            </div>)}
          {imp.status === "APPLIED" && <div className="text-xs text-emerald-600 dark:text-emerald-400 flex gap-1 items-center"><CheckCircle2 className="h-4 w-4" /> Applied by {imp.applied_by}.</div>}
        </div>
      )}
      <div className={`${card} overflow-x-auto`}>
        <div className="px-3 py-2 text-xs font-bold text-slate-800 dark:text-zinc-100 border-b border-slate-100 dark:border-zinc-800">Import history</div>
        <table className="w-full"><thead><tr><th className={th}>When</th><th className={th}>File</th><th className={th}>By</th><th className={th}>Status</th><th className={th}>Errors</th><th className={th}>Warnings</th><th className={th} /></tr></thead>
          <tbody>{hist.map((h) => <tr key={h.id} className="border-t border-slate-100 dark:border-zinc-800"><td className={td}>{(h.uploaded_at || "").substring(0, 16).replace("T", " ")}</td><td className={td}>{h.file_name}</td><td className={td}>{h.uploaded_by}</td><td className={td}>{h.status}</td><td className={td}>{h.errors}</td><td className={td}>{h.warnings}</td>
            <td className={td}>{latestApplied?.id === h.id && <button disabled={busy} onClick={() => confirm("Restore the Routing Master that existed before this import?") && run(() => rmUndo(h.id), false)} className="text-[11px] font-bold text-rose-600 dark:text-rose-400">Undo</button>}</td></tr>)}</tbody></table>
      </div>
    </div>
  );
}
