"use client";
import React, { useEffect, useMemo, useState } from "react";
import { X, ShieldCheck, AlertTriangle, CheckCircle2 } from "lucide-react";
import { saEdit, saGet, saSchema, SAColumn, SARecord, SAResult, SASchema } from "@/lib/api";

// Super admin only (the server refuses everyone else). Edits one record: fields are typed, the impact is previewed
// (nothing is saved), and the change is applied as ONE database transaction with a mandatory reason.

function errText(e: any): string {
  const d = e?.response?.data?.detail;
  return typeof d === "string" ? d : e?.message || "Request failed";
}

function show(v: any): string {
  return v === null || v === undefined ? "(empty)" : String(v);
}

export function RecordEditor({ entity, id, title, focusFields, onClose, onSaved }: {
  entity: string; id: string; title?: string; focusFields?: string[];
  onClose: () => void; onSaved?: () => void;
}) {
  const [schema, setSchema] = useState<SASchema | null>(null);
  const [rec, setRec] = useState<SARecord | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState<SAResult | null>(null);
  const [done, setDone] = useState<SAResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [showAll, setShowAll] = useState(!focusFields?.length);

  const load = async () => {
    setErr(""); setPreview(null);
    try {
      const [s, r] = await Promise.all([saSchema(entity), saGet(entity, id)]);
      setSchema(s); setRec(r);
      const d: Record<string, string> = {};
      s.columns.forEach((c) => { d[c.name] = r.values[c.name] === null || r.values[c.name] === undefined ? "" : String(r.values[c.name]); });
      setDraft(d);
    } catch (e) { setErr(errText(e)); }
  };
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [entity, id]);

  const changes = useMemo(() => {
    const out: Record<string, any> = {};
    if (!schema || !rec) return out;
    schema.columns.forEach((c) => {
      if (!c.editable) return;
      const old = rec.values[c.name] === null || rec.values[c.name] === undefined ? "" : String(rec.values[c.name]);
      if (draft[c.name] !== undefined && draft[c.name] !== old) out[c.name] = draft[c.name] === "" && c.nullable ? null : draft[c.name];
    });
    return out;
  }, [schema, rec, draft]);

  const run = async (dry: boolean) => {
    if (!rec) return;
    setBusy(true); setErr("");
    try {
      const r = await saEdit(entity, id, { changes, reason, expected_version: rec.version, dry_run: dry });
      if (dry) setPreview(r); else { setDone(r); onSaved?.(); }
    } catch (e) { setErr(errText(e)); setPreview(null); } finally { setBusy(false); }
  };

  const field = (c: SAColumn) => {
    const common = "w-full rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-2.5 py-1.5 text-xs font-mono disabled:opacity-50";
    const val = draft[c.name] ?? "";
    const set = (v: string) => { setDraft((d) => ({ ...d, [c.name]: v })); setPreview(null); };
    if (!c.editable) return <input className={common} value={val} disabled />;
    if (c.enum) return (
      <select className={common} value={val} onChange={(e) => set(e.target.value)}>
        {c.nullable && <option value="">(empty)</option>}
        {c.enum.map((x) => <option key={x} value={x}>{x}</option>)}
      </select>
    );
    if (c.kind === "bool") return (
      <select className={common} value={val.toLowerCase()} onChange={(e) => set(e.target.value)}>
        <option value="true">true</option><option value="false">false</option>
      </select>
    );
    const type = c.kind === "int" || c.kind === "float" || c.kind === "decimal" ? "number" : c.kind === "date" ? "date" : "text";
    return <input className={common} type={type} step={c.kind === "int" ? 1 : "any"} value={c.kind === "date" ? val.substring(0, 10) : val}
                  onChange={(e) => set(e.target.value)} />;
  };

  const cols = schema?.columns.filter((c) => showAll || focusFields?.includes(c.name) || c.name in changes) ?? [];
  const nChanges = Object.keys(changes).length;

  return (
    <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center p-4" onClick={() => !busy && onClose()}>
      <div className="w-full max-w-3xl max-h-[90vh] overflow-y-auto rounded-2xl bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between p-4 border-b border-zinc-100 dark:border-zinc-800">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-indigo-500" />
            <h3 className="text-sm font-bold text-zinc-900 dark:text-zinc-100">Super Admin edit: {title || entity}</h3>
            <span className="text-[10px] font-mono text-zinc-400">{entity} / {id.substring(0, 8)}</span>
          </div>
          <button onClick={onClose} disabled={busy}><X className="h-4 w-4 text-zinc-500" /></button>
        </div>

        <div className="p-4 space-y-3">
          {err && <div className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-950/30 p-2.5 text-xs text-rose-700 dark:text-rose-300 flex gap-2"><AlertTriangle className="h-4 w-4 shrink-0" />{err}</div>}

          {done ? (
            <div className="space-y-2">
              <div className="rounded-lg border border-emerald-300 bg-emerald-50 dark:bg-emerald-950/30 p-3 text-xs text-emerald-800 dark:text-emerald-300 flex gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0" /> Saved and confirmed in the database. Everything linked was updated in the same transaction.
              </div>
              <Changes r={done} />
              <button onClick={onClose} className="rounded-lg bg-indigo-600 text-white px-4 py-2 text-xs font-bold">Close</button>
            </div>
          ) : !schema || !rec ? (
            <div className="text-xs text-zinc-500">Loading...</div>
          ) : (
            <>
              <div className="flex items-center justify-between">
                <p className="text-[11px] text-zinc-500">Change the fields you need. Linked quantities, values, totals and numbers adapt automatically. Nothing is saved until you press Apply.</p>
                {focusFields?.length ? <button className="text-[11px] text-indigo-600 font-bold" onClick={() => setShowAll(!showAll)}>{showAll ? "Show main fields" : "Show all fields"}</button> : null}
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {cols.map((c) => (
                  <label key={c.name} className="block">
                    <span className="text-[10px] font-bold uppercase tracking-wider text-zinc-500">
                      {c.name}{c.references ? ` -> ${c.references}` : ""}{!c.editable ? " (fixed)" : ""}
                    </span>
                    {field(c)}
                  </label>
                ))}
              </div>

              <label className="block">
                <span className="text-[10px] font-bold uppercase tracking-wider text-zinc-500">Reason for the change (required, kept in the audit log)</span>
                <input className="w-full rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-2.5 py-1.5 text-xs" value={reason}
                       onChange={(e) => setReason(e.target.value)} placeholder="e.g. Wrong invoice number typed at dispatch" />
              </label>

              {preview && (
                <div className="rounded-lg border border-indigo-200 dark:border-indigo-900/50 bg-indigo-50/50 dark:bg-indigo-950/20 p-3 space-y-2">
                  <div className="text-xs font-bold text-indigo-700 dark:text-indigo-300">Preview: nothing has been saved yet</div>
                  <Changes r={preview} />
                </div>
              )}

              <div className="flex gap-2 justify-end">
                <button onClick={onClose} disabled={busy} className="rounded-lg border border-zinc-300 dark:border-zinc-700 px-3 py-2 text-xs font-bold">Cancel</button>
                <button onClick={() => run(true)} disabled={busy || !nChanges || reason.trim().length < 3}
                        className="rounded-lg border border-indigo-300 text-indigo-700 dark:text-indigo-300 px-3 py-2 text-xs font-bold disabled:opacity-40">
                  Preview impact ({nChanges})
                </button>
                <button onClick={() => run(false)} disabled={busy || !preview}
                        className="rounded-lg bg-indigo-600 text-white px-4 py-2 text-xs font-bold disabled:opacity-40"
                        title={preview ? "Save this change" : "Preview the impact first"}>
                  {busy ? "Saving..." : "Apply change"}
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function Changes({ r }: { r: SAResult }) {
  return (
    <div className="space-y-2 text-xs">
      <div>
        <div className="text-[10px] font-bold uppercase tracking-wider text-zinc-500 mb-1">Changed</div>
        {Object.entries(r.changes).map(([k, v]) => (
          <div key={k} className="font-mono"><span className="font-bold">{k}</span>: <span className="text-rose-600 line-through">{show(v.from)}</span> {"->"} <span className="text-emerald-600">{show(v.to)}</span></div>
        ))}
      </div>
      {r.cascades.length > 0 && (
        <div>
          <div className="text-[10px] font-bold uppercase tracking-wider text-zinc-500 mb-1">Also adapted automatically</div>
          <ul className="list-disc pl-4 space-y-0.5 text-zinc-700 dark:text-zinc-300">{r.cascades.map((c, i) => <li key={i}>{c}</li>)}</ul>
        </div>
      )}
    </div>
  );
}
