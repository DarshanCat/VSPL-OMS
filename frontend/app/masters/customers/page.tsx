"use client";
import React, { useEffect, useState } from "react";
import Link from "next/link";
import { AppShell } from "@/app/components/layout/AppShell";
import { getMasterCustomers, createMasterCustomer, updateMasterCustomer, getCurrentUserRoles, MasterCustomer } from "@/lib/api";
import { UserPlus, AlertTriangle, Building2, Layers, Pencil } from "lucide-react";

export default function CustomerMasterPage() {
  const [customers, setCustomers] = useState<MasterCustomer[]>([]);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState("");

  const [customerCode, setCustomerCode] = useState("");
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [gst, setGst] = useState("");
  const [contactPerson, setContactPerson] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [createError, setCreateError] = useState("");
  const [creating, setCreating] = useState(false);
  const [rowBusy, setRowBusy] = useState<string | null>(null);
  // Only the Sales team may edit an existing customer (the server enforces it too).
  const [canEdit, setCanEdit] = useState(false);
  useEffect(() => { setCanEdit(getCurrentUserRoles().includes("sales")); }, []);

  // Edit form: the customer code stays fixed (it is the key used by POs and schedules).
  const [editId, setEditId] = useState<string | null>(null);
  const [editCode, setEditCode] = useState("");
  const [eName, setEName] = useState("");
  const [eGst, setEGst] = useState("");
  const [eContact, setEContact] = useState("");
  const [eEmail, setEEmail] = useState("");
  const [ePhone, setEPhone] = useState("");
  const [eAddress, setEAddress] = useState("");
  const [editError, setEditError] = useState("");
  const [saving, setSaving] = useState(false);

  function startEdit(c: MasterCustomer) {
    setEditId(c.id);
    setEditCode(c.customer_code);
    setEName(c.name || "");
    setEGst(c.gst || "");
    setEContact(c.contact_person || "");
    setEEmail(c.email || "");
    setEPhone(c.phone || "");
    setEAddress(c.address || "");
    setEditError("");
  }

  async function handleSaveEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!editId) return;
    setEditError("");
    setSaving(true);
    try {
      // An empty box clears that field.
      await updateMasterCustomer({
        id: editId,
        name: eName,
        gst: eGst,
        contact_person: eContact,
        email: eEmail,
        phone: ePhone,
        address: eAddress,
      });
      setEditId(null);
      await loadCustomers();
    } catch (err: any) {
      setEditError(err?.response?.data?.detail || "Could not save the customer.");
    } finally {
      setSaving(false);
    }
  }

  async function loadCustomers() {
    setLoading(true);
    setListError("");
    try {
      const data = await getMasterCustomers();
      setCustomers(data);
    } catch (err: any) {
      setListError(err?.response?.data?.detail || "Could not load customers.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadCustomers();
  }, []);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    setCreateError("");
    setCreating(true);
    try {
      await createMasterCustomer({
        customer_code: customerCode,
        name,
        address: address || undefined,
        gst: gst || undefined,
        contact_person: contactPerson || undefined,
        email: email || undefined,
        phone: phone || undefined,
      });
      setCustomerCode("");
      setName("");
      setAddress("");
      setGst("");
      setContactPerson("");
      setEmail("");
      setPhone("");
      await loadCustomers();
    } catch (err: any) {
      setCreateError(err?.response?.data?.detail || "Could not create customer.");
    } finally {
      setCreating(false);
    }
  }

  async function handleToggleActive(c: MasterCustomer) {
    setRowBusy(c.id);
    try {
      await updateMasterCustomer({ id: c.id, is_active: !c.is_active });
      await loadCustomers();
    } catch (err: any) {
      setListError(err?.response?.data?.detail || "Could not update customer.");
    } finally {
      setRowBusy(null);
    }
  }

  return (
    <AppShell>
      <div className="max-w-6xl mx-auto space-y-6">
        <div>
          <span className="rounded-md bg-blue-600 px-2 py-0.5 text-[10px] font-bold text-white uppercase tracking-wider">
            Masters
          </span>
          <h1 className="text-2xl font-extrabold tracking-tight text-zinc-900 dark:text-zinc-50 mt-1">
            Customer Master
          </h1>
          <p className="text-xs text-zinc-500 dark:text-zinc-400 mt-0.5">
            Customer profile used across PO Master, Schedule Master, and Order Intake.
          </p>
        </div>

        <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 p-5 shadow-sm">
          <h3 className="text-sm font-bold text-zinc-900 dark:text-zinc-100 flex items-center gap-2">
            <UserPlus className="h-4 w-4 text-blue-500" /> Add Customer
          </h3>
          {createError && (
            <div className="mt-3 flex items-start gap-1.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 px-2.5 py-1.5 text-[11px] font-medium text-rose-600 dark:text-rose-400">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
              <span>{createError}</span>
            </div>
          )}
          <form onSubmit={handleCreate} className="mt-3 grid grid-cols-1 md:grid-cols-3 gap-3">
            <input required placeholder="Customer code" value={customerCode} onChange={(e) => setCustomerCode(e.target.value)}
              className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
            <input required placeholder="Customer name" value={name} onChange={(e) => setName(e.target.value)}
              className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
            <input placeholder="GST" value={gst} onChange={(e) => setGst(e.target.value)}
              className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
            <input placeholder="Contact person" value={contactPerson} onChange={(e) => setContactPerson(e.target.value)}
              className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
            <input type="email" placeholder="Email" value={email} onChange={(e) => setEmail(e.target.value)}
              className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
            <input placeholder="Phone" value={phone} onChange={(e) => setPhone(e.target.value)}
              className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
            <input placeholder="Address" value={address} onChange={(e) => setAddress(e.target.value)}
              className="md:col-span-3 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
            <button type="submit" disabled={creating}
              className="md:col-span-3 justify-self-end rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white hover:bg-blue-500 disabled:opacity-60 transition-colors">
              {creating ? "Creating..." : "Add Customer"}
            </button>
          </form>
        </div>

        {canEdit && editId && (
          <div className="rounded-2xl border border-amber-300 dark:border-amber-700 bg-white dark:bg-zinc-900 p-5 shadow-sm">
            <h3 className="text-sm font-bold text-zinc-900 dark:text-zinc-100 flex items-center gap-2">
              <Pencil className="h-4 w-4 text-amber-500" /> Edit Customer <span className="font-mono text-xs text-zinc-500">{editCode}</span>
            </h3>
            {editError && (
              <div className="mt-3 flex items-start gap-1.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 px-2.5 py-1.5 text-[11px] font-medium text-rose-600 dark:text-rose-400">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                <span>{editError}</span>
              </div>
            )}
            <form onSubmit={handleSaveEdit} className="mt-3 grid grid-cols-1 md:grid-cols-3 gap-3">
              <input required placeholder="Customer name" value={eName} onChange={(e) => setEName(e.target.value)}
                className="md:col-span-2 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
              <input placeholder="GST" value={eGst} onChange={(e) => setEGst(e.target.value)}
                className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
              <input placeholder="Contact person" value={eContact} onChange={(e) => setEContact(e.target.value)}
                className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
              <input type="email" placeholder="Email" value={eEmail} onChange={(e) => setEEmail(e.target.value)}
                className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
              <input placeholder="Phone" value={ePhone} onChange={(e) => setEPhone(e.target.value)}
                className="rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
              <input placeholder="Address" value={eAddress} onChange={(e) => setEAddress(e.target.value)}
                className="md:col-span-3 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-transparent px-3 py-2 text-xs" />
              <div className="md:col-span-3 flex justify-end gap-2">
                <button type="button" onClick={() => setEditId(null)}
                  className="rounded-xl bg-zinc-100 dark:bg-zinc-800 px-4 py-2 text-xs font-bold text-zinc-700 dark:text-zinc-300 hover:bg-zinc-200 dark:hover:bg-zinc-700 transition-colors">
                  Cancel
                </button>
                <button type="submit" disabled={saving}
                  className="rounded-xl bg-blue-600 px-4 py-2 text-xs font-bold text-white hover:bg-blue-500 disabled:opacity-60 transition-colors">
                  {saving ? "Saving..." : "Save changes"}
                </button>
              </div>
            </form>
          </div>
        )}

        <div className="rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shadow-sm overflow-hidden">
          <div className="p-4 border-b border-zinc-100 dark:border-zinc-800 flex items-center gap-2">
            <Building2 className="h-4 w-4 text-zinc-500" />
            <h3 className="text-sm font-bold text-zinc-900 dark:text-zinc-100">Existing Customers</h3>
          </div>
          {listError && (
            <div className="m-4 flex items-start gap-1.5 rounded-lg bg-rose-50 dark:bg-rose-950/40 px-2.5 py-1.5 text-[11px] font-medium text-rose-600 dark:text-rose-400">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
              <span>{listError}</span>
            </div>
          )}
          {loading ? (
            <div className="p-4 text-xs text-zinc-500">Loading...</div>
          ) : (
            <table className="w-full text-xs">
              <thead className="bg-zinc-50 dark:bg-zinc-800/50 text-zinc-500 dark:text-zinc-400">
                <tr>
                  <th className="text-left px-4 py-2 font-semibold">Code</th>
                  <th className="text-left px-4 py-2 font-semibold">Name</th>
                  <th className="text-left px-4 py-2 font-semibold">Contact</th>
                  <th className="text-left px-4 py-2 font-semibold">Email</th>
                  <th className="text-left px-4 py-2 font-semibold">Phone</th>
                  <th className="text-left px-4 py-2 font-semibold">Status</th>
                  <th className="text-right px-4 py-2 font-semibold">Actions</th>
                </tr>
              </thead>
              <tbody>
                {customers.map((c) => (
                  <tr key={c.id} className="border-t border-zinc-100 dark:border-zinc-800">
                    <td className="px-4 py-2 font-mono">{c.customer_code}</td>
                    <td className="px-4 py-2">{c.name}</td>
                    <td className="px-4 py-2">{c.contact_person || "-"}</td>
                    <td className="px-4 py-2">{c.email || "-"}</td>
                    <td className="px-4 py-2">{c.phone || "-"}</td>
                    <td className="px-4 py-2">
                      <span className={`rounded-md px-2 py-0.5 text-[10px] font-bold uppercase ${c.is_active ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-950/50 dark:text-emerald-400" : "bg-zinc-200 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400"}`}>
                        {c.is_active ? "Active" : "Inactive"}
                      </span>
                    </td>
                    <td className="px-4 py-2 text-right">
                      <div className="flex items-center justify-end gap-1.5">
                        <Link
                          href={`/masters/parts?customer_code=${encodeURIComponent(c.customer_code)}`}
                          className="inline-flex items-center gap-1 rounded-lg bg-blue-50 dark:bg-blue-950/50 px-2.5 py-1 text-[11px] font-semibold text-blue-700 dark:text-blue-300 hover:bg-blue-100 dark:hover:bg-blue-900/50 transition-colors"
                          title="View customer parts in Part Master"
                        >
                          <Layers className="h-3 w-3" />
                          View Parts
                        </Link>
                        {canEdit && <button
                          type="button"
                          onClick={() => startEdit(c)}
                          className="inline-flex items-center gap-1 rounded-lg bg-amber-50 dark:bg-amber-950/40 px-2.5 py-1 text-[11px] font-semibold text-amber-700 dark:text-amber-300 hover:bg-amber-100 dark:hover:bg-amber-900/50 transition-colors"
                          title="Edit this customer"
                        >
                          <Pencil className="h-3 w-3" />
                          Edit
                        </button>}
                        {canEdit && <button
                          type="button"
                          disabled={rowBusy === c.id}
                          onClick={() => handleToggleActive(c)}
                          className="rounded-lg bg-zinc-100 dark:bg-zinc-800 px-2.5 py-1 text-[11px] font-semibold text-zinc-700 dark:text-zinc-300 hover:bg-zinc-200 dark:hover:bg-zinc-700 disabled:opacity-50 transition-colors"
                        >
                          {c.is_active ? "Deactivate" : "Activate"}
                        </button>}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </AppShell>
  );
}
