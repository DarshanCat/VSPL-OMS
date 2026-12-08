"use client";
import React, { useState, useEffect, useCallback, useMemo, useRef } from "react";
import Link from "next/link";
import {
  Search,
  ChevronDown,
  ChevronRight,
  FileSpreadsheet,
  ArrowRight,
  GitBranch,
  Layers,
  AlertTriangle,
  CheckCircle2,
  Boxes,
  RotateCw,
  Plus,
  X,
  Calendar,
  Edit3,
  Download,
  Trash2
} from "lucide-react";
import { AppShell } from "@/app/components/layout/AppShell";
import { Badge, getRAGVariant } from "@/app/components/ui/Badge";
import { getOarList, OARListItem, createReplacement, ReplacementResult, updateOAR, deleteOAR, exportOarsExcel } from "@/lib/api";

function formatDate(dateStr?: string | null): string {
  if (!dateStr) return "—";
  try {
    const d = new Date(dateStr);
    if (isNaN(d.getTime())) return dateStr;
    return d.toLocaleDateString("en-GB", {
      day: "2-digit",
      month: "short",
      year: "numeric",
    });
  } catch {
    return dateStr;
  }
}

function POCoverageBadge({
  status,
  customerPo,
  size = "sm",
}: {
  status?: string | null;
  customerPo?: string | null;
  size?: "sm" | "md";
}) {
  const po = customerPo || "—";
  switch (status) {
    case "SCHEDULED_AWAITING_PO":
      return (
        <Badge variant="purple" size={size} className="font-semibold whitespace-nowrap">
          Schedule — Awaiting PO
        </Badge>
      );
    case "COMMERCIAL_PO_PENDING":
      return (
        <Badge variant="amber" size={size} className="font-semibold whitespace-nowrap">
          PO: {po} — Pending PO Master
        </Badge>
      );
    case "PO_MATCHED":
      return (
        <Badge variant="green" size={size} className="font-semibold whitespace-nowrap">
          PO: {po} — Matched
        </Badge>
      );
    case "UNCONFIRMED":
    default:
      return (
        <Badge variant="gray" size={size} className="font-semibold whitespace-nowrap">
          PO status unconfirmed
        </Badge>
      );
  }
}

export default function OarWoListPage() {
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [classificationFilter, setClassificationFilter] = useState<"ALL" | "Production" | "NPD">("ALL");
  const [stateFilter, setStateFilter] = useState<"" | "OPEN" | "PARTIAL" | "CLOSED">("");
  const [exportingExcel, setExportingExcel] = useState(false);
  const [oars, setOars] = useState<OARListItem[]>([]);

  const activeRequestRef = useRef(0);

  // Instant client-side filtering -- switching classifications or typing in search is 0ms
  const displayedOars = useMemo(() => {
    let list = oars;
    if (classificationFilter === "NPD") {
      list = list.filter((o) => o.classification?.toUpperCase() === "NPD");
    } else if (classificationFilter === "Production") {
      list = list.filter((o) => o.classification?.toUpperCase() !== "NPD");
    }
    if (stateFilter === "OPEN") list = list.filter((o) => o.dispatch_state === "OPEN" || o.dispatch_state === "PARTIAL");
    else if (stateFilter) list = list.filter((o) => o.dispatch_state === stateFilter);
    const q = search.trim().toLowerCase();
    if (q) {
      list = list.filter((o) => {
        return (
          o.oar_number?.toLowerCase().includes(q) ||
          o.customer_po?.toLowerCase().includes(q) ||
          o.customer_name?.toLowerCase().includes(q) ||
          o.customer_code?.toLowerCase().includes(q) ||
          o.part_number?.toLowerCase().includes(q) ||
          o.customer_part_number?.toLowerCase().includes(q) ||
          o.part_name?.toLowerCase().includes(q) ||
          o.work_orders?.some(
            (w) =>
              w.wo_number?.toLowerCase().includes(q) ||
              w.heat_number?.toLowerCase().includes(q) ||
              w.source_wo_number?.toLowerCase().includes(q)
          )
        );
      });
    }
    return list;
  }, [oars, classificationFilter, search, stateFilter]);

  const productionCount = useMemo(() => oars.filter((o) => o.classification?.toUpperCase() !== "NPD").length, [oars]);
  const npdCount = useMemo(() => oars.filter((o) => o.classification?.toUpperCase() === "NPD").length, [oars]);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // Auto-expand matched rows on search
  useEffect(() => {
    const q = search.trim().toLowerCase();
    if (!q) return;
    const nextExp: Record<string, boolean> = {};
    displayedOars.forEach((item) => {
      const k = item.order_id || `${item.oar_number}-${item.part_number}`;
      nextExp[k] = true;
    });
    setExpanded((prev) => ({ ...prev, ...nextExp }));
  }, [search, displayedOars]);

  // Patch / Replacement WO modal state
  const [patchModalOar, setPatchModalOar] = useState<OARListItem | null>(null);
  const [selectedSourceWo, setSelectedSourceWo] = useState<string>("");
  const [patchQty, setPatchQty] = useState<number | "">(1);
  const [patchReason, setPatchReason] = useState<string>("Replacement for shortfall / scrap during production");
  const [patchRemarks, setPatchRemarks] = useState<string>("");
  const [patchSubmitting, setPatchSubmitting] = useState<boolean>(false);
  const [patchError, setPatchError] = useState<string>("");
  const [patchSuccess, setPatchSuccess] = useState<ReplacementResult | null>(null);

  const fetchOars = useCallback(async (searchTerm: string = "", status: string = "") => {
    const reqId = ++activeRequestRef.current;
    setLoading(true);
    setError("");
    try {
      const data = await getOarList({
        search: searchTerm.trim() || undefined,
        status_filter: status || undefined,
        limit: 1000
      });
      if (reqId !== activeRequestRef.current) return;
      const items = Array.isArray(data) ? data : [];
      setOars(items);
      if (searchTerm.trim()) {
        const nextExpanded: Record<string, boolean> = {};
        items.forEach((item) => {
          const k = item.order_id || `${item.oar_number}-${item.part_number}`;
          nextExpanded[k] = true;
        });
        setExpanded(nextExpanded);
      }
    } catch (err: any) {
      if (reqId !== activeRequestRef.current) return;
      setError(err?.response?.data?.detail || "Failed to load OAR & WO list.");
      setOars([]);
    } finally {
      if (reqId === activeRequestRef.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    fetchOars("", "");
  }, [fetchOars]);

  const handleExportExcel = async () => {
    try {
      setExportingExcel(true);
      await exportOarsExcel(classificationFilter === "ALL" ? undefined : classificationFilter);
    } catch (err: any) {
      setError(err?.message || "Failed to export Excel dump. Please check connection.");
    } finally {
      setExportingExcel(false);
    }
  };

  const toggleExpand = (rowKey: string) => {
    setExpanded((prev) => ({ ...prev, [rowKey]: !prev[rowKey] }));
  };

  const handleOpenPatchModal = (oar: OARListItem) => {
    setPatchModalOar(oar);
    const defaultSource = oar.work_orders.find((w) => w.wo_type === "ORIGINAL") || oar.work_orders[0];
    setSelectedSourceWo(defaultSource ? defaultSource.wo_number : "");
    setPatchQty(oar.oar_shortfall);
    setPatchReason("Replacement for shortfall / scrap during production");
    setPatchRemarks("");
    setPatchError("");
    setPatchSuccess(null);
  };

  const handleCreatePatchWO = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!patchModalOar) return;
    setPatchError("");
    setPatchSuccess(null);

    const qty = Number(patchQty);
    if (!qty || qty <= 0) {
      setPatchError("Patch WO quantity must be greater than 0.");
      return;
    }
    if (qty > patchModalOar.oar_shortfall) {
      setPatchError(`Patch WO quantity cannot exceed the authoritative shortfall of ${patchModalOar.oar_shortfall} pcs.`);
      return;
    }
    if (!patchReason.trim()) {
      setPatchError("Reason is mandatory.");
      return;
    }

    setPatchSubmitting(true);
    try {
      const res = await createReplacement({
        oar_number: patchModalOar.oar_number,
        source_wo_number: selectedSourceWo || undefined,
        quantity: qty,
        reason: patchReason.trim(),
        remarks: patchRemarks.trim() || undefined,
      });

      setPatchSuccess(res);
      // Re-fetch OAR list in background to immediately update genealogy
      fetchOars(search, statusFilter);
    } catch (err: any) {
      setPatchError(err?.response?.data?.detail || "Failed to create Patch Work Order.");
    } finally {
      setPatchSubmitting(false);
    }
  };

  // Edit OAR Commitment Date & Details modal state
  const [editModalOar, setEditModalOar] = useState<OARListItem | null>(null);
  const [editOarQty, setEditOarQty] = useState<number | "">("");
  const [editCommitmentDate, setEditCommitmentDate] = useState("");
  const [editRevisedCommitmentDate, setEditRevisedCommitmentDate] = useState("");
  const [editRevisionReason, setEditRevisionReason] = useState("");
  const [editDeliveryDate, setEditDeliveryDate] = useState("");
  const [editCustomerPartNumber, setEditCustomerPartNumber] = useState("");
  const [editOrderType, setEditOrderType] = useState<"Production" | "NPD">("Production");
  const [editStatus, setEditStatus] = useState("accept");
  const [editRemarks, setEditRemarks] = useState("");
  const [editSubmitting, setEditSubmitting] = useState(false);
  const [editError, setEditError] = useState("");
  const [editSuccess, setEditSuccess] = useState("");

  const handleOpenEditOar = (oar: OARListItem) => {
    setEditModalOar(oar);
    setEditOarQty(oar.oar_qty);
    const origCommit = oar.commitment_date ? String(oar.commitment_date).substring(0, 10) : "";
    const revCommit = oar.revised_commitment_date ? String(oar.revised_commitment_date).substring(0, 10) : origCommit;
    setEditCommitmentDate(origCommit);
    setEditRevisedCommitmentDate(revCommit);
    setEditRevisionReason(oar.commitment_date_revision_reason || "");
    setEditDeliveryDate(oar.delivery_date ? String(oar.delivery_date).substring(0, 10) : "");
    setEditCustomerPartNumber(oar.customer_part_number || "");
    setEditOrderType(oar.classification?.toUpperCase() === "NPD" ? "NPD" : "Production");
    setEditStatus(oar.status?.toLowerCase() || "accept");
    setEditRemarks("");
    setEditError("");
    setEditSuccess("");
  };

  const handleUpdateOar = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editModalOar) return;

    const numQty = Number(editOarQty);
    if (!numQty || numQty <= 0) {
      setEditError("OAR Quantity must be greater than 0.");
      return;
    }
    if (numQty < (editModalOar.allocated_qty || 0)) {
      setEditError(`Cannot reduce OAR quantity to ${numQty} pcs because ${editModalOar.allocated_qty} pcs are already allocated across Work Orders. Please delete or reduce existing Work Orders first.`);
      return;
    }

    setEditSubmitting(true);
    setEditError("");
    setEditSuccess("");
    try {
      const origDateStr = editModalOar.commitment_date ? String(editModalOar.commitment_date).substring(0, 10) : "";
      const isDateRevised = Boolean(origDateStr && editRevisedCommitmentDate && editRevisedCommitmentDate !== origDateStr);
      const updated = await updateOAR(editModalOar.oar_number, {
        oar_qty: numQty !== editModalOar.oar_qty ? numQty : undefined,
        commitment_date: editCommitmentDate || null,
        revised_commitment_date: isDateRevised ? editRevisedCommitmentDate : (editModalOar.revised_commitment_date ? editRevisedCommitmentDate : null),
        revision_reason: editRevisionReason.trim() || editRemarks.trim() || undefined,
        delivery_date: editDeliveryDate || null,
        customer_part_number: editCustomerPartNumber.trim() || null,
        status: editStatus,
        remarks: editRemarks || undefined,
        order_type: editOrderType,
      });
      setEditSuccess(`OAR ${updated.oar_number} and linked Customer PO updated successfully.`);
      // Update local state in-place and reload
      setOars((prev) =>
        prev.map((o) => (o.oar_number === updated.oar_number ? { ...o, ...updated, classification: editOrderType } : o))
      );
      setTimeout(() => {
        setEditModalOar(null);
        setEditSuccess("");
      }, 1200);
    } catch (err: any) {
      setEditError(err?.response?.data?.detail || "Failed to update OAR details.");
    } finally {
      setEditSubmitting(false);
    }
  };

  const handleDeleteOar = async () => {
    if (!editModalOar) return;
    const confirmMsg = `Are you sure you want to delete ${editModalOar.oar_number} (${editModalOar.part_name || editModalOar.part_number})?\n\nThis will remove the unstarted OAR and unlink it from any linked PO line.`;
    if (!window.confirm(confirmMsg)) return;

    setEditSubmitting(true);
    setEditError("");
    try {
      await deleteOAR(editModalOar.oar_number);
      setOars((prev) => prev.filter((o) => o.oar_number !== editModalOar.oar_number));
      setEditModalOar(null);
    } catch (err: any) {
      setEditError(err?.response?.data?.detail || "Failed to delete OAR.");
      setEditSubmitting(false);
    }
  };

  return (
    <AppShell>
      <div className="space-y-6">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="rounded-md bg-blue-600 px-2 py-0.5 text-[10px] font-bold text-white uppercase tracking-wider">
                Order Tracking &amp; Genealogy
              </span>
              <span className="text-xs text-zinc-400">Authoritative OAR / Patch WO Roll-Up</span>
            </div>
            <h1 className="text-2xl font-extrabold tracking-tight text-zinc-900 dark:text-zinc-50 mt-1">
              OAR Production Genealogy
            </h1>
            <p className="text-xs text-zinc-500 dark:text-zinc-400 mt-0.5">
              Complete production genealogy across original and patch/replacement Work Orders. Separate tracking for Series Production vs NPD.
            </p>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleExportExcel}
              disabled={exportingExcel}
              className="inline-flex items-center gap-2 rounded-xl border border-emerald-500/30 bg-emerald-50 dark:bg-emerald-950/40 px-3.5 py-2.5 text-xs font-bold text-emerald-700 dark:text-emerald-300 hover:bg-emerald-100 dark:hover:bg-emerald-900/50 shadow-xs transition cursor-pointer"
              title="Download comprehensive multi-tab Excel dump with Open OARs, WOs, Traceability Matrix, and Data Capture Specifications"
            >
              <Download className={`h-4 w-4 ${exportingExcel ? "animate-bounce text-emerald-600" : "text-emerald-600 dark:text-emerald-400"}`} />
              <span>{exportingExcel ? "Exporting Excel..." : "Export to Excel (.xlsx)"}</span>
            </button>

            <Link
              href="/orders/intake"
              className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 hover:bg-blue-500 px-3.5 py-2.5 text-xs font-bold text-white shadow-xs transition"
            >
              <Plus className="h-4 w-4" />
              <span>New OAR Intake</span>
            </Link>
          </div>
        </div>

        {/* Classification Filter Tabs */}
        <div className="flex items-center gap-2 border-b border-zinc-200 dark:border-zinc-800 pb-3 flex-wrap">
          <button
            type="button"
            onClick={() => setClassificationFilter("ALL")}
            className={`px-3.5 py-1.5 rounded-xl text-xs font-bold transition flex items-center gap-1.5 cursor-pointer ${
              classificationFilter === "ALL"
                ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900 shadow-xs"
                : "bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-400 hover:bg-zinc-200 dark:hover:bg-zinc-700"
            }`}
          >
            <span>All Classifications</span>
            <span className="text-[10px] opacity-75 font-mono">({oars.length})</span>
          </button>

          <button
            type="button"
            onClick={() => setClassificationFilter("Production")}
            className={`px-3.5 py-1.5 rounded-xl text-xs font-bold transition flex items-center gap-1.5 cursor-pointer ${
              classificationFilter === "Production"
                ? "bg-emerald-600 text-white shadow-xs"
                : "bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800/60 hover:bg-emerald-100 dark:hover:bg-emerald-900/50"
            }`}
          >
            <span>🏭 Production Series</span>
            <span className="text-[10px] opacity-90 font-mono">({productionCount})</span>
          </button>

          <button
            type="button"
            onClick={() => setClassificationFilter("NPD")}
            className={`px-3.5 py-1.5 rounded-xl text-xs font-bold transition flex items-center gap-1.5 cursor-pointer ${
              classificationFilter === "NPD"
                ? "bg-rose-600 text-white shadow-xs"
                : "bg-rose-50 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-800/60 hover:bg-rose-100 dark:hover:bg-rose-900/50"
            }`}
          >
            <span>🔬 NPD Traceability</span>
            <span className="text-[10px] opacity-90 font-mono">({npdCount})</span>
          </button>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            fetchOars(search, statusFilter);
          }}
          className="flex flex-col sm:flex-row gap-3"
        >
          <div className="relative flex-1">
            <Search className="absolute left-3.5 top-3 h-4 w-4 text-zinc-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search OAR, WO, customer, part, or PO..."
              className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 pl-10 pr-4 py-2.5 text-xs text-zinc-900 dark:text-zinc-100 placeholder-zinc-400 focus:border-blue-500 focus:outline-none font-medium"
            />
          </div>
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              fetchOars(search, e.target.value);
            }}
            className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2.5 text-xs text-zinc-900 dark:text-zinc-100 font-semibold focus:outline-none"
          >
            <option value="">All Statuses</option>
            <option value="accept">Accept</option>
            <option value="hold">Hold</option>
            <option value="reject">Reject</option>
          </select>
          <select
            value={stateFilter}
            onChange={(e) => setStateFilter(e.target.value as any)}
            aria-label="Dispatch state"
            className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2.5 text-xs text-zinc-900 dark:text-zinc-100 font-semibold focus:outline-none"
          >
            <option value="">Open and closed</option>
            <option value="OPEN">Not closed (open + partly dispatched)</option>
            <option value="PARTIAL">Partly dispatched</option>
            <option value="CLOSED">Closed (fully dispatched)</option>
          </select>
          <button
            type="submit"
            className="rounded-xl bg-blue-600 px-5 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-blue-500 transition-colors cursor-pointer flex items-center gap-1.5"
          >
            {loading ? <RotateCw className="h-3.5 w-3.5 animate-spin" /> : null}
            <span>{loading ? "Searching..." : "Search"}</span>
          </button>
          <button
            type="button"
            onClick={() => fetchOars(search, statusFilter)}
            title="Fetch latest production and order data"
            className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3.5 py-2.5 text-xs font-bold text-zinc-700 dark:text-zinc-300 shadow-sm hover:bg-zinc-50 dark:hover:bg-zinc-800 transition-colors cursor-pointer flex items-center gap-1.5"
          >
            <RotateCw className={`h-3.5 w-3.5 ${loading ? "animate-spin text-blue-600" : "text-zinc-500"}`} />
            <span>Refresh</span>
          </button>
        </form>

        {error && (
          <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-4 text-xs text-rose-500 font-semibold">
            {error}
          </div>
        )}

        <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shadow-sm overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950/80 text-zinc-400 uppercase text-[10px] font-bold">
                <tr>
                  <th className="py-2.5 px-3 w-8"></th>
                  <th className="py-2.5 px-3">OAR ID</th>
                  <th className="py-2.5 px-3">Customer</th>
                  <th className="py-2.5 px-3">PO &amp; Customer Part</th>
                  <th className="py-2.5 px-3 text-right">OAR Qty</th>
                  <th className="py-2.5 px-3 text-right">Fulfilled</th>
                  <th className="py-2.5 px-3 text-right">Shortfall</th>
                  <th className="py-2.5 px-3 text-right text-emerald-600">Dispatched</th>
                  <th className="py-2.5 px-3 text-right text-amber-600">To dispatch</th>
                  <th className="py-2.5 px-3 text-center">OAR state</th>
                  <th className="py-2.5 px-3 text-center">WOs (Orig / Patch)</th>
                  <th className="py-2.5 px-3 text-right">Total Produced</th>
                  <th className="py-2.5 px-3 text-right">Total Rejected</th>
                  <th className="py-2.5 px-3">Status</th>
                  <th className="py-2.5 px-3 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800/60 font-medium">
                {displayedOars.map((oar) => {
                  const rowKey = oar.order_id || `${oar.oar_number}-${oar.part_number}`;
                  return (
                    <React.Fragment key={rowKey}>
                      <tr
                        onClick={() => toggleExpand(rowKey)}
                        className={`hover:bg-zinc-50/50 dark:hover:bg-zinc-800/40 cursor-pointer ${
                          oar.classification?.toUpperCase() === "NPD" ? "bg-rose-50/20 dark:bg-rose-950/10" : ""
                        }`}
                      >
                        <td className="py-3 px-3 text-zinc-400">
                          {expanded[rowKey] ? (
                            <ChevronDown className="h-3.5 w-3.5 text-blue-600" />
                          ) : (
                            <ChevronRight className="h-3.5 w-3.5" />
                          )}
                        </td>
                      <td className="py-3 px-3">
                        <div className="font-mono font-bold text-zinc-900 dark:text-zinc-100">
                          {oar.oar_number}
                        </div>
                        <div className="mt-1">
                          {oar.classification?.toUpperCase() === "NPD" ? (
                            <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold bg-rose-100 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-800">
                              🔬 NPD
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">
                              🏭 PROD
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="py-3 px-3">
                        <div className="text-zinc-800 dark:text-zinc-200">{oar.customer_name}</div>
                        <div className="text-[10px] text-zinc-400 font-mono">{oar.customer_code}</div>
                      </td>
                      <td className="py-3 px-3">
                        <div className="mb-1">
                          <POCoverageBadge status={oar.po_coverage_status} customerPo={oar.customer_po} size="sm" />
                        </div>
                        <div className="flex flex-col gap-0.5">
                          <div className="font-bold text-xs text-zinc-900 dark:text-zinc-100 flex items-center gap-1.5 flex-wrap">
                            <span className="font-mono">{oar.customer_part_number || oar.part_number}</span>
                            {oar.customer_part_number && oar.customer_part_number !== oar.part_number && (
                              <span
                                className="inline-flex items-center px-1.5 py-0.5 rounded text-[9px] font-mono font-semibold bg-zinc-100 dark:bg-zinc-800 text-zinc-600 dark:text-zinc-400 border border-zinc-200 dark:border-zinc-700/80"
                                title="VSPL Internal Part Code"
                              >
                                Internal: {oar.part_number}
                              </span>
                            )}
                          </div>
                          {oar.part_name && (
                            <div className="text-[10px] text-zinc-400 truncate max-w-xs">{oar.part_name}</div>
                          )}
                        </div>
                        <div className="flex items-center gap-2 text-[10px] text-zinc-400 mt-1 font-mono flex-wrap">
                          <span>OAR Date: <strong className="text-zinc-700 dark:text-zinc-300">{formatDate(oar.oar_date || oar.created_at)}</strong></span>
                          {oar.revised_commitment_date ? (
                            <span
                              className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-50 dark:bg-amber-950/50 border border-amber-300 dark:border-amber-700 text-amber-800 dark:text-amber-200 font-bold"
                              title={oar.commitment_date_revision_reason ? `Revised: ${oar.commitment_date_revision_reason}` : "Revised Commitment Date"}
                            >
                              <span>• Revised Commit: <strong>{formatDate(oar.revised_commitment_date)}</strong></span>
                              <span className="px-1 py-0.2 rounded text-[8px] bg-amber-200 dark:bg-amber-800 text-amber-900 dark:text-amber-100 font-extrabold">
                                Rev {oar.commitment_date_revision_count || 1}
                              </span>
                              {oar.commitment_date && (
                                <span className="text-[9px] text-zinc-400 font-normal line-through">({formatDate(oar.commitment_date)})</span>
                              )}
                            </span>
                          ) : oar.commitment_date ? (
                            <span className="inline-flex items-center gap-1 text-blue-600 dark:text-blue-400 font-bold">
                              <span>• Commit: <strong>{formatDate(oar.commitment_date)}</strong></span>
                              <span className="px-1 py-0.2 rounded text-[8px] bg-blue-100 dark:bg-blue-900/60 text-blue-700 dark:text-blue-300 font-semibold">
                                Target
                              </span>
                            </span>
                          ) : (
                            <span className="text-zinc-500 font-medium">• Commit: <span className="font-semibold px-1.5 py-0.2 rounded text-[9px] bg-zinc-100 dark:bg-zinc-800 text-zinc-500 border border-zinc-200 dark:border-zinc-700">Not Set</span></span>
                          )}
                          {oar.delivery_date && (
                            <span>• Delivery: <strong className="text-zinc-700 dark:text-zinc-300">{formatDate(oar.delivery_date)}</strong></span>
                          )}
                          {oar.po_date && (
                            <span>• PO Date: <strong className="text-zinc-700 dark:text-zinc-300">{formatDate(oar.po_date)}</strong></span>
                          )}
                        </div>
                      </td>
                      <td className="py-3 px-3 text-right font-mono font-bold text-zinc-900 dark:text-zinc-100">
                        {oar.oar_qty}
                      </td>
                      <td className="py-3 px-3 text-right font-mono font-bold text-emerald-600">
                        {oar.oar_fulfilled}
                      </td>
                      <td className="py-3 px-3 text-right font-mono font-bold">
                        <span className={oar.oar_shortfall === 0 ? "text-emerald-600" : "text-rose-600"}>
                          {oar.oar_shortfall}
                        </span>
                      </td>
                      <td className="py-3 px-3 text-right font-mono font-bold text-emerald-600">{oar.dispatched_qty ?? 0}</td>
                      <td className="py-3 px-3 text-right font-mono font-bold">
                        <span className={(oar.to_dispatch_qty ?? 0) === 0 ? "text-emerald-600" : "text-amber-600"}>{oar.to_dispatch_qty ?? 0}</span>
                      </td>
                      <td className="py-3 px-3 text-center">
                        <span className={`inline-block rounded-md px-2 py-0.5 text-[10px] font-bold ${
                          oar.dispatch_state === "CLOSED" ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-300"
                          : oar.dispatch_state === "PARTIAL" ? "bg-amber-100 text-amber-700 dark:bg-amber-950/50 dark:text-amber-300"
                          : oar.dispatch_state === "REJECTED" ? "bg-rose-100 text-rose-700 dark:bg-rose-950/50 dark:text-rose-300"
                          : "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"}`}>
                          {oar.dispatch_state === "CLOSED" ? "CLOSED" : oar.dispatch_state === "PARTIAL" ? "PARTLY DISPATCHED" : oar.dispatch_state === "REJECTED" ? "REJECTED" : "OPEN"}
                        </span>
                      </td>
                      <td className="py-3 px-3 text-center font-mono font-semibold text-zinc-700 dark:text-zinc-300">
                        <span className="font-bold">{oar.num_wos}</span>
                        <span className="text-[10px] text-zinc-400 ml-1">
                          ({oar.num_original_wos} orig / {oar.num_patch_wos} patch)
                        </span>
                      </td>
                      <td className="py-3 px-3 text-right font-mono font-bold text-blue-600">
                        {oar.total_produced}
                      </td>
                      <td className="py-3 px-3 text-right font-mono font-bold text-rose-600">
                        {oar.total_rejected}
                      </td>
                      <td className="py-3 px-3">
                        <Badge variant={getRAGVariant(oar.status)} size="sm">
                          {oar.status.toUpperCase()}
                        </Badge>
                      </td>
                      <td className="py-3 px-3 text-right">
                        <div className="flex items-center justify-end gap-1.5">
                          <Link
                            href={`/planning/wo-generation?oar=${encodeURIComponent(oar.oar_number)}`}
                            onClick={(e) => e.stopPropagation()}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold transition-colors cursor-pointer shadow-xs whitespace-nowrap"
                            title="Generate Work Order(s) for this OAR"
                          >
                            <Plus className="h-3 w-3" />
                            <span>+ Gen WO</span>
                          </Link>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              handleOpenEditOar(oar);
                            }}
                            className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-blue-50 hover:bg-blue-100 dark:bg-blue-950/40 dark:hover:bg-blue-900/50 text-blue-700 dark:text-blue-300 text-xs font-bold border border-blue-200 dark:border-blue-900/50 transition-colors cursor-pointer shadow-xs whitespace-nowrap"
                            title="Edit OAR Classification (NPD / Production), Dates & Details"
                          >
                            <Edit3 className="h-3.5 w-3.5 text-blue-600 dark:text-blue-400" />
                            <span>Edit OAR</span>
                          </button>
                        </div>
                      </td>
                    </tr>

                    {expanded[rowKey] && (
                      <tr>
                        <td colSpan={16} className="bg-zinc-50/90 dark:bg-zinc-950/80 p-0 border-y-2 border-indigo-200/80 dark:border-indigo-900/60 shadow-inner">
                          <div className="p-4 pb-6 space-y-4">
                            {/* OAR Genealogy Metric Cards */}
                            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
                              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3 shadow-xs">
                                <div className="flex items-center gap-1.5 text-[10px] font-bold text-zinc-400 uppercase">
                                  <Boxes className="h-3.5 w-3.5 text-zinc-500" />
                                  <span>OAR Target</span>
                                </div>
                                <div className="mt-1 text-lg font-mono font-extrabold text-zinc-900 dark:text-zinc-50">
                                  {oar.oar_qty} <span className="text-xs font-normal text-zinc-400">pcs</span>
                                </div>
                              </div>

                              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3 shadow-xs">
                                <div className="flex items-center gap-1.5 text-[10px] font-bold text-blue-500 uppercase">
                                  <GitBranch className="h-3.5 w-3.5" />
                                  <span>WOs Created</span>
                                </div>
                                <div className="mt-1 text-lg font-mono font-extrabold text-zinc-900 dark:text-zinc-50">
                                  {oar.num_wos}{" "}
                                  <span className="text-[10px] font-medium text-zinc-400">
                                    ({oar.num_original_wos} orig + {oar.num_patch_wos} patch)
                                  </span>
                                </div>
                              </div>

                              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3 shadow-xs">
                                <div className="flex items-center gap-1.5 text-[10px] font-bold text-blue-600 uppercase">
                                  <Layers className="h-3.5 w-3.5" />
                                  <span>Total Produced</span>
                                </div>
                                <div className="mt-1 text-lg font-mono font-extrabold text-blue-600">
                                  {oar.total_produced} <span className="text-xs font-normal text-zinc-400">pcs</span>
                                </div>
                              </div>

                              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3 shadow-xs">
                                <div className="flex items-center gap-1.5 text-[10px] font-bold text-rose-500 uppercase">
                                  <AlertTriangle className="h-3.5 w-3.5" />
                                  <span>Total Rejections</span>
                                </div>
                                <div className="mt-1 text-lg font-mono font-extrabold text-rose-600">
                                  {oar.total_rejected} <span className="text-xs font-normal text-zinc-400">pcs</span>
                                </div>
                              </div>

                              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3 shadow-xs">
                                <div className="flex items-center gap-1.5 text-[10px] font-bold text-emerald-600 uppercase">
                                  <CheckCircle2 className="h-3.5 w-3.5" />
                                  <span>OAR Fulfilled</span>
                                </div>
                                <div className="mt-1 text-lg font-mono font-extrabold text-emerald-600">
                                  {oar.oar_fulfilled} <span className="text-xs font-normal text-zinc-400">pcs</span>
                                </div>
                              </div>

                              <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-3 shadow-xs">
                                <div className="flex items-center gap-1.5 text-[10px] font-bold text-amber-500 uppercase">
                                  <AlertTriangle className="h-3.5 w-3.5" />
                                  <span>OAR Shortfall</span>
                                </div>
                                <div className="mt-1 text-lg font-mono font-extrabold text-amber-600">
                                  {oar.oar_shortfall} <span className="text-xs font-normal text-zinc-400">pcs</span>
                                </div>
                              </div>
                            </div>

                            {/* WO-level genealogy table */}
                            <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-hidden shadow-xs">
                              <div className="px-3 py-2 border-b border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-950 flex flex-wrap items-center justify-between gap-2">
                                <div className="flex items-center gap-2 flex-wrap">
                                  <span className="text-xs font-bold text-zinc-800 dark:text-zinc-200">
                                    Work Order Genealogy Breakdown
                                  </span>
                                  <span className="text-[10px] text-zinc-400 font-mono">
                                    ({oar.work_orders.length} Work Order{oar.work_orders.length === 1 ? "" : "s"} linked to {oar.oar_number})
                                  </span>
                                  
                                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-blue-50 dark:bg-blue-950/50 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800">
                                    Customer Part: {oar.customer_part_number || oar.part_number}
                                  </span>
                                  {oar.customer_part_number && oar.customer_part_number !== oar.part_number && (
                                    <span className="text-[10px] text-zinc-400 font-mono">
                                      (Internal: {oar.part_number})
                                    </span>
                                  )}
                                </div>

                                <div className="flex items-center gap-2">
                                  <Link
                                    href={`/planning/wo-generation?oar=${encodeURIComponent(oar.oar_number)}`}
                                    className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold shadow-xs transition-colors cursor-pointer"
                                    title="Generate Work Order(s) for this OAR"
                                  >
                                    <Plus className="h-3.5 w-3.5" />
                                    <span>+ Generate WO</span>
                                  </Link>

                                  <button
                                    type="button"
                                    onClick={() => handleOpenEditOar(oar)}
                                    className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-blue-50 hover:bg-blue-100 dark:bg-blue-950/40 dark:hover:bg-blue-900/50 text-blue-700 dark:text-blue-300 text-xs font-bold border border-blue-200 dark:border-blue-900/50 transition-colors cursor-pointer"
                                    title="Edit OAR Classification (NPD / Production), Dates & Details"
                                  >
                                    <Edit3 className="h-3.5 w-3.5 text-blue-600 dark:text-blue-400" />
                                    <span>Edit OAR Details</span>
                                  </button>

                                  {oar.oar_shortfall > 0 && (
                                    <button
                                      type="button"
                                      onClick={() => handleOpenPatchModal(oar)}
                                      className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg bg-purple-600 hover:bg-purple-700 text-white text-xs font-bold shadow-xs transition-colors cursor-pointer"
                                      title={`Create Patch/Replacement WO for shortfall of ${oar.oar_shortfall} pcs`}
                                    >
                                      <Plus className="h-3.5 w-3.5" />
                                      <span>+ Create Patch WO</span>
                                    </button>
                                  )}
                                </div>
                              </div>

                              {oar.work_orders.length === 0 ? (
                                <div className="p-6 text-center bg-zinc-50 dark:bg-zinc-900/50 rounded-xl border border-dashed border-zinc-200 dark:border-zinc-800 space-y-2">
                                  <div className="text-xs text-zinc-500 font-medium">
                                    No Work Orders have been created for this OAR yet.
                                  </div>
                                  <Link
                                    href={`/planning/wo-generation?oar=${encodeURIComponent(oar.oar_number)}`}
                                    className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold shadow-sm transition-colors cursor-pointer"
                                  >
                                    <Plus className="h-4 w-4" />
                                    <span>Generate Work Order(s) Now</span>
                                  </Link>
                                </div>
                              ) : (
                                <div className="overflow-x-auto">
                                  <table className="w-full text-left text-[11px]">
                                    <thead className="text-zinc-400 uppercase text-[9px] font-bold bg-zinc-50/50 dark:bg-zinc-950/50 border-b border-zinc-100 dark:border-zinc-800">
                                      <tr>
                                        <th className="py-2 px-2.5">WO ID</th>
                                        <th className="py-2 px-2.5">WO Gen Date</th>
                                        <th className="py-2 px-2.5">Commitment Date</th>
                                        <th className="py-2 px-2.5">Type</th>
                                        <th className="py-2 px-2.5">Source WO</th>
                                        <th className="py-2 px-2.5 text-right">Repl Qty</th>
                                        <th className="py-2 px-2.5 text-right">WO Qty</th>
                                        <th className="py-2 px-2.5 text-right">Produced</th>
                                        <th className="py-2 px-2.5 text-right font-bold text-emerald-600">Production OK</th>
                                        <th className="py-2 px-2.5 text-right font-bold text-rose-600">Rejected</th>
                                        <th className="py-2 px-2.5 text-right font-bold text-emerald-600">Final Good</th>
                                        <th className="py-2 px-2.5">Stage</th>
                                        <th className="py-2 px-2.5">Release Status</th>
                                        <th className="py-2 px-2.5">WO Status</th>
                                        <th className="py-2 px-2.5 text-right">Dispatched</th>
                                        <th className="py-2 px-2.5 text-right">Actions</th>
                                      </tr>
                                    </thead>
                                    <tbody className="divide-y divide-zinc-100 dark:divide-zinc-800/60 font-medium">
                                      {oar.work_orders.map((wo) => (
                                        <tr key={wo.wo_id || wo.wo_number} className="hover:bg-zinc-50/50 dark:hover:bg-zinc-800/30">
                                          <td className="py-2 px-2.5 font-mono font-bold text-zinc-900 dark:text-zinc-100">
                                            <div className="flex items-center gap-1.5">
                                              <span>{wo.wo_number}</span>
                                              {wo.classification?.toUpperCase() === "NPD" && (
                                                <span className="px-1 py-0.2 rounded text-[8px] font-bold bg-rose-100 dark:bg-rose-950/80 text-rose-700 dark:text-rose-300 border border-rose-300 dark:border-rose-800">
                                                  NPD
                                                </span>
                                              )}
                                            </div>
                                          </td>
                                          <td className="py-2 px-2.5 font-mono text-[10px] text-zinc-600 dark:text-zinc-300 whitespace-nowrap">
                                            {formatDate(wo.wo_date || wo.created_at)}
                                          </td>
                                          <td className="py-2 px-2.5 font-mono text-[10px] whitespace-nowrap">
                                            {wo.revised_commitment_date || oar.revised_commitment_date ? (
                                              <div className="flex items-center gap-1">
                                                <span className="font-bold text-amber-700 dark:text-amber-300">
                                                  {formatDate(wo.revised_commitment_date || oar.revised_commitment_date)}
                                                </span>
                                                <span className="px-1 py-0.2 rounded text-[8px] font-bold bg-amber-100 dark:bg-amber-900/60 text-amber-800 dark:text-amber-200 border border-amber-300 dark:border-amber-700">
                                                  Rev {wo.commitment_date_revision_count || oar.commitment_date_revision_count || 1}
                                                </span>
                                              </div>
                                            ) : (wo.commitment_date || oar.commitment_date) ? (
                                              <span className="font-semibold text-blue-600 dark:text-blue-400">
                                                {formatDate(wo.commitment_date || oar.commitment_date)}
                                              </span>
                                            ) : (
                                              <span className="text-zinc-400">--</span>
                                            )}
                                          </td>
                                          <td className="py-2 px-2.5">
                                            <span
                                              className={`inline-block px-1.5 py-0.5 rounded text-[9px] font-bold ${
                                                wo.wo_type === "PATCH"
                                                  ? "bg-purple-100 dark:bg-purple-950/60 text-purple-700 dark:text-purple-300 border border-purple-200 dark:border-purple-800"
                                                  : "bg-blue-100 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 border border-blue-200 dark:border-blue-800"
                                              }`}
                                            >
                                              {wo.wo_type}
                                            </span>
                                          </td>
                                          <td className="py-2 px-2.5 font-mono text-[10px] text-zinc-500">
                                            {wo.source_wo_number || "—"}
                                          </td>
                                          <td className="py-2 px-2.5 text-right font-mono font-semibold text-zinc-700 dark:text-zinc-300">
                                            {wo.replacement_qty > 0 ? wo.replacement_qty : "—"}
                                          </td>
                                          <td className="py-2 px-2.5 text-right font-mono font-bold text-zinc-900 dark:text-zinc-100">
                                            {wo.allocated_qty}
                                          </td>
                                          <td className="py-2 px-2.5 text-right font-mono font-bold text-blue-600">
                                            {wo.production_qty}
                                          </td>
                                          <td className="py-2 px-2.5 text-right font-mono font-bold text-emerald-600">
                                            {wo.good_qty}
                                          </td>
                                          <td className="py-2 px-2.5 text-right font-mono font-bold text-rose-600">
                                            {wo.rejected_qty}
                                          </td>
                                          <td className="py-2 px-2.5 text-right font-mono font-extrabold text-emerald-600 bg-emerald-50/40 dark:bg-emerald-950/20">
                                            {wo.final_good_contribution}
                                          </td>
                                          <td className="py-2 px-2.5 font-mono font-bold text-blue-600">
                                            {wo.current_stage}
                                          </td>
                                          <td className="py-2 px-2.5">
                                            {wo.release_status === "RELEASED" ? (
                                              <div>
                                                <Badge variant="green" size="sm">
                                                  RELEASED
                                                </Badge>
                                                {wo.release_date && (
                                                  <div className="text-[9px] text-zinc-400 font-mono mt-0.5 whitespace-nowrap">
                                                    {formatDate(wo.release_date)}
                                                  </div>
                                                )}
                                              </div>
                                            ) : wo.ready_for_production ? (
                                              <Badge variant="purple" size="sm">
                                                READY FOR PROD
                                              </Badge>
                                            ) : (
                                              <Badge variant="amber" size="sm">
                                                NOT RELEASED
                                              </Badge>
                                            )}
                                          </td>
                                          <td className="py-2 px-2.5">
                                            <Badge variant={getRAGVariant(wo.wo_status)} size="sm">
                                              {wo.wo_status.replace(/_/g, " ").toUpperCase()}
                                            </Badge>
                                          </td>
                                          <td className="py-2 px-2.5 text-right font-mono font-semibold text-zinc-600 dark:text-zinc-400">
                                            {wo.dispatched_qty}
                                          </td>
                                          <td className="py-2 px-2.5 text-right">
                                            <div className="flex items-center justify-end gap-2">
                                              <Link
                                                href={`/planning/wo-release?wo=${encodeURIComponent(wo.wo_number)}`}
                                                className={`inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded border transition-colors ${
                                                  wo.release_status === "RELEASED"
                                                    ? "text-zinc-600 dark:text-zinc-400 bg-zinc-100 dark:bg-zinc-800 border-zinc-200 dark:border-zinc-700 hover:text-zinc-900 dark:hover:text-zinc-100"
                                                    : "text-purple-600 hover:text-purple-700 bg-purple-50 dark:bg-purple-950/50 border-purple-200 dark:border-purple-800"
                                                }`}
                                              >
                                                <span>{wo.release_status === "RELEASED" ? "Route / Release" : "Plan & Release"}</span>
                                                <ArrowRight className="h-2.5 w-2.5" />
                                              </Link>
                                              <Link
                                                href={`/planning/route-card/${encodeURIComponent(wo.wo_number)}`}
                                                className="inline-flex items-center gap-1 text-[10px] font-bold px-2 py-0.5 rounded border text-emerald-700 bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200 dark:border-emerald-800 hover:bg-emerald-100"
                                                title="Open the printable route card (A4 portrait)"
                                              >
                                                <span>Route Card / Print</span>
                                              </Link>
                                              <Link
                                                href={`/production/tracking?wo=${wo.wo_number}`}
                                                className="inline-flex items-center gap-1 text-blue-600 hover:underline font-bold text-[10px]"
                                              >
                                                <span>Detail</span>
                                                <ArrowRight className="h-2.5 w-2.5" />
                                              </Link>
                                            </div>
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              )}
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                  );
                })}

                {displayedOars.length === 0 && !loading && (
                  <tr>
                    <td colSpan={14} className="py-10 text-center text-zinc-400">
                      <div className="flex flex-col items-center gap-2">
                        <FileSpreadsheet className="h-8 w-8 text-zinc-300 dark:text-zinc-700" />
                        <span>No OARs match your search.</span>
                      </div>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Create Patch / Replacement WO Modal */}
        {patchModalOar && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-xs p-4">
            <div className="bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl shadow-2xl w-full max-w-lg overflow-hidden">
              <div className="px-6 py-4 border-b border-zinc-200 dark:border-zinc-800 flex items-center justify-between bg-zinc-50 dark:bg-zinc-950/60">
                <div className="flex items-center gap-2">
                  <div className="p-1.5 rounded-lg bg-purple-100 dark:bg-purple-950/60 text-purple-600">
                    <Plus className="h-4 w-4" />
                  </div>
                  <div>
                    <h3 className="text-sm font-bold text-zinc-900 dark:text-zinc-100">
                      Create Patch / Replacement WO
                    </h3>
                    <p className="text-[11px] text-zinc-400">
                      Authoritative shortfall recovery against OAR {patchModalOar.oar_number}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setPatchModalOar(null)}
                  className="p-1 rounded-lg text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              {patchSuccess ? (
                <div className="p-6 space-y-4">
                  <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4 space-y-2">
                    <div className="flex items-center gap-2 text-emerald-700 dark:text-emerald-400 font-bold text-xs">
                      <CheckCircle2 className="h-4 w-4" />
                      <span>Patch Work Order Created Successfully</span>
                    </div>
                    <p className="text-xs text-zinc-700 dark:text-zinc-300">
                      Patch WO <strong className="font-mono text-purple-600">{patchSuccess.replacement_wo_number}</strong> ({patchSuccess.quantity} pcs) was created as <span className="font-semibold text-amber-600">DRAFT / Unreleased</span> against OAR <strong className="font-mono">{patchSuccess.oar_number}</strong>.
                    </p>
                    <div className="text-[11px] text-zinc-500 dark:text-zinc-400 bg-white/70 dark:bg-zinc-900/70 p-2.5 rounded-lg border border-emerald-500/20 space-y-1">
                      <div className="font-semibold text-zinc-700 dark:text-zinc-300">Required Release Workflow:</div>
                      <div>1. Engineering Readiness &amp; Release</div>
                      <div>2. Manufacturing Readiness &amp; Release</div>
                      <div>3. WO Release &amp; Route Configuration</div>
                    </div>
                  </div>

                  <div className="flex items-center justify-end gap-3 pt-2">
                    <button
                      type="button"
                      onClick={() => setPatchModalOar(null)}
                      className="px-4 py-2 rounded-xl text-xs font-semibold text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors cursor-pointer"
                    >
                      Close
                    </button>
                    <Link
                      href={patchSuccess?.replacement_wo_number ? `/planning/wo-release?wo=${encodeURIComponent(patchSuccess.replacement_wo_number)}` : "/planning/wo-release"}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-bold shadow-sm transition-colors"
                    >
                      <span>Proceed to WO Release</span>
                      <ArrowRight className="h-3.5 w-3.5" />
                    </Link>
                  </div>
                </div>
              ) : (
                <form onSubmit={handleCreatePatchWO} className="p-6 space-y-4">
                  {patchError && (
                    <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-600 font-medium">
                      {patchError}
                    </div>
                  )}

                  {/* OAR Context Cards */}
                  <div className="grid grid-cols-3 gap-2 p-3 bg-zinc-50 dark:bg-zinc-950/60 rounded-xl border border-zinc-200 dark:border-zinc-800 text-center">
                    <div>
                      <div className="text-[10px] text-zinc-400 font-bold uppercase">Required Qty</div>
                      <div className="text-sm font-mono font-extrabold text-zinc-900 dark:text-zinc-100">
                        {patchModalOar.oar_qty} <span className="text-[10px] text-zinc-400">pcs</span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] text-emerald-600 font-bold uppercase">Fulfilled</div>
                      <div className="text-sm font-mono font-extrabold text-emerald-600">
                        {patchModalOar.oar_fulfilled} <span className="text-[10px] text-zinc-400">pcs</span>
                      </div>
                    </div>
                    <div>
                      <div className="text-[10px] text-rose-500 font-bold uppercase">Shortfall</div>
                      <div className="text-sm font-mono font-extrabold text-rose-600">
                        {patchModalOar.oar_shortfall} <span className="text-[10px] text-zinc-400">pcs</span>
                      </div>
                    </div>
                  </div>

                  <div className="space-y-3">
                    <div>
                      <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                        Source Work Order
                      </label>
                      <select
                        value={selectedSourceWo}
                        onChange={(e) => setSelectedSourceWo(e.target.value)}
                        className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs text-zinc-900 dark:text-zinc-100 font-mono focus:border-purple-500 focus:outline-none"
                      >
                        {patchModalOar.work_orders.map((w) => (
                          <option key={w.wo_number} value={w.wo_number}>
                            {w.wo_number} ({w.wo_type} - Qty: {w.allocated_qty}, Good: {w.good_qty}, Rej: {w.rejected_qty})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                        Patch WO Quantity <span className="text-rose-500">*</span>
                      </label>
                      <div className="relative">
                        <input
                          type="number"
                          min={1}
                          max={patchModalOar.oar_shortfall}
                          value={patchQty}
                          onChange={(e) => setPatchQty(e.target.value === "" ? "" : Number(e.target.value))}
                          required
                          className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-mono font-bold text-zinc-900 dark:text-zinc-100 focus:border-purple-500 focus:outline-none"
                        />
                        <span className="absolute right-3 top-2 text-[10px] text-zinc-400 font-medium">
                          Max: {patchModalOar.oar_shortfall} pcs
                        </span>
                      </div>
                    </div>

                    <div>
                      <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                        Reason <span className="text-rose-500">*</span>
                      </label>
                      <textarea
                        rows={2}
                        value={patchReason}
                        onChange={(e) => setPatchReason(e.target.value)}
                        required
                        placeholder="Reason for raising replacement/patch WO..."
                        className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-2.5 text-xs text-zinc-900 dark:text-zinc-100 focus:border-purple-500 focus:outline-none"
                      />
                    </div>

                    <div>
                      <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                        Remarks (Optional)
                      </label>
                      <input
                        type="text"
                        value={patchRemarks}
                        onChange={(e) => setPatchRemarks(e.target.value)}
                        placeholder="Additional notes..."
                        className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs text-zinc-900 dark:text-zinc-100 focus:border-purple-500 focus:outline-none"
                      />
                    </div>
                  </div>

                  <div className="flex items-center justify-end gap-3 pt-3 border-t border-zinc-200 dark:border-zinc-800">
                    <button
                      type="button"
                      onClick={() => setPatchModalOar(null)}
                      disabled={patchSubmitting}
                      className="px-4 py-2 rounded-xl text-xs font-semibold text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors cursor-pointer"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={patchSubmitting}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-purple-600 hover:bg-purple-700 text-white text-xs font-bold shadow-sm transition-colors cursor-pointer disabled:opacity-50"
                    >
                      {patchSubmitting ? (
                        <>
                          <RotateCw className="h-3.5 w-3.5 animate-spin" />
                          <span>Creating...</span>
                        </>
                      ) : (
                        <>
                          <Plus className="h-3.5 w-3.5" />
                          <span>Create Patch WO</span>
                        </>
                      )}
                    </button>
                  </div>
                </form>
              )}
            </div>
          </div>
        )}

        {/* Edit OAR Commitment Date & Delivery Details Modal */}
        {editModalOar && (
          <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-xs p-3 sm:p-6 overflow-hidden">
            <div className="bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 rounded-2xl max-w-2xl w-full max-h-[88vh] flex flex-col shadow-2xl overflow-hidden">
              {/* Sticky Header */}
              <div className="flex items-center justify-between px-6 py-3.5 border-b border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shrink-0">
                <div className="flex items-center gap-2.5">
                  <div className="p-1.5 rounded-lg bg-blue-50 dark:bg-blue-950/60 text-blue-600 dark:text-blue-400">
                    <Calendar className="h-5 w-5" />
                  </div>
                  <div>
                    <h3 className="text-sm font-bold text-zinc-900 dark:text-zinc-100">
                      Edit OAR Details &amp; Classification
                    </h3>
                    <p className="text-[11px] text-zinc-500 font-mono">
                      OAR: <span className="font-semibold text-zinc-800 dark:text-zinc-200">{editModalOar.oar_number}</span> • Customer: <span className="font-semibold text-zinc-800 dark:text-zinc-200">{editModalOar.customer_code}</span>
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setEditModalOar(null)}
                  className="text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 p-1 rounded-lg hover:bg-zinc-100 dark:hover:bg-zinc-800 transition cursor-pointer"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              {editSuccess ? (
                <div className="p-6 overflow-y-auto">
                  <div className="p-4 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 text-xs text-emerald-700 dark:text-emerald-300 space-y-2">
                    <div className="flex items-center gap-1.5 font-bold">
                      <CheckCircle2 className="h-4 w-4" />
                      <span>OAR Updated Successfully!</span>
                    </div>
                    <p>{editSuccess}</p>
                    <div className="pt-2">
                      <button
                        type="button"
                        onClick={() => setEditModalOar(null)}
                        className="px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white font-semibold text-xs cursor-pointer shadow-sm transition"
                      >
                        Close
                      </button>
                    </div>
                  </div>
                </div>
              ) : (
                <form onSubmit={handleUpdateOar} className="flex flex-col flex-1 overflow-hidden">
                  {/* Scrollable Form Body */}
                  <div className="overflow-y-auto px-6 py-4 space-y-4 flex-1">
                    {editError && (
                      <div className="p-3 rounded-xl bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-800 text-xs text-rose-600 dark:text-rose-400 font-medium">
                        {editError}
                      </div>
                    )}

                    {/* Context Summary Cards */}
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 p-3 rounded-xl bg-zinc-50 dark:bg-zinc-800/50 text-xs border border-zinc-200/70 dark:border-zinc-800">
                      <div>
                        <span className="text-[10px] uppercase font-bold text-zinc-400 block">Customer PO</span>
                        <p className="font-semibold text-zinc-800 dark:text-zinc-200 truncate">{editModalOar.customer_po || "—"}</p>
                      </div>
                      <div>
                        <span className="text-[10px] uppercase font-bold text-zinc-400 block">Current Part</span>
                        <p className="font-mono font-semibold text-zinc-800 dark:text-zinc-200 truncate">
                          {editModalOar.customer_part_number || editModalOar.part_number}
                        </p>
                      </div>
                      <div>
                        <span className="text-[10px] uppercase font-bold text-zinc-400 block">Allocated to WOs</span>
                        <p className="font-mono font-bold text-blue-600">{editModalOar.allocated_qty || 0} pcs</p>
                      </div>
                      <div>
                        <span className="text-[10px] uppercase font-bold text-zinc-400 block">Current Status</span>
                        <p className="font-bold text-emerald-600 uppercase">{editModalOar.status}</p>
                      </div>
                    </div>

                    {/* Row 1: Qty & Customer Part Number (2 columns) */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                      <div>
                        <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                          OAR &amp; PO Qty (pcs) *
                        </label>
                        <input
                          type="number"
                          required
                          min={editModalOar.allocated_qty || 1}
                          value={editOarQty}
                          onChange={(e) => setEditOarQty(e.target.value === "" ? "" : Number(e.target.value))}
                          className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-bold font-mono text-zinc-900 dark:text-zinc-100 focus:border-blue-500 focus:outline-none"
                        />
                        <p className="text-[10px] text-zinc-500 mt-1">
                          {editModalOar.allocated_qty > 0 ? (
                            <span className="text-amber-600 dark:text-amber-400 font-semibold">
                              Min {editModalOar.allocated_qty} pcs (already planned in WOs)
                            </span>
                          ) : (
                            "Syncs directly with linked Customer PO line"
                          )}
                        </p>
                      </div>

                      <div>
                        <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                          Customer Part Number
                        </label>
                        <input
                          type="text"
                          value={editCustomerPartNumber}
                          onChange={(e) => setEditCustomerPartNumber(e.target.value)}
                          placeholder={editModalOar.part_number}
                          className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-semibold text-zinc-900 dark:text-zinc-100 focus:border-blue-500 focus:outline-none font-mono"
                        />
                        <p className="text-[10px] text-zinc-400 mt-1">
                          Drawing or catalog part number printed on customer PO
                        </p>
                      </div>
                    </div>

                    {/* Row 2: Classification & Status (2 columns) */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                      <div>
                        <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                          Order Classification
                        </label>
                        <div className="grid grid-cols-2 gap-2">
                          <button
                            type="button"
                            onClick={() => setEditOrderType("Production")}
                            className={`px-3 py-2 rounded-xl text-xs font-bold border transition-all text-center flex items-center justify-center gap-1.5 cursor-pointer ${
                              editOrderType === "Production"
                                ? "border-emerald-500 bg-emerald-50 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-300 shadow-xs ring-1 ring-emerald-500"
                                : "border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900/50 text-zinc-600 dark:text-zinc-400 hover:border-zinc-300"
                            }`}
                          >
                            🏭 Production
                          </button>
                          <button
                            type="button"
                            onClick={() => setEditOrderType("NPD")}
                            className={`px-3 py-2 rounded-xl text-xs font-bold border transition-all text-center flex items-center justify-center gap-1.5 cursor-pointer ${
                              editOrderType === "NPD"
                                ? "border-purple-500 bg-purple-50 dark:bg-purple-950/40 text-purple-700 dark:text-purple-300 shadow-xs ring-1 ring-purple-500"
                                : "border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900/50 text-zinc-600 dark:text-zinc-400 hover:border-zinc-300"
                            }`}
                          >
                            🔬 NPD
                          </button>
                        </div>
                      </div>

                      <div>
                        <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                          OAR Status
                        </label>
                        <select
                          value={editStatus}
                          onChange={(e) => setEditStatus(e.target.value)}
                          className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-semibold text-zinc-900 dark:text-zinc-100 focus:border-blue-500 focus:outline-none"
                        >
                          <option value="accept">ACCEPT (Active Order)</option>
                          <option value="hold">HOLD (Temporarily On Hold)</option>
                          <option value="reject">REJECT (Order Rejected)</option>
                        </select>
                      </div>
                    </div>

                    {/* Row 3: Commitment Dates in Highlight Box (2 columns) */}
                    <div className="p-3.5 rounded-xl bg-blue-50/50 dark:bg-blue-950/20 border border-blue-200/60 dark:border-blue-800/60 space-y-3">
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                        <div>
                          <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                            Original Commitment Date
                          </label>
                          <input
                            type="date"
                            value={editCommitmentDate}
                            onChange={(e) => setEditCommitmentDate(e.target.value)}
                            className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-semibold text-zinc-900 dark:text-zinc-100 focus:border-blue-500 focus:outline-none"
                          />
                          <p className="text-[10px] text-zinc-400 mt-1">Baseline accepted date on creation</p>
                        </div>

                        <div>
                          <div className="flex items-center justify-between mb-1">
                            <label className="block text-[11px] font-bold text-amber-700 dark:text-amber-300 uppercase tracking-wider">
                              Revised Commitment Date
                            </label>
                            <span className="px-1.5 py-0.2 rounded text-[9px] font-bold bg-amber-200 dark:bg-amber-800 text-amber-900 dark:text-amber-100">
                              {editModalOar.commitment_date_revision_count ? `${editModalOar.commitment_date_revision_count} Rev(s)` : "Initial"}
                            </span>
                          </div>
                          <input
                            type="date"
                            value={editRevisedCommitmentDate}
                            onChange={(e) => setEditRevisedCommitmentDate(e.target.value)}
                            className="w-full rounded-xl border border-amber-300 dark:border-amber-700 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-bold text-amber-900 dark:text-amber-100 focus:border-amber-500 focus:outline-none"
                          />
                          <p className="text-[10px] text-zinc-400 mt-1">Changing updates revision count &amp; logs history</p>
                        </div>
                      </div>

                      <div>
                        <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                          Revision Reason
                        </label>
                        <input
                          type="text"
                          value={editRevisionReason}
                          onChange={(e) => setEditRevisionReason(e.target.value)}
                          placeholder="e.g. Delayed approval / Material shortage / Machine maintenance"
                          className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs text-zinc-900 dark:text-zinc-100 focus:border-blue-500 focus:outline-none"
                        />
                      </div>
                    </div>

                    {/* Row 4: Delivery Date & Remarks (2 columns) */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
                      <div>
                        <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                          Customer Delivery Date
                        </label>
                        <input
                          type="date"
                          value={editDeliveryDate}
                          onChange={(e) => setEditDeliveryDate(e.target.value)}
                          className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs font-semibold text-zinc-900 dark:text-zinc-100 focus:border-blue-500 focus:outline-none"
                        />
                      </div>

                      <div>
                        <label className="block text-[11px] font-bold text-zinc-700 dark:text-zinc-300 uppercase tracking-wider mb-1">
                          Remarks / Notes
                        </label>
                        <input
                          type="text"
                          value={editRemarks}
                          onChange={(e) => setEditRemarks(e.target.value)}
                          placeholder="Optional remarks or instructions..."
                          className="w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 px-3 py-2 text-xs text-zinc-900 dark:text-zinc-100 focus:border-blue-500 focus:outline-none"
                        />
                      </div>
                    </div>
                  </div>

                  {/* Sticky Footer */}
                  <div className="px-6 py-3 border-t border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-800/60 flex items-center justify-between shrink-0">
                    <div>
                      {editModalOar && (!editModalOar.allocated_qty || editModalOar.allocated_qty === 0) && (
                        <button
                          type="button"
                          onClick={handleDeleteOar}
                          disabled={editSubmitting}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold text-rose-600 dark:text-rose-400 hover:bg-rose-50 dark:hover:bg-rose-950/40 border border-rose-200 dark:border-rose-800/60 transition-colors cursor-pointer disabled:opacity-50"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                          <span>Delete OAR</span>
                        </button>
                      )}
                    </div>
                    <div className="flex items-center gap-2.5">
                      <button
                        type="button"
                        onClick={() => setEditModalOar(null)}
                        disabled={editSubmitting}
                        className="px-4 py-2 rounded-xl text-xs font-semibold text-zinc-600 dark:text-zinc-300 hover:bg-zinc-200 dark:hover:bg-zinc-700 transition-colors cursor-pointer"
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        disabled={editSubmitting}
                        className="inline-flex items-center gap-1.5 px-5 py-2 rounded-xl bg-blue-600 hover:bg-blue-500 text-white text-xs font-bold shadow-xs transition-colors cursor-pointer disabled:opacity-50"
                      >
                        {editSubmitting ? (
                          <>
                            <RotateCw className="h-3.5 w-3.5 animate-spin" />
                            <span>Saving...</span>
                          </>
                        ) : (
                          <>
                            <CheckCircle2 className="h-3.5 w-3.5" />
                            <span>Save Changes</span>
                          </>
                        )}
                      </button>
                    </div>
                  </div>
                </form>
              )}
            </div>
          </div>
        )}
      </div>
    </AppShell>
  );
}


