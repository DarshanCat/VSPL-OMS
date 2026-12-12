import axios from "axios";
import Cookies from "js-cookie";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "";

export const api = axios.create({
  baseURL: API_BASE,
});

api.interceptors.request.use((config) => {
  const token = Cookies.get("access_token");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  // Prevent browser caching of API responses across page transitions
  config.headers["Cache-Control"] = "no-cache, no-store, must-revalidate";
  config.headers["Pragma"] = "no-cache";
  return config;
});

// Auth
export async function login(email: string, password: string) {
  const { data } = await api.post("/api/v1/auth/login", { email, password });
  Cookies.set("access_token", data.access_token, { expires: 1 });
  return data;
}

export async function changePassword(currentPassword: string, newPassword: string) {
  const { data } = await api.post("/api/v1/auth/change-password", {
    current_password: currentPassword,
    new_password: newPassword,
  });
  // The backend issues a fresh token once must_change_password clears -- the old one
  // may have been obtained with the temporary password, whose hash no longer exists.
  Cookies.set("access_token", data.access_token, { expires: 1 });
  return data;
}

export function logout() {
  Cookies.remove("access_token");
  window.location.href = "/login";
}

// User context helper
export function getCurrentUserToken() {
  return Cookies.get("access_token");
}

// Decodes the role already embedded in the JWT payload by the backend
// (create_access_token includes {"role": user.role.value}) so the frontend can tailor
// navigation without a network round trip. This is a UI convenience only -- every
// endpoint enforces its own authorization server-side regardless of what this returns.
export function getCurrentUserRole(): string | null {
  const token = Cookies.get("access_token");
  if (!token) return null;
  try {
    const payloadB64 = token.split(".")[1];
    const json = JSON.parse(atob(payloadB64.replace(/-/g, "+").replace(/_/g, "/")));
    return json.role || null;
  } catch {
    return null;
  }
}

// Decodes all assigned roles (primary and secondary) from JWT payload
export function getCurrentUserRoles(): string[] {
  const token = Cookies.get("access_token");
  if (!token) return [];
  try {
    const payloadB64 = token.split(".")[1];
    const json = JSON.parse(atob(payloadB64.replace(/-/g, "+").replace(/_/g, "/")));
    if (Array.isArray(json.roles) && json.roles.length > 0) {
      return json.roles.map((r: string) => String(r).toLowerCase());
    }
    const roles: string[] = [];
    if (json.role) roles.push(String(json.role).toLowerCase());
    if (json.secondary_role) roles.push(String(json.secondary_role).toLowerCase());
    return roles;
  } catch {
    return [];
  }
}

// Server-resolved identity of the authenticated caller (never client-supplied) --
// used to render the sidebar's real logged-in user instead of a hardcoded placeholder.
export async function getCurrentUser(): Promise<{
  id: string;
  full_name: string;
  email: string;
  role: string;
  secondary_role?: string | null;
  roles?: string[];
  department?: string | null;
  is_active: boolean;
  must_change_password: boolean;
  is_super_admin?: boolean;
}> {
  const { data } = await api.get("/api/v1/auth/me");
  return data;
}

// User administration (ADMIN only -- enforced server-side regardless of who calls these)
export interface AdminUser {
  id: string;
  full_name: string;
  email: string;
  role: string;
  secondary_role?: string | null;
  roles?: string[];
  department?: string | null;
  is_active: boolean;
  must_change_password: boolean;
}

export interface TemporaryPasswordResult {
  user: AdminUser;
  temporary_password: string;
}

export async function getUsers(): Promise<AdminUser[]> {
  const { data } = await api.get("/api/v1/users");
  return data;
}

export async function createUser(payload: {
  full_name: string;
  email: string;
  department?: string;
  role: string;
}): Promise<TemporaryPasswordResult> {
  const { data } = await api.post("/api/v1/users", payload);
  return data;
}

export async function resetUserPassword(userId: string): Promise<TemporaryPasswordResult> {
  const { data } = await api.post(`/api/v1/users/${encodeURIComponent(userId)}/reset-password`);
  return data;
}

export async function setUserStatus(userId: string, isActive: boolean): Promise<AdminUser> {
  const { data } = await api.patch(`/api/v1/users/${encodeURIComponent(userId)}/status`, {
    is_active: isActive,
  });
  return data;
}

export async function updateUser(
  userId: string,
  payload: {
    full_name?: string;
    email?: string;
    department?: string | null;
    role?: string;
    secondary_role?: string | null;
  }
): Promise<AdminUser> {
  const { data } = await api.patch(`/api/v1/users/${encodeURIComponent(userId)}`, payload);
  return data;
}

export interface UserDeleteResult {
  success: boolean;
  message: string;
  user_id: string;
  email: string;
}

export async function deleteUser(userId: string): Promise<UserDeleteResult> {
  const { data } = await api.delete(`/api/v1/users/${encodeURIComponent(userId)}`);
  return data;
}

// Release chain: Engineering Release -> Manufacturing Release -> WO Release -> Production

export interface ReleaseEvidencePayload {
  document_name?: string;
  document_url?: string;
  document_revision?: string;
  remarks?: string;
}

export async function engineeringReleaseWorkOrder(woNumber: string, payload?: ReleaseEvidencePayload) {
  const { data } = await api.post(`/api/v1/operations/wo/${encodeURIComponent(woNumber)}/engineering-release`, payload || {});
  return data;
}

export async function manufacturingReleaseWorkOrder(woNumber: string, payload?: ReleaseEvidencePayload) {
  const { data } = await api.post(`/api/v1/operations/wo/${encodeURIComponent(woNumber)}/manufacturing-release`, payload || {});
  return data;
}

// Rejection Tracking & OAR Shortfall: Replacement / Patch WO Required
export interface ReplacementResult {
  success: boolean;
  nc_number?: string;
  replacement_wo_number: string;
  original_wo_number: string;
  oar_number: string;
  quantity: number;
  remaining_qty: number;
  message: string;
}

export async function createReplacement(payload: {
  nc_number?: string;
  oar_number?: string;
  source_wo_number?: string;
  quantity: number;
  reason: string;
  remarks?: string;
}): Promise<ReplacementResult> {
  const { data } = await api.post("/api/v1/rejection/replacement", payload);
  return data;
}

// Unified production stage summary (Target / Produced / Rejected / Good / WIP / Yet to Produce / Remaining Movable)
export interface StageDashboard {
  wo_number: string;
  stage: string;
  target_qty: number;
  total_produced: number;
  total_rejected: number;
  total_good: number;
  wip_qty: number;
  yet_to_produce: number;
  remaining_movable_qty: number;
  mrb_lock_status?: "UNLOCKED" | "LOCKED" | "PARTIAL";
  mrb_approved_movable_qty?: number;
  mrb_pending_qty?: number;
  pending_mrb_tickets?: string[];
}


export async function getStageSummary(woNumber: string, stage: string): Promise<StageDashboard> {
  const { data } = await api.get("/api/v1/production/stage-summary", { params: { wo_number: woNumber, stage } });
  return data;
}

// Master Data -- Machine
export interface MasterMachine {
  id: string;
  machine_code: string;
  machine_name: string;
  department?: string | null;
  is_active: boolean;
}

export async function getMasterMachines(): Promise<MasterMachine[]> {
  const { data } = await api.get("/api/v1/masters/machines");
  return data;
}

export async function createMasterMachine(payload: { machine_code: string; machine_name: string; department?: string }): Promise<MasterMachine> {
  const { data } = await api.post("/api/v1/masters/machines", payload);
  return data;
}

export async function updateMasterMachine(payload: { id: string; machine_code?: string; machine_name?: string; department?: string; is_active?: boolean }): Promise<MasterMachine> {
  const { data } = await api.put("/api/v1/masters/machines", payload);
  return data;
}

export async function deleteMasterMachine(id: string): Promise<{ success: boolean; message: string }> {
  const { data } = await api.delete(`/api/v1/masters/machines/${id}`);
  return data;
}

// Master Data -- Shift
export interface MasterShift {
  id: string;
  shift_code: string;
  shift_name: string;
  start_time?: string | null;
  end_time?: string | null;
  is_active: boolean;
}

export async function getShifts(): Promise<MasterShift[]> {
  const { data } = await api.get("/api/v1/masters/shifts");
  return data;
}

export async function createShift(payload: { shift_code: string; shift_name: string; start_time?: string; end_time?: string }): Promise<MasterShift> {
  const { data } = await api.post("/api/v1/masters/shifts", payload);
  return data;
}

export async function updateShift(payload: { id: string; shift_code?: string; shift_name?: string; start_time?: string; end_time?: string; is_active?: boolean }): Promise<MasterShift> {
  const { data } = await api.put("/api/v1/masters/shifts", payload);
  return data;
}

export async function deleteShift(id: string): Promise<{ success: boolean; message: string }> {
  const { data } = await api.delete(`/api/v1/masters/shifts/${id}`);
  return data;
}

// Master Data -- Operator
export interface MasterOperator {
  id: string;
  user_id?: string | null;
  employee_code?: string | null;
  display_name: string;
  is_active: boolean;
}

export async function getOperators(): Promise<MasterOperator[]> {
  const { data } = await api.get("/api/v1/masters/operators");
  return data;
}

export async function createOperator(payload: { user_id?: string; employee_code?: string; display_name: string }): Promise<MasterOperator> {
  const { data } = await api.post("/api/v1/masters/operators", payload);
  return data;
}

export async function updateOperator(payload: { id: string; employee_code?: string; display_name?: string; is_active?: boolean }): Promise<MasterOperator> {
  const { data } = await api.put("/api/v1/masters/operators", payload);
  return data;
}

export async function deleteOperator(id: string): Promise<{ success: boolean; message: string }> {
  const { data } = await api.delete(`/api/v1/masters/operators/${id}`);
  return data;
}

// Rejection Type master
export interface MasterRejectionType {
  id: string;
  code: string;
  name: string;
  description?: string | null;
  is_active: boolean;
  created_by?: string | null;
  updated_by?: string | null;
  created_at: string;
  updated_at?: string | null;
}

export async function getRejectionTypes(includeInactive = false): Promise<MasterRejectionType[]> {
  const { data } = await api.get("/api/v1/rejection/types", { params: { include_inactive: includeInactive } });
  return data;
}

export async function createRejectionType(payload: { code: string; name: string; description?: string }): Promise<MasterRejectionType> {
  const { data } = await api.post("/api/v1/rejection/types", payload);
  return data;
}

export async function updateRejectionType(payload: { id: string; name?: string; description?: string; is_active?: boolean }): Promise<MasterRejectionType> {
  const { data } = await api.put("/api/v1/rejection/types", payload);
  return data;
}

// Roles & Responsibilities (read-only reference)
export interface RoleInfo {
  role: string;
  display_name: string;
  department: string;
  permissions: string[];
  allowed_modules: string[];
}

export async function getRoles(): Promise<RoleInfo[]> {
  const { data } = await api.get("/api/v1/roles");
  return data;
}

// Dashboard
export async function getDashboardStats() {
  const { data } = await api.get("/api/v1/dashboard/stats");
  return data;
}

// Work Orders & Tracking
export interface WorkOrderListItem {
  id: string;
  setup_number?: string | null;
  setup_status?: string | null;
  wo_number: string;
  oar_number?: string | null;
  customer_code: string;
  customer_name: string;
  customer_po?: string | null;
  source_type?: string;
  po_coverage_status?: "SCHEDULED_AWAITING_PO" | "COMMERCIAL_PO_PENDING" | "PO_MATCHED" | "UNCONFIRMED" | string;
  part_number: string;
  customer_part_number?: string | null;
  part_name?: string | null;
  grade?: string | null;
  order_qty: number;
  physical_wo_qty: number;
  casting_process?: string | null;
  match_size?: number | null;
  current_stage: string;
  next_allowed_stage?: string | null;
  available_wip_at_current_stage: number;
  status: string;
  delivery_risk: string;
  shortfall: string;
  delivery_date?: string | null;
  commitment_date?: string | null;
  revised_commitment_date?: string | null;
  effective_commitment_date?: string | null;
  commitment_date_revision_count?: number;
  created_at: string;
  po_date?: string | null;
  oar_date?: string | null;
  wo_date?: string | null;
  release_date?: string | null;
  release_status?: string | null;
  is_released?: boolean;
  ready_for_production?: boolean;
  excess_qty?: number;
  shortfall_qty?: number;
  shortfall_reason?: string | null;
  heat_number?: string | null;
  classification?: string | null;
  route_stages?: string[] | null;
  is_at_vendor?: boolean;
  vendor_name?: string | null;
  vendor_dc?: string | null;
  vendor_qty?: number;
  vendor_dispatch_stage?: string | null;
  vendor_target_return_stage?: string | null;
  is_merged?: boolean;
  merged_oars?: {
    oar_number: string;
    order_id: string;
    customer_po?: string | null;
    allocated_qty: number;
  }[];
}

export interface PlanningSummary {
  unreleased_count: number;
  released_count: number;
  producing_today_count: number;
  ready_for_production_count: number;
  active_in_production_count: number;
  total_active_wos: number;
  total_dispatched_wos: number;
}

export async function getPlanningSummary(): Promise<PlanningSummary> {
  const { data } = await api.get("/api/v1/work-orders/planning-summary");
  return data;
}

export async function getWorkOrders(params?: {
  search?: string;
  stage?: string;
  customer_code?: string;
  status_filter?: string;
  casting_process?: string;
  release_filter?: string;
  sort_by?: string;
  exclude_dispatched?: boolean;
  from_date?: string;
  to_date?: string;
  date_type?: string;
  classification?: string;
  limit?: number;
  offset?: number;
}): Promise<WorkOrderListItem[]> {
  const { data } = await api.get("/api/v1/work-orders", { params });
  return data;
}

export async function getWorkOrderTracking(woIdentifier: string) {
  const { data } = await api.get(`/api/v1/work-orders/${encodeURIComponent(woIdentifier)}/tracking`);
  return data;
}

export async function getWorkOrderRoute(woIdentifier: string) {
  const { data } = await api.get(`/api/v1/work-orders/${encodeURIComponent(woIdentifier)}/route`);
  return data;
}

export async function getStageState(woIdentifier: string, stageName: string) {
  const { data } = await api.get(`/api/v1/work-orders/${encodeURIComponent(woIdentifier)}/stage/${encodeURIComponent(stageName)}/state`);
  return data;
}

// Production & WIP
export async function recordStageProduction(payload: {
  wo_number: string;
  stage: string;
  good_qty: number;
  rejected_quantity?: number;
  machine_id?: string;
  operator_name?: string;
  shift?: string;
  defect_code?: string;
  heat_number?: string;
  remarks?: string;
  client_request_id?: string;
  production_type?: "IN_HOUSE" | "VENDOR";
  vendor_name?: string;
  dc_number?: string;
  target_return_stage?: string;
  is_f1_shortfall_closure?: boolean;
  shortfall_reason?: string;
}) {
  const { data } = await api.post("/api/v1/production/entry", payload);
  return data;
}

export async function declareWOShortfall(woNumber: string, payload: {
  shortfall_qty: number;
  reason: string;
  create_patch_wo?: boolean;
  heat_number?: string;
  remarks?: string;
}) {
  const { data } = await api.post(`/api/v1/production/wo/${encodeURIComponent(woNumber)}/declare-shortfall`, payload);
  return data;
}

export async function moveParts(payload: {
  wo_number: string;
  from_stage: string;
  to_stage: string;
  quantity_moved: number;
  rejected_quantity?: number;
  machine_id?: string;
  operator_name?: string;
  shift?: string;
  defect_code?: string;
  heat_number?: string;
  remarks?: string;
  client_request_id?: string;
  production_type?: "IN_HOUSE" | "VENDOR";
  vendor_name?: string;
  dc_number?: string;
}) {
  const { data } = await api.post("/api/v1/production/move", payload);
  return data;
}

export async function getMovements(params?: { wo_number?: string; stage?: string; limit?: number }) {
  const { data } = await api.get("/api/v1/production/movements", { params });
  return data;
}

export async function getWIPMatrix() {
  const { data } = await api.get("/api/v1/production/wip");
  return data;
}

export async function getPlantReconciliation() {
  const { data } = await api.get("/api/v1/production/reconciliation");
  return data;
}

// Packing / BSR
export interface PackingQueueItem {
  id: string;
  work_order_id: string;
  wo_number: string;
  oar_number?: string | null;
  customer_name: string;
  part_number: string;
  customer_part_number?: string | null;
  part_name?: string | null;
  grade?: string | null;
  order_qty: number;
  fi_approved_qty: number;
  available_for_packing: number;
  received_qty: number;
  packed_qty: number;
  pending_qty: number;
  ready_for_dispatch_qty: number;
  dispatched_qty: number;
  status: string;
  updated_at: string;
}

export async function getPackingQueue(): Promise<PackingQueueItem[]> {
  const { data } = await api.get("/api/v1/packing/queue");
  return data;
}

export async function updatePacking(payload: {
  wo_number: string;
  packed_quantity: number;
  box_count?: number;
  package_type?: string;
  remarks?: string;
}) {
  const { data } = await api.post("/api/v1/packing/update", payload);
  return data;
}

// Dispatch
export interface DispatchItem {
  id: string;
  work_order_id: string;
  wo_number: string;
  customer_code?: string;
  customer_name: string;
  customer_po: string;
  part_number: string;
  customer_part_number?: string | null;
  invoice_number: string;
  tally_number?: string | null;
  dispatched_qty: number;
  dispatch_date: string;
  dispatcher_name?: string | null;
  unit_price?: number;
  total_invoice_value?: number;
  payment_status?: "UNPAID" | "PAID" | "PARTIALLY_PAID" | "OVERDUE" | string;
  paid_amount?: number;
  payment_date?: string | null;
  payment_reference?: string | null;
  payment_remarks?: string | null;
}

export interface CustomerReturnItem {
  id: string;
  return_number: string;
  customer_code: string;
  customer_name: string;
  customer_po?: string | null;
  invoice_number?: string | null;
  original_wo_number?: string | null;
  part_number: string;
  returned_qty: number;
  unit_price: number;
  total_return_value: number;
  complaint_reason: string;
  complaint_date: string;
  status: string;
  conversion_wo_number: string;
  entry_stage: string;
  destination_oar_number?: string | null;
  created_by_name?: string | null;
  created_at: string;
}

export async function getDispatchQueue() {
  const { data } = await api.get("/api/v1/dispatch/queue");
  return data;
}

export async function executeDispatch(payload: {
  wo_number: string;
  invoice_number?: string;
  sales_invoice_id?: string;
  dispatched_quantity: number;
  unit_price?: number;
  payment_status?: string;
  paid_amount?: number;
  payment_reference?: string;
  customer_po?: string;
  vehicle_number?: string;
  transporter?: string;
  remarks?: string;
  client_request_id?: string;
  invoice_amount?: string;
  tally_number?: string;
}) {
  const { data } = await api.post("/api/v1/dispatch/ship", payload);
  return data;
}

export async function getDispatchHistory(): Promise<DispatchItem[]> {
  const { data } = await api.get("/api/v1/dispatch/history");
  return data;
}

export async function updateDispatchTally(dispatchId: string, tallyNumber: string): Promise<DispatchItem> {
  const { data } = await api.patch(`/api/v1/dispatch/${encodeURIComponent(dispatchId)}/tally`, { tally_number: tallyNumber });
  return data;
}

export async function updateInvoicePayment(dispatchId: string, payload: {
  payment_status: string;
  paid_amount?: number;
  payment_date?: string;
  payment_reference?: string;
  payment_remarks?: string;
}): Promise<DispatchItem> {
  const { data } = await api.patch(`/api/v1/dispatch/${encodeURIComponent(dispatchId)}/payment`, payload);
  return data;
}

export async function lookupProductPricing(params: {
  customer_code?: string;
  part_number?: string;
  wo_number?: string;
}): Promise<{ unit_price: number; source: string }> {
  const { data } = await api.get("/api/v1/dispatch/pricing-lookup", { params });
  return data;
}

export async function createCustomerReturn(payload: {
  customer_code: string;
  customer_name?: string;
  customer_po?: string;
  invoice_number?: string;
  original_wo_number?: string;
  part_number: string;
  returned_qty: number;
  unit_price?: number;
  complaint_reason: string;
  conversion_wo_number?: string;
  entry_stage?: string;
  destination_oar_number?: string;
}) {
  const { data } = await api.post("/api/v1/dispatch/returns", payload);
  return data;
}

export async function getCustomerReturns(params?: {
  customer_code?: string;
  search?: string;
}): Promise<CustomerReturnItem[]> {
  const { data } = await api.get("/api/v1/dispatch/returns", { params });
  return data;
}

// Operations
export async function createOrderIntake(payload: {
  customer_code: string;
  customer_name: string;
  customer_po: string;
  part_number: string;
  customer_part_number?: string;
  grade?: string;
  part_description?: string;
  po_quantity: number;
  max_batch_size?: number;
  delivery_date?: string;
  commitment_date?: string;
  order_type?: string;
  wo_quantities?: number[];
  source_type?: string;
  po_line_id?: string;
  schedule_id?: string;
  oar_number?: string;
  create_wos?: boolean;
}) {
  const { data } = await api.post("/api/v1/operations/intake", payload);
  return data;
}

export interface NextSequences {
  next_oar_number: string;
  next_wo_number: string;
}

export async function getNextSequences(): Promise<NextSequences> {
  const { data } = await api.get("/api/v1/operations/next-sequences");
  return data;
}

export interface WorkOrderCreatePayload {
  oar_number: string;
  wo_number?: string;
  physical_wo_qty: number;
  wo_quantities?: number[];
  allow_overrun?: boolean;
  wo_date?: string;
  target_date?: string;
  casting_process?: "CENTRIFUGAL" | "CONTINUOUS" | string;
  heat_number?: string;
  route_stages?: string[];
  remarks?: string;
}

export interface WorkOrderCreateResult {
  success: boolean;
  wo_number: string;
  wos_created: string[];
  wo_quantities: number[];
  order_id: string;
  oar_number: string;
  customer_code: string;
  part_number: string;
  physical_wo_qty: number;
  current_stage: string;
  status: string;
  release_status: string;
  created_at: string;
  message: string;
  merged_oars?: { oar_number: string; customer_po?: string | null; qty: number }[];
}

export interface MergedWorkOrderCreatePayload {
  oar_allocations: { oar_number: string; qty: number }[];
  wo_number?: string;
  allow_overrun?: boolean;
  classification?: string;
  wo_date?: string;
  target_date?: string;
  casting_process?: "CENTRIFUGAL" | "CONTINUOUS" | string;
  heat_number?: string;
  route_stages?: string[];
  remarks?: string;
}

export async function createWorkOrder(payload: WorkOrderCreatePayload): Promise<WorkOrderCreateResult> {
  const { data } = await api.post("/api/v1/operations/work-orders", payload);
  return data;
}

export async function createMergedWorkOrder(payload: MergedWorkOrderCreatePayload): Promise<WorkOrderCreateResult> {
  const { data } = await api.post("/api/v1/operations/work-orders/merge", payload);
  return data;
}

export interface WorkOrderUpdatePayload {
  wo_number?: string;
  physical_wo_qty?: number;
  wo_date?: string | null;
  target_date?: string | null;
  casting_process?: string | null;
  heat_number?: string | null;
  route_stages?: string[] | null;
  remarks?: string | null;
  allow_overrun?: boolean;
}

export async function updateWorkOrder(
  woIdentifier: string,
  payload: WorkOrderUpdatePayload
): Promise<WorkOrderListItem> {
  const { data } = await api.put(`/api/v1/operations/work-orders/${encodeURIComponent(woIdentifier)}`, payload);
  return data;
}

export interface MovableWorkOrderItem {
  wo_id: string;
  wo_number: string;
  oar_number?: string | null;
  customer_code: string;
  customer_name: string;
  part_number: string;
  part_name?: string | null;
  from_stage: string;
  to_stage?: string | null;
  movable_wip: number;
  current_stage: string;
  heat_number?: string | null;
  delivery_date?: string | null;
  created_at?: string | null;
  priority_rank: number;
  mrb_status?: "APPROVED" | "PENDING_MRB" | "PARTIAL";
  pending_mrb_count?: number;
  mrb_pending_qty?: number;
}

export async function getMovableWorkOrders(limit?: number, stage?: string): Promise<MovableWorkOrderItem[]> {
  const { data } = await api.get("/api/v1/work-orders/movable", {
    params: {
      ...(limit ? { limit } : {}),
      ...(stage && stage !== "ALL" ? { stage } : {})
    },
  });
  return data;
}

export async function bulkApproveMRBReviews(
  stage?: string,
  notes?: string
): Promise<{ success: boolean; approved_count: number; message: string }> {
  const { data } = await api.post("/api/v1/mrb/bulk-approve", null, {
    params: { stage: stage && stage !== "ALL" ? stage : undefined, notes },
  });
  return data;
}

export async function batchApproveStageMRB(
  woNumber: string,
  stage: string,
  notes?: string
): Promise<{ success: boolean; approved_count: number; message: string }> {
  const { data } = await api.post("/api/v1/mrb/stage-approve", null, {
    params: { wo_number: woNumber, stage, notes },
  });
  return data;
}


// --- Masters: Customer / PO / Schedule ---

export interface MasterCustomer {
  id: string;
  customer_code: string;
  name: string;
  address?: string | null;
  gst?: string | null;
  contact_person?: string | null;
  email?: string | null;
  phone?: string | null;
  is_active: boolean;
}

export async function getMasterCustomers(): Promise<MasterCustomer[]> {
  const { data } = await api.get("/api/v1/masters/customers");
  return data;
}

export async function createMasterCustomer(payload: {
  customer_code: string;
  name: string;
  address?: string;
  gst?: string;
  contact_person?: string;
  email?: string;
  phone?: string;
  is_active?: boolean;
}): Promise<MasterCustomer> {
  const { data } = await api.post("/api/v1/masters/customers", payload);
  return data;
}

export async function updateMasterCustomer(payload: {
  id: string;
  name?: string;
  address?: string;
  gst?: string;
  contact_person?: string;
  email?: string;
  phone?: string;
  is_active?: boolean;
}): Promise<MasterCustomer> {
  const { data } = await api.put("/api/v1/masters/customers", payload);
  return data;
}

export interface POLineWorkOrderSummary {
  wo_id: string;
  wo_number: string;
  wo_status: string;
  release_status: "AWAITING_ENG_RELEASE" | "AWAITING_MFG_RELEASE" | "AWAITING_WO_RELEASE" | "RELEASED";
}

export interface POLineOrderSummary {
  oar_id: string;
  oar_number?: string | null;
  order_status: string;
  po_coverage_status: "PO_MATCHED" | "SCHEDULED_AWAITING_PO" | "COMMERCIAL_PO_PENDING" | "UNCONFIRMED";
  work_orders: POLineWorkOrderSummary[];
}

export interface POLineOut {
  id: string;
  part_number: string;
  customer_part_number?: string | null;
  po_qty: number;
  unit_price?: number;
  line_total?: number;
  allocated_qty: number;
  available_qty: number;
  required_date?: string | null;
  orders: POLineOrderSummary[];
}

export interface POMasterOut {
  id: string;
  po_number: string;
  customer_code: string;
  customer_name: string;
  po_date?: string | null;
  validity_date?: string | null;
  status: string;
  total_value?: number;
  total_qty?: number;
  lines: POLineOut[];
}

export async function getPOMasters(customerCode?: string): Promise<POMasterOut[]> {
  const { data } = await api.get("/api/v1/masters/pos", {
    params: customerCode ? { customer_code: customerCode } : undefined,
  });
  return data;
}

export interface POLineCreatePayload {
  part_number?: string;
  customer_part_number?: string;
  po_qty: number;
  unit_price?: number;
  line_total?: number;
  required_date?: string;
}

export async function createPOMaster(payload: {
  po_number: string;
  customer_code: string;
  po_date?: string;
  validity_date?: string;
  total_value?: number;
  lines: POLineCreatePayload[];
}): Promise<POMasterOut> {
  const { data } = await api.post("/api/v1/masters/pos", payload);
  return data;
}

export interface POLineUpdatePayload {
  id?: string;
  part_number?: string;
  customer_part_number?: string;
  po_qty: number;
  unit_price?: number;
  line_total?: number;
  required_date?: string;
}

export interface POMasterUpdatePayload {
  po_number?: string;
  customer_code?: string;
  po_date?: string;
  validity_date?: string;
  status?: string;
  total_value?: number;
  lines?: POLineUpdatePayload[];
}

export async function updatePOMaster(poId: string, payload: POMasterUpdatePayload): Promise<POMasterOut> {
  const { data } = await api.put(`/api/v1/masters/pos/${encodeURIComponent(poId)}`, payload);
  return data;
}

/** Changes one PO line's unit price and nothing else (Sales dashboards' Edit price). */
export async function updatePOLinePrice(poId: string, lineId: string, unitPrice: number): Promise<POMasterOut> {
  const { data } = await api.put(`/api/v1/masters/pos/${encodeURIComponent(poId)}/lines/${encodeURIComponent(lineId)}/price`, { unit_price: unitPrice });
  return data;
}

/** Prices an order that has no PO line or schedule by recording its PO line in PO Master. */
export async function setOrderPrice(orderId: string, unitPrice: number): Promise<POMasterOut> {
  const { data } = await api.put(`/api/v1/masters/orders/${encodeURIComponent(orderId)}/price`, { unit_price: unitPrice });
  return data;
}

export async function deletePOMaster(poId: string): Promise<{ message: string }> {
  const { data } = await api.delete(`/api/v1/masters/pos/${encodeURIComponent(poId)}`);
  return data;
}

export interface ScheduleOut {
  id: string;
  schedule_number: string;
  customer_code: string;
  customer_name: string;
  part_number: string;
  customer_part_number?: string | null;
  part_description?: string | null;
  scheduled_qty: number;
  allocated_qty?: number;
  available_qty?: number;
  unit_price?: number;
  total_value?: number;
  required_date?: string | null;
  customer_schedule_ref?: string | null;
  po_status: string;
  linked_oar_number?: string | null;
  linked_oar_numbers?: string[];
}

export async function getSchedules(customerCode?: string): Promise<ScheduleOut[]> {
  const { data } = await api.get("/api/v1/masters/schedules", {
    params: customerCode ? { customer_code: customerCode } : undefined,
  });
  return data;
}

export async function createSchedule(payload: {
  customer_code: string;
  part_number?: string;
  customer_part_number?: string;
  scheduled_qty: number;
  unit_price?: number;
  required_date?: string;
  customer_schedule_ref?: string;
}): Promise<ScheduleOut> {
  const { data } = await api.post("/api/v1/masters/schedules", payload);
  return data;
}

export async function updateSchedule(
  scheduleId: string,
  payload: {
    customer_code?: string;
    part_number?: string;
    customer_part_number?: string;
    scheduled_qty?: number;
    unit_price?: number;
    total_value?: number;
    required_date?: string;
    customer_schedule_ref?: string;
    po_status?: string;
  }
): Promise<ScheduleOut> {
  const { data } = await api.put(`/api/v1/masters/schedules/${scheduleId}`, payload);
  return data;
}

export async function deleteSchedule(scheduleId: string): Promise<{ message: string }> {
  const { data } = await api.delete(`/api/v1/masters/schedules/${scheduleId}`);
  return data;
}

// --- PO <-> Schedule Matching ---

export interface MatchCandidate {
  schedule_id: string;
  schedule_number: string;
  part_number: string;
  scheduled_qty: number;
  required_date?: string | null;
  oar_number?: string | null;
  quantity_match: "EXACT" | "PO_BELOW_SCHEDULE" | "PO_ABOVE_SCHEDULE";
  mismatch_message?: string | null;
}

export interface DuplicateCheckResult {
  has_candidate: boolean;
  candidates: MatchCandidate[];
  message?: string | null;
}

export async function checkScheduleDuplicate(customerCode: string, partNumber: string): Promise<DuplicateCheckResult> {
  const { data } = await api.get("/api/v1/po-matching/check-duplicate", {
    params: { customer_code: customerCode, part_number: partNumber },
  });
  return data;
}

export interface POLineMatchStatus {
  po_line_id: string;
  po_number: string;
  part_number: string;
  po_qty: number;
  used_by_orders: number;
  matched_to_schedules: number;
  available_for_matching: number;
  can_match: boolean;
  reason?: string | null;
}

/** Can this PO line still be matched to a schedule, and if not, why. */
export async function getPOLineMatchStatus(poLineId: string): Promise<POLineMatchStatus> {
  const { data } = await api.get("/api/v1/po-matching/line-status", { params: { po_line_id: poLineId } });
  return data;
}

export async function getMatchCandidates(poLineId: string): Promise<MatchCandidate[]> {
  const { data } = await api.get("/api/v1/po-matching/candidates", { params: { po_line_id: poLineId } });
  return data;
}

export interface MatchConfirmResponse {
  success: boolean;
  oar_number: string;
  schedule_number: string;
  po_number: string;
  quantity_match: string;
  message: string;
}

export async function confirmMatch(payload: {
  po_line_id: string;
  schedule_id: string;
  acknowledge_mismatch?: boolean;
}): Promise<MatchConfirmResponse> {
  const { data } = await api.post("/api/v1/po-matching/match", payload);
  return data;
}

export interface OARWorkOrderSummary {
  wo_id: string;
  wo_number: string;
  wo_type: "ORIGINAL" | "PATCH";
  is_replacement: boolean;
  source_wo_id?: string | null;
  source_wo_number?: string | null;
  replacement_qty: number;
  allocated_qty: number;
  production_qty: number;
  good_qty: number;
  rejected_qty: number;
  final_good_contribution: number;
  release_status: string;
  current_stage: string;
  wo_status: string;
  ok_completed: number;
  rejected: number;
  movable_wip: number;
  dispatched_qty: number;
  wo_date?: string | null;
  created_at?: string | null;
  release_date?: string | null;
  is_released?: boolean;
  ready_for_production?: boolean;
  classification?: string | null;
  heat_number?: string | null;
  commitment_date?: string | null;
  revised_commitment_date?: string | null;
  effective_commitment_date?: string | null;
  commitment_date_revision_count?: number;
}

export interface OARListItem {
  oar_number: string;
  order_id: string;
  part_id?: string;
  fulfilled_from_stock_qty?: number;
  customer_code: string;
  customer_name: string;
  customer_po: string;
  source_type?: string;
  oar_po_status?: string | null;
  po_matched?: boolean;
  po_coverage_status?: "SCHEDULED_AWAITING_PO" | "COMMERCIAL_PO_PENDING" | "PO_MATCHED" | "UNCONFIRMED" | string;
  part_number: string;
  customer_part_number?: string | null;
  part_name?: string | null;
  oar_qty: number;
  allocated_qty: number;
  remaining_qty: number;
  num_wos: number;
  num_original_wos: number;
  num_patch_wos: number;
  total_produced: number;
  total_good: number;
  total_rejected: number;
  oar_fulfilled: number;
  oar_shortfall: number;
  dispatched_qty?: number;
  to_dispatch_qty?: number;
  dispatch_state?: "OPEN" | "PARTIAL" | "CLOSED" | "REJECTED" | string;
  status: string;
  delivery_date?: string | null;
  commitment_date?: string | null;
  revised_commitment_date?: string | null;
  effective_commitment_date?: string | null;
  commitment_date_revision_count?: number;
  commitment_date_last_revised_at?: string | null;
  commitment_date_revision_reason?: string | null;
  created_at: string;
  po_date?: string | null;
  oar_date?: string | null;
  classification?: string | null;
  work_orders: OARWorkOrderSummary[];
}

export interface OARGenealogyResponse extends OARListItem {}

export async function getOarList(params?: {
  search?: string;
  status_filter?: string;
  customer_code?: string;
  classification?: string;
  limit?: number;
  offset?: number;
}): Promise<OARListItem[]> {
  const { data } = await api.get("/api/v1/operations/oars", { params });
  return data;
}

export async function exportOarsExcel(classification?: string): Promise<void> {
  const query = classification ? `?classification=${encodeURIComponent(classification)}` : "";
  const dateStr = new Date().toISOString().slice(0, 10);
  await downloadFile(`/api/v1/operations/oars/export/excel${query}`, `VSPL_Open_OAR_and_WO_Dump_${dateStr}.xlsx`);
}

export async function getOarGenealogy(oarNumber: string): Promise<OARGenealogyResponse> {
  const { data } = await api.get(`/api/v1/operations/oars/${encodeURIComponent(oarNumber)}/genealogy`);
  return data;
}

export async function updateOAR(
  oarNumber: string,
  payload: {
    oar_qty?: number;
    commitment_date?: string | null;
    revised_commitment_date?: string | null;
    revision_reason?: string | null;
    delivery_date?: string | null;
    customer_part_number?: string | null;
    status?: string;
    remarks?: string;
    order_type?: string;
  }
): Promise<OARListItem> {
  const { data } = await api.patch(`/api/v1/operations/oars/${encodeURIComponent(oarNumber)}`, payload);
  return data;
}

export async function deleteOAR(oarNumber: string): Promise<{ success: boolean; message: string }> {
  const { data } = await api.delete(`/api/v1/operations/oars/${encodeURIComponent(oarNumber)}`);
  return data;
}

export async function deleteWorkOrder(
  woIdentifier: string,
  forceUnstartedRelease: boolean = true,
  purgeHistory: boolean = false
): Promise<{ success: boolean; wo_number: string; oar_number?: string | null; freed_qty: number; message: string }> {
  const { data } = await api.delete(`/api/v1/work-orders/${encodeURIComponent(woIdentifier)}`, {
    params: { ...(forceUnstartedRelease ? { force_unstarted_release: true } : {}), ...(purgeHistory ? { purge_history: true } : {}) },
  });
  return data;
}

export async function releaseWorkOrder(payload: {
  wo_number: string;
  physical_wo_qty: number;
  route_stages: string[];
  casting_process?: string;
  heat_number?: string;
  remarks?: string;
  // Setup planning (only when switched on): the setup this work order is planned in.
  setup_number?: string;
  new_setup_date?: string;
  heat_numbers?: string[];
}) {
  const { data } = await api.post("/api/v1/operations/wo-release", payload);
  return data;
}


export async function createConversion(payload: {
  conversion_wo_number: string;
  source_wo_number: string;
  destination_oar_number: string;
  dest_part_number?: string;
  quantity: number;
  entry_stage: string;
  reason: string;
}) {
  const { data } = await api.post("/api/v1/operations/conversion", payload);
  return data;
}

export async function getNCRecords() {
  const { data } = await api.get("/api/v1/operations/nc");
  return data;
}

export async function createNCRecord(payload: {
  wo_number: string;
  stage: string;
  defect_code: string;
  qty: number;
  root_cause?: string;
  disposition?: string;
  responsibility?: string;
  remarks?: string;
}) {
  const { data } = await api.post("/api/v1/operations/nc", payload);
  return data;
}

export async function updateNCRecord(payload: {
  nc_number: string;
  status: string;
  root_cause?: string;
  disposition?: string;
  remarks?: string;
}) {
  const { data } = await api.put("/api/v1/operations/nc", payload);
  return data;
}

// Rejection Tracking
export async function getRejections(params?: {
  search?: string;
  wo_number?: string;
  oar_number?: string;
  part_number?: string;
  customer_code?: string;
  stage?: string;
  source_type?: string;
  status?: string;
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}) {
  const { data } = await api.get("/api/v1/rejection", { params });
  return data;
}

export async function getRejectionSummary() {
  const { data } = await api.get("/api/v1/rejection/summary");
  return data;
}

export async function getRejectionDetail(ncNumber: string) {
  const { data } = await api.get(`/api/v1/rejection/${encodeURIComponent(ncNumber)}`);
  return data;
}

export async function createExcessOrNonMoving(payload: {
  wo_number: string;
  stage?: string;
  source_type: "EXCESS_PRODUCTION" | "NON_MOVING";
  qty: number;
  reason: string;
  remarks?: string;
}) {
  const { data } = await api.post("/api/v1/rejection/excess-non-moving", payload);
  return data;
}

export async function createDisposition(payload: {
  nc_number: string;
  action: "CONVERT_PART" | "SAME_PART" | "CWO" | "SCRAP" | "DEVIATION_ACCEPT";
  quantity: number;
  destination_oar_number?: string;
  entry_stage?: string;
  conversion_wo_number?: string;
  destination_customer_code?: string;
  reason: string;
  remarks?: string;
}) {
  const { data } = await api.post("/api/v1/rejection/disposition", payload);
  return data;
}

export async function createMeltingEntry(payload: {
  disposition_id: string;
  melting_destination?: string;
  remarks?: string;
}) {
  const { data } = await api.post("/api/v1/rejection/melting-entry", payload);
  return data;
}

export async function getCWODetail(woNumber: string) {
  const { data } = await api.get(`/api/v1/rejection/cwo/${encodeURIComponent(woNumber)}`);
  return data;
}

// Conversion Part Mapping (authoritative Source Part -> Destination Part master)
export async function getConversionMappings(params?: { source_part_number?: string; active_only?: boolean }) {
  const { data } = await api.get("/api/v1/conversion-mapping", { params });
  return data;
}

export async function createConversionMapping(payload: {
  source_part_number: string;
  destination_part_number: string;
  conversion_type: "PART_TO_PART" | "SAME_PART";
  conversion_factor?: number;
  is_active?: boolean;
}) {
  const { data } = await api.post("/api/v1/conversion-mapping", payload);
  return data;
}

export async function updateConversionMapping(payload: {
  id: string;
  is_active?: boolean;
  conversion_factor?: number;
}) {
  const { data } = await api.put("/api/v1/conversion-mapping", payload);
  return data;
}

// Analytics & Mathematical KPIs & Machine Learning
export async function getPlantKPIs() {
  const { data } = await api.get("/api/v1/analytics/kpis/plant");
  return data;
}

export async function getWorkOrderKPIs(woIdentifier: string) {
  const { data } = await api.get(`/api/v1/analytics/kpis/work-order/${encodeURIComponent(woIdentifier)}`);
  return data;
}

export async function predictDelay(woNumber: string) {
  const { data } = await api.post("/api/v1/analytics/predictions/delay", { wo_number: woNumber });
  return data;
}

export async function predictRejection(payload: {
  wo_number: string;
  target_stage?: string;
  machine_id?: string;
  quantity?: number;
}) {
  const { data } = await api.post("/api/v1/analytics/predictions/rejection", payload);
  return data;
}

export async function getBottlenecks() {
  const { data } = await api.get("/api/v1/analytics/predictions/bottlenecks");
  return data;
}

export async function getProductionForecast(days: number = 7) {
  const { data } = await api.get("/api/v1/analytics/forecasts/production", { params: { days } });
  return data;
}

export async function getAnomalies() {
  const { data } = await api.get("/api/v1/analytics/anomalies");
  return data;
}

export async function getModelGovernance() {
  const { data } = await api.get("/api/v1/analytics/models/governance");
  return data;
}

export async function submitPredictionFeedback(payload: {
  wo_number: string;
  model_name: string;
  predicted_outcome: any;
  actual_outcome: any;
  notes?: string;
}) {
  const { data } = await api.post("/api/v1/analytics/feedback", payload);
  return data;
}

// AI Assistant
export async function queryAIAssistant(query: string) {
  const { data } = await api.post("/api/v1/ai/query", { query });
  return data;
}

export async function getAIInsights() {
  const { data } = await api.get("/api/v1/ai/insights");
  return data;
}

// Admin / Entities
export async function getCustomers() {
  const { data } = await api.get("/api/v1/admin/customers");
  return data;
}

export interface AdminPart {
  id: string;
  part_number: string;
  grade?: string | null;
  description?: string | null;
  customer_part_number?: string | null;
  customer_name?: string | null;
  customer_code?: string | null;
}

export async function getParts(customerCode?: string): Promise<AdminPart[]> {
  const { data } = await api.get("/api/v1/admin/parts", {
    params: customerCode ? { customer_code: customerCode } : undefined,
  });
  return data;
}

export async function getMachines() {
  const { data } = await api.get("/api/v1/admin/machines");
  return data;
}

export async function getAuditLogs() {
  const { data } = await api.get("/api/v1/admin/audit-logs");
  return data;
}

// OMS Engine Cycles
export async function runOMSCycle(formData: FormData) {
  const { data } = await api.post("/api/v1/oms/run-cycle", formData, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return data;
}

export async function getLatestMaster() {
  const { data } = await api.get("/api/v1/oms/latest-master");
  return data;
}

// Report / file downloads. A plain `<a href download>` never sends the
// Authorization header this API requires (there is no cookie-based auth), so every
// protected download must go through this authenticated blob fetch instead.
export async function downloadFile(url: string, filename: string): Promise<void> {
  const { data } = await api.get(url, { responseType: "blob" });
  const blobUrl = window.URL.createObjectURL(data as Blob);
  const link = document.createElement("a");
  link.href = blobUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(blobUrl);
}

// --- Customer Part Cross-Reference Master & Lookup ---

export interface PartLookupResponse {
  customer_code: string;
  customer_name?: string | null;
  customer_part_no: string;
  part_id?: string | null;
  part_number?: string | null;
  grade?: string | null;
  description?: string | null;
  is_matched: boolean;
  match_type: "cross_reference" | "direct_internal" | "ambiguous" | "none";
  candidate_parts: string[];
  message?: string | null;
}

export interface CustomerPartCrossReferenceOut {
  id: string;
  customer_id: string;
  customer_code: string;
  customer_name: string;
  customer_part_no: string;
  part_id: string;
  internal_part_code: string;
  part_description?: string | null;
  part_grade?: string | null;
  source?: string | null;
  is_active: boolean;
  created_at?: string | null;
  updated_at?: string | null;
  created_by_name?: string | null;
}

export interface CustomerPartCrossReferenceCreate {
  customer_id?: string;
  customer_code?: string;
  customer_part_no: string;
  part_id?: string;
  internal_part_code?: string;
  source?: string;
  is_active?: boolean;
}

export interface CustomerPartCrossReferenceUpdate {
  part_id?: string;
  internal_part_code?: string;
  source?: string;
  is_active?: boolean;
}

export interface CustomerPartCrossReferenceListResponse {
  items: CustomerPartCrossReferenceOut[];
  total: number;
  limit: number;
  offset: number;
}

export async function lookupCustomerPart(
  customerCode: string,
  customerPartNo: string
): Promise<PartLookupResponse> {
  const { data } = await api.get("/api/v1/masters/part-cross-references/lookup", {
    params: { customer_code: customerCode, customer_part_no: customerPartNo },
  });
  return data;
}

export async function getPartCrossReferences(params?: {
  customer_code?: string;
  part_number?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<CustomerPartCrossReferenceListResponse> {
  const { data } = await api.get("/api/v1/masters/part-cross-references", {
    params,
  });
  if (Array.isArray(data)) {
    return {
      items: data,
      total: data.length,
      limit: params?.limit || data.length,
      offset: params?.offset || 0,
    };
  }
  return data;
}

export async function createPartCrossReference(
  payload: CustomerPartCrossReferenceCreate
): Promise<CustomerPartCrossReferenceOut> {
  const { data } = await api.post("/api/v1/masters/part-cross-references", payload);
  return data;
}

export async function updatePartCrossReference(
  id: string,
  payload: CustomerPartCrossReferenceUpdate
): Promise<CustomerPartCrossReferenceOut> {
  const { data } = await api.put(`/api/v1/masters/part-cross-references/${id}`, payload);
  return data;
}

// --- Authoritative Internal Part Master ---

export interface MasterPart {
  id: string;
  part_number: string;
  customer_id: string;
  customer_code: string;
  customer_name: string;
  customer_part_number: string;
  status: string;
  description?: string | null;
  created_at?: string | null;
}

export interface MasterPartKPIs {
  total_parts: number;
  active_parts: number;
  total_customers: number;
  new_parts_this_month: number;
}

export interface MasterPartListResponse {
  items: MasterPart[];
  total: number;
  page: number;
  limit: number;
}

export async function getMasterParts(params?: {
  customer_code?: string;
  status?: string;
  search?: string;
  page?: number;
  limit?: number;
}): Promise<MasterPartListResponse> {
  const { data } = await api.get("/api/v1/masters/parts", { params });
  return data;
}

export async function getMasterPartKPIs(): Promise<MasterPartKPIs> {
  const { data } = await api.get("/api/v1/masters/parts/kpis");
  return data;
}

export async function getMasterPart(partId: string): Promise<MasterPart> {
  const { data } = await api.get(`/api/v1/masters/parts/${encodeURIComponent(partId)}`);
  return data;
}

export async function createMasterPart(payload: {
  customer_code: string;
  customer_part_number: string;
  status?: string;
  description?: string;
}): Promise<MasterPart> {
  const { data } = await api.post("/api/v1/masters/parts", payload);
  return data;
}

export async function updateMasterPart(
  partId: string,
  payload: {
    part_number?: string;
    customer_part_number?: string;
    status?: string;
    description?: string;
  }
): Promise<MasterPart> {
  const { data } = await api.put(`/api/v1/masters/parts/${encodeURIComponent(partId)}`, payload);
  return data;
}

// ==========================================
// Material Review Board (MRB)
// ==========================================

export interface MRBReviewItem {
  id: string;
  mrb_number: string;
  production_update_id?: string | null;
  movement_id?: string | null;
  work_order_id: string;
  wo_number: string;
  part_number?: string | null;
  part_name?: string | null;
  customer_name?: string | null;
  stage: string;
  machine_id?: string | null;
  operator_name?: string | null;
  shift?: string | null;
  heat_number?: string | null;

  reported_ok_qty: number;
  reported_reject_qty: number;
  reported_defect_code?: string | null;
  floor_remarks?: string | null;

  verified_ok_qty?: number | null;
  verified_reject_qty?: number | null;
  verified_defect_code?: string | null;

  status: "PENDING" | "APPROVED" | "ADJUSTED" | "REJECTED";
  disposition?: string | null;

  reviewed_by_id?: string | null;
  reviewed_by_name?: string | null;
  reviewed_at?: string | null;
  review_notes?: string | null;
  created_at: string;
  updated_at?: string | null;
}

export interface MRBListResponse {
  total_count: number;
  pending_count: number;
  approved_count: number;
  adjusted_count: number;
  rejected_count: number;
  items: MRBReviewItem[];
}

export interface MRBReviewDecisionRequest {
  action: "APPROVE" | "ADJUST" | "REJECT";
  verified_ok_qty?: number;
  verified_reject_qty?: number;
  verified_defect_code?: string;
  disposition?: string;
  review_notes?: string;
}

export interface MRBDecisionResponse {
  success: boolean;
  message: string;
  item: MRBReviewItem;
}

export async function getMRBReviews(params?: {
  status?: string;
  stage?: string;
  wo_number?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<MRBListResponse> {
  const { data } = await api.get("/api/v1/mrb/reviews", { params });
  return data;
}

export async function getMRBReview(reviewId: string): Promise<MRBReviewItem> {
  const { data } = await api.get(`/api/v1/mrb/reviews/${encodeURIComponent(reviewId)}`);
  return data;
}

export async function submitMRBDecision(
  reviewId: string,
  payload: MRBReviewDecisionRequest
): Promise<MRBDecisionResponse> {
  const { data } = await api.post(`/api/v1/mrb/reviews/${encodeURIComponent(reviewId)}/decision`, payload);
  return data;
}

export async function approveMRBReview(
  reviewId: string,
  payload?: { disposition?: string; review_notes?: string }
): Promise<MRBDecisionResponse> {
  const { data } = await api.post(`/api/v1/mrb/reviews/${encodeURIComponent(reviewId)}/approve`, {
    action: "APPROVE",
    ...payload,
  });
  return data;
}

export async function adjustMRBReview(
  reviewId: string,
  payload: {
    verified_ok_qty: number;
    verified_reject_qty: number;
    verified_defect_code?: string;
    disposition?: string;
    review_notes?: string;
  }
): Promise<MRBDecisionResponse> {
  const { data } = await api.post(`/api/v1/mrb/reviews/${encodeURIComponent(reviewId)}/adjust`, {
    action: "ADJUST",
    ...payload,
  });
  return data;
}

// ============================================================================
// Vendor / Subcontractor Tracking & Inward Reception
// ============================================================================

export interface VendorDispatchItem {
  id: string;
  work_order_id?: string;
  wo_number: string;
  oar_number: string;
  customer_name: string;
  part_number: string;
  part_name: string;
  dispatch_stage: string;
  vendor_name: string;
  dc_number: string;
  dispatched_qty: number;
  received_qty: number;
  scrap_qty: number;
  pending_qty: number;
  status: "AT_VENDOR" | "PARTIALLY_RECEIVED" | "RECEIVED" | "CANCELLED";
  target_return_stage?: string;
  received_stage?: string | null;
  dispatched_at: string;
  received_at?: string;
  inward_dc_number?: string;
  remarks?: string;
  days_at_vendor: number;
  gate_planned_end?: string | null;
  source_state?: "UNPROCESSED" | "COMPLETED" | null;
  origin?: string | null;
  process_name?: string | null;
  done_qty?: number;
  cancelled_at?: string | null;
  cancel_reason?: string | null;
  dc_linked?: boolean;   // the trip belongs to a live DC Software dispatch: cancelling it also deletes the DC
}

export interface VendorTripResult {
  success: boolean;
  message: string;
  trip_id: string;
  wo_number: string;
  stage: string;
  source_state?: string | null;
  status: string;
  at_vendor_qty: number;
  gate_unprocessed_qty: number;
  gate_completed_qty: number;
}

export async function getVendorConfig(): Promise<{ trips_enabled: boolean; dc_link_enabled?: boolean }> {
  const { data } = await api.get("/api/v1/vendor/config");
  return data;
}

export async function getVendorGateState(wo_number: string, stage: string): Promise<{
  wo_number: string;
  stage: string;
  unprocessed_qty: number;
  completed_qty: number;
  at_vendor_from_unprocessed_qty: number;
  at_vendor_from_completed_qty: number;
  trips_enabled: boolean;
}> {
  const { data } = await api.get("/api/v1/vendor/gate-state", { params: { wo_number, stage } });
  return data;
}

export async function createVendorTrip(payload: {
  wo_number: string;
  stage: string;
  quantity: number;
  source_state?: "UNPROCESSED" | "COMPLETED";
  vendor_name: string;
  dc_number: string;
  process_name?: string;
  remarks?: string;
}): Promise<VendorTripResult> {
  const { data } = await api.post("/api/v1/vendor/trips", payload);
  return data;
}

export async function recordVendorTripReturn(tripId: string, payload: {
  good_qty: number;
  scrap_qty?: number;
  destination_stage?: string;
  inward_dc?: string;
  remarks?: string;
}): Promise<VendorTripResult> {
  const { data } = await api.post(`/api/v1/vendor/trips/${encodeURIComponent(tripId)}/returns`, payload);
  return data;
}

export async function cancelVendorTrip(tripId: string, reason: string): Promise<VendorTripResult> {
  const { data } = await api.post(`/api/v1/vendor/trips/${encodeURIComponent(tripId)}/cancel`, { reason });
  return data;
}

export interface VendorSummary {
  active_dispatches_count: number;
  completed_dispatches_count: number;
  total_pieces_at_vendor: number;
  total_pieces_received: number;
  active_vendor_count: number;
}

export async function getVendorDispatches(params?: {
  status?: string;
  search?: string;
  limit?: number;
  offset?: number;
}): Promise<VendorDispatchItem[]> {
  const { data } = await api.get("/api/v1/vendor/dispatches", { params });
  return data;
}

export async function getVendorSummary(): Promise<VendorSummary> {
  const { data } = await api.get("/api/v1/vendor/summary");
  return data;
}

export async function receiveVendorDispatch(payload: {
  dispatch_id: string;
  received_qty: number;
  scrap_qty?: number;
  destination_stage?: string;
  inward_dc?: string;
  remarks?: string;
}): Promise<{
  success: boolean;
  message: string;
  dispatch_id: string;
  wo_number: string;
  received_qty: number;
  scrap_qty: number;
  status: string;
  current_stage: string;
}> {
  const { data } = await api.post("/api/v1/vendor/receive", payload);
  return data;
}

// ============================================================================
// BSR Finished Goods Buffer Stock
// ============================================================================

export interface BSRStockLot {
  id: string;
  source_wo_number: string;
  heat_number?: string;
  available_qty: number;
  allocated_qty: number;
  created_at: string;
}

export interface BSRStockSummary {
  part_id: string;
  part_number: string;
  part_description?: string;
  total_available: number;
  total_allocated: number;
  lots: BSRStockLot[];
}

export async function getBSRStockForPart(partId: string): Promise<BSRStockSummary> {
  const { data } = await api.get(`/api/v1/bsr-stock/part/${encodeURIComponent(partId)}`);
  return data;
}

export async function listBSRStock(): Promise<BSRStockSummary[]> {
  const { data } = await api.get('/api/v1/bsr-stock');
  return data;
}

export async function allocateBSRStock(payload: {
  oar_id: string;
  quantity: number;
}): Promise<{
  success: boolean;
  oar_number: string;
  allocated_from_stock: number;
  total_fulfilled_from_stock: number;
  remaining_to_plan: number;
  message: string;
}> {
  const { data } = await api.post('/api/v1/bsr-stock/allocate', payload);
  return data;
}

// ============================================================================
// Sales-Ops Daily Meeting Report (Plan vs Actual)
// ============================================================================

export interface SalesOpsDailyItem {
  wo_id: string;
  wo_number: string;
  customer_name: string;
  customer_code: string;
  customer_po: string;
  part_id: string;
  part_number: string; // Internal Part ID (e.g. PMC225)
  customer_part_number?: string | null;
  part_name?: string | null;
  grade?: string | null;
  oar_number?: string | null;
  commitment_date?: string | null;
  revised_commitment_date?: string | null;
  effective_commitment_date?: string | null;
  commitment_date_revision_count: number;
  delivery_date?: string | null;
  date_status: "OVERDUE" | "TODAY" | "TOMORROW" | "THIS_WEEK" | "FUTURE" | "UNDATED";
  planned_qty: number;
  bsr_actual_qty: number;
  dispatched_qty: number;
  total_fulfilled_qty: number;
  gap_qty: number;
  part_bsr_stock: number;
  current_stage: string;
  is_at_vendor: boolean;
  vendor_name?: string | null;
  vendor_dc?: string | null;
  vendor_qty?: number | null;
  vendor_stage?: string | null;
  stage_wip: Record<string, number>;
  unit_price: number;
  price_source: string;
  planned_value: number;
  fulfilled_value: number;
  gap_value: number;
  fulfillment_status: "READY_IN_BSR" | "DISPATCHED" | "WIP_IN_HOUSE" | "AT_VENDOR" | "OVERDUE_DEFICIT";
  wo_status: string;
  heat_number?: string | null;
}

export interface SalesOpsSummary {
  total_orders: number;
  total_planned_qty: number;
  total_bsr_actual_qty: number;
  total_dispatched_qty: number;
  total_fulfilled_qty: number;
  total_gap_qty: number;
  fulfillment_rate: number;
  total_planned_value: number;
  total_fulfilled_value: number;
  total_gap_value: number;
  overdue_orders_count: number;
  overdue_gap_value: number;
  today_orders_count: number;
  today_gap_value: number;
  at_vendor_count: number;
}

export interface SalesOpsStageRow {
  stage: string;
  label: string;
  wo_count: number;
  pieces: number;
}

export interface SalesOpsDailyReportResponse {
  target_date?: string | null;
  filter_preset: string;
  summary: SalesOpsSummary;
  stage_summary?: SalesOpsStageRow[];
  completed_wo_count?: number;
  items: SalesOpsDailyItem[];
}

export async function getSalesOpsDailyReport(params?: {
  target_date?: string;
  from_date?: string;
  to_date?: string;
  preset?: string;
  status_filter?: string;
  search?: string;
  sort_by?: string;
}): Promise<SalesOpsDailyReportResponse> {
  const { data } = await api.get('/api/v1/reports/sales-ops-daily', { params });
  return data;
}

export function getSalesOpsCsvExportUrl(params?: {
  target_date?: string;
  from_date?: string;
  to_date?: string;
  preset?: string;
  status_filter?: string;
  search?: string;
  sort_by?: string;
}): string {
  const q = new URLSearchParams();
  if (params?.target_date) q.set('target_date', params.target_date);
  if (params?.from_date) q.set('from_date', params.from_date);
  if (params?.to_date) q.set('to_date', params.to_date);
  if (params?.preset) q.set('preset', params.preset);
  if (params?.status_filter) q.set('status_filter', params.status_filter);
  if (params?.search) q.set('search', params.search);
  if (params?.sort_by) q.set('sort_by', params.sort_by);
  return `/api/v1/reports/export/sales-ops-csv?${q.toString()}`;
}

// --- Daily rejection value report (Accounts; Admin + Accounts only) ---
export interface RejectionValueItem {
  day: string; mrb_number: string; work_order_number?: string | null; customer?: string | null;
  part_number?: string | null; part_name?: string | null; defect_code?: string | null; defect_name?: string | null;
  stage?: string | null; pieces: number; unit_price?: number | null; price_source: string; value: number;
  reviewed_by?: string | null;
}
export interface RejectionValueDay { day: string; tickets: number; pieces: number; value: number; unpriced_pieces: number; }
export interface RejectionValueDefect { defect_code?: string | null; defect_name?: string | null; pieces: number; value: number; }
export interface RejectionValueReportResponse {
  from_date: string; to_date: string; total_tickets: number; total_pieces: number; total_value: number;
  unpriced_pieces: number; daily: RejectionValueDay[]; by_defect: RejectionValueDefect[]; items: RejectionValueItem[];
}
export async function getRejectionValueReport(params?: { from_date?: string; to_date?: string }): Promise<RejectionValueReportResponse> {
  const { data } = await api.get('/api/v1/reports/rejections-daily', { params });
  return data;
}
export function getRejectionValueCsvUrl(params?: { from_date?: string; to_date?: string }): string {
  const q = new URLSearchParams();
  if (params?.from_date) q.set('from_date', params.from_date);
  if (params?.to_date) q.set('to_date', params.to_date);
  return `/api/v1/reports/export/rejections-csv?${q.toString()}`;
}
export function getRejectionValueXlsxUrl(params?: { from_date?: string; to_date?: string }): string {
  return getRejectionValueCsvUrl(params).replace('rejections-csv', 'rejections-xlsx');
}

// --- Ported from main: work queue, stage plan dates, lead times, legacy roles ---
// --- Phase 2: work queue, WO edit, subcontracting, accounts ---

export interface QueueItem {
  wo_number: string;
  oar_number?: string | null;
  customer_name?: string | null;
  part_number?: string | null;
  part_name?: string | null;
  qty_at_stage: number;
  inproc_qty: number;
  onhand_qty: number;
  current_stage: string;
  status: string;
  delivery_date?: string | null;
  planned_start?: string | null;
  planned_end?: string | null;
  plan_source: "planned" | "estimated" | "none";
  days_to_due?: number | null;
  bucket: "overdue" | "today" | "next" | "later" | "no_date";
  delivery_risk?: string | null;
  // Setup planning (present only when switched on)
  setup_number?: string | null;
  heat_numbers?: string[];
  commitment_date?: string | null;
  plan_status?: PlanStatus;
  plan_text?: string;
}

export interface StageQueue {
  stage: string;
  today: string;
  days: number;
  counts: Record<string, { wos: number; qty: number }>;
  items: QueueItem[];
}

export async function getWorkQueue(stage: string, days = 2): Promise<StageQueue> {
  const { data } = await api.get("/api/v1/work-orders/queue", { params: { stage, days } });
  return data;
}

export async function updateStagePlan(
  woNumber: string,
  stages: { stage: string; planned_start?: string | null; planned_end?: string | null }[],
  reason: string
): Promise<{ wo_number: string; changes: string[]; stage_plans: Record<string, { planned_start: string | null; planned_end: string | null }> }> {
  const { data } = await api.patch(`/api/v1/work-orders/${encodeURIComponent(woNumber)}/stage-plan`, { stages, reason });
  return data;
}

export interface LeadTimeRow {
  stage: string;
  days: number;
  default_days?: number | null;
  customised: boolean;
}

export async function getLeadTimes(): Promise<{ stages: LeadTimeRow[] }> {
  const { data } = await api.get("/api/v1/planning/lead-times");
  return data;
}

export async function updateLeadTimes(days: Record<string, number>): Promise<{ stages: LeadTimeRow[] }> {
  const { data } = await api.put("/api/v1/planning/lead-times", { days });
  return data;
}

export interface LegacyRoleItem {
  id: string;
  full_name: string;
  email: string;
  department?: string | null;
  current_role: string;
  new_role: string | null;
}

export async function getLegacyRolePlan(): Promise<{ convertible: LegacyRoleItem[]; needs_admin: LegacyRoleItem[] }> {
  const { data } = await api.get("/api/v1/users/legacy-roles");
  return data;
}

export async function convertLegacyRoles(): Promise<{
  converted: { email: string; from: string; to: string }[];
  needs_admin: LegacyRoleItem[];
}> {
  const { data } = await api.post("/api/v1/users/convert-legacy-roles");
  return data;
}


// --- Activity log (who did what) ---
export interface ActivityItem {
  id: string;
  at: string | null;
  user_name: string;
  user_email?: string | null;
  user_role?: string | null;
  action: string;
  area?: string | null;
  path: string;
  target?: string | null;
  details?: string | null;
  outcome?: string | null;
  status_code?: number | null;
}

export async function getActivityLog(params: {
  search?: string;
  action?: string;
  outcome?: string;
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}): Promise<{ total: number; items: ActivityItem[] }> {
  const { data } = await api.get("/api/v1/activity-log", { params });
  return data;
}

export interface WOEditResult {
  wo_number: string;
  physical_wo_qty: number;
  route_stages: string[];
  stage_plans: Record<string, { planned_start: string | null; planned_end: string | null }>;
  changes: string[];
  message: string;
}

export async function editWorkOrder(
  woNumber: string,
  payload: {
    physical_wo_qty?: number;
    route_stages?: string[];
    stage_plan?: { stage: string; planned_start?: string | null; planned_end?: string | null }[];
    reason: string;
  }
): Promise<WOEditResult> {
  const { data } = await api.patch(`/api/v1/operations/work-orders/${encodeURIComponent(woNumber)}`, payload);
  return data;
}

export interface SubcontractDC {
  dc_number: string;
  wo_number: string;
  part_number?: string | null;
  vendor_name?: string | null;
  status: string;
  quantity_sent?: number | null;
  quantity_returned?: number | null;
  unit?: string | null;
  sent_at?: string | null;
  expected_return_date?: string | null;
  days_to_return?: number | null;
}

export interface SubcontractSummary {
  today: string;
  days: number;
  ready_to_send: {
    wo_number: string;
    customer_name?: string | null;
    part_number?: string | null;
    qty_at_sp: number;
    delivery_date?: string | null;
    already_on_dc: boolean;
  }[];
  dc_available: boolean;
  dc_message?: string | null;
  at_vendor: SubcontractDC[];
  due_back: { overdue: SubcontractDC[]; today: SubcontractDC[]; next: SubcontractDC[] };
}

export async function getSubcontractSummary(days = 2): Promise<SubcontractSummary> {
  const { data } = await api.get("/api/v1/subcontract/summary", { params: { days } });
  return data;
}

export interface InvoiceSummary {
  invoice_number: string;
  customer_name?: string | null;
  customer_pos: string[];
  wo_numbers: string[];
  dispatched_qty: number;
  first_dispatch_date?: string | null;
  amount?: number | null;
  paid: number;
  outstanding?: number | null;
  status: "NOT_VALUED" | "UNPAID" | "PARTIAL" | "PAID";
  days_since_dispatch?: number | null;
}

export async function getInvoices(statusFilter?: string): Promise<InvoiceSummary[]> {
  const { data } = await api.get("/api/v1/accounts/invoices", {
    params: statusFilter ? { status_filter: statusFilter } : undefined,
  });
  return data;
}

export async function setInvoiceAmount(invoiceNumber: string, amount: string): Promise<InvoiceSummary> {
  const { data } = await api.put(`/api/v1/accounts/invoices/${encodeURIComponent(invoiceNumber)}`, { amount });
  return data;
}

export async function recordPayment(payload: {
  invoice_number: string;
  amount: string;
  received_date: string;
  mode?: string;
  reference?: string;
  remarks?: string;
}) {
  const { data } = await api.post("/api/v1/accounts/payments", payload);
  return data;
}

export interface POCycleRow {
  oar_number?: string | null;
  customer_code?: string | null;
  customer_name?: string | null;
  customer_po: string;
  part_number?: string | null;
  po_qty: number;
  delivery_date?: string | null;
  wo_count: number;
  released_qty: number;
  in_bsr_qty: number;
  dispatched_qty: number;
  pending_qty: number;
  invoices: string[];
  invoiced_amount?: number | null;
  paid_amount: number;
  outstanding_amount?: number | null;
  stage: "IN_PRODUCTION" | "READY_IN_BSR" | "PART_DISPATCHED" | "DISPATCHED";
  collection_status: "NOT_INVOICED" | "NOT_VALUED" | "UNPAID" | "PARTIAL" | "PAID";
}

export async function getPOCycle(search?: string): Promise<POCycleRow[]> {
  const { data } = await api.get("/api/v1/accounts/po-cycle", { params: search ? { search } : undefined });
  return data;
}


// ---------------------------------------------------------------------------------------------
// Setup planning and scheduling (docs/setup-planning-architecture.md)
// ---------------------------------------------------------------------------------------------
export type PlanStatus = "DELAYED" | "AT_RISK" | "NO_PLAN" | "ON_TRACK" | "COMPLETE";
export type GateState = "DONE" | "IN_PROGRESS" | "NOT_STARTED";
export type GateFlag = "LATE" | "DUE_TODAY" | "DUE_SOON" | "START_MISSED" | null;

export interface PlanGate {
  stage: string;
  sequence: number;
  planned_start: string | null;
  planned_end: string | null;
  state: GateState;
  flag: GateFlag;
  days_late: number;
  days_to_end: number | null;
  plan_source?: string | null;
}

export interface PlanWorkOrder {
  wo_number: string;
  is_split?: boolean;
  total_qty?: number;
  split_note?: string | null;
  primary_setup?: string | null;
  oar_number?: string | null;
  customer_po?: string | null;
  customer_name?: string | null;
  part_number?: string | null;
  part_name?: string | null;
  qty: number;
  wo_status: string;
  current_stage?: string | null;
  setup_number: string | null;
  heat_numbers: string[];
  plan_version: number;
  commitment_date: string | null;
  days_to_commitment: number | null;
  plan_status: PlanStatus;
  plan_text: string;
  late_gate: string | null;
  late_days: number;
  missing_dates: string[];
  gates: PlanGate[];
}

export interface SetupRollup {
  wo_count: number;
  total_qty: number;
  heat_count: number;
  earliest_commitment: string | null;
  delayed: number;
  at_risk: number;
  no_plan: number;
  on_track: number;
  complete: number;
  gates_total: number;
  gates_dated: number;
}

export interface SetupSummary extends SetupRollup {
  setup_number: string;
  setup_date: string | null;
  status: "OPEN" | "CLOSED";
  remarks: string | null;
  created_by: string | null;
  created_at: string | null;
}

export interface SetupDetail {
  setup: {
    setup_number: string;
    setup_date: string | null;
    status: "OPEN" | "CLOSED";
    remarks: string | null;
    created_by: string | null;
    created_at: string | null;
  };
  rollup: SetupRollup;
  gate_columns: string[];
  work_orders: PlanWorkOrder[];
  finished_work_orders: number;
}

export interface PlanImportRowOut {
  row_no: number | null;
  wo_number: string | null;
  stage: string | null;
  old_start: string | null;
  old_end: string | null;
  new_start: string | null;
  new_end: string | null;
  old_text: string | null;
  new_text: string | null;
  result: "OK" | "WARNING" | "ERROR" | "UNCHANGED";
  message: string | null;
  applied: boolean;
}

export interface PlanImportOut {
  id: string;
  setup_number: string;
  file_name: string;
  status: "REVIEW" | "APPLIED" | "DISCARDED" | "UNDONE";
  uploaded_by: string | null;
  uploaded_at: string | null;
  applied_at: string | null;
  counts: { total_wos: number; ready: number; warning: number; error: number; unchanged: number; applied: number; skipped: number };
  notes: string[];
  rows: PlanImportRowOut[];
  skipped?: { wo_number: string; message: string }[];
  restored?: number;
}

export interface PlanInfo {
  enabled: boolean;
  wo_number?: string;
  setup_number?: string | null;
  heat_numbers?: string[];
  commitment_date?: string | null;
  days_to_commitment?: number | null;
  plan_status?: PlanStatus;
  plan_text?: string;
  this_gate?: PlanGate | null;
  next_gate?: PlanGate | null;
  gates?: PlanGate[];
}

/** Turns an API error (detail may be a string, or {message, issues}) into text. */
export function planningErrorText(err: any, fallback = "Something went wrong."): string {
  const d = err?.response?.data?.detail;
  if (!d) return err?.message || fallback;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x: any) => x?.msg || JSON.stringify(x)).join(", ");
  if (typeof d === "object") {
    const issues = Array.isArray(d.issues) ? d.issues.filter((i: any) => i.level === "ERROR").map((i: any) => i.message) : [];
    return [d.message, ...issues].filter(Boolean).join(" ") || JSON.stringify(d);
  }
  return fallback;
}

export async function getPlanningConfig(): Promise<{ setup_planning_enabled: boolean; at_risk_days: number }> {
  const { data } = await api.get("/api/v1/planning/config");
  return data;
}

export async function getPlanInfo(woNumber: string, stage?: string): Promise<PlanInfo> {
  const { data } = await api.get(`/api/v1/planning/wo/${encodeURIComponent(woNumber)}/plan-info`, {
    params: stage ? { stage } : undefined,
  });
  return data;
}

export async function listSetups(status?: "OPEN" | "CLOSED"): Promise<SetupSummary[]> {
  const { data } = await api.get("/api/v1/planning/setups", { params: status ? { status } : undefined });
  return data;
}

export async function createSetup(payload: { setup_number: string; setup_date?: string | null; remarks?: string }): Promise<SetupDetail> {
  const { data } = await api.post("/api/v1/planning/setups", payload);
  return data;
}

export async function getSetupDetail(setupNumber: string): Promise<SetupDetail> {
  const { data } = await api.get(`/api/v1/planning/setups/${encodeURIComponent(setupNumber)}`);
  return data;
}

export async function updateSetup(
  setupNumber: string,
  payload: { setup_date?: string | null; remarks?: string; status?: "OPEN" | "CLOSED" }
): Promise<SetupDetail> {
  const { data } = await api.patch(`/api/v1/planning/setups/${encodeURIComponent(setupNumber)}`, payload);
  return data;
}

export async function mapWorkOrdersToSetup(
  setupNumber: string,
  payload: { wo_numbers: string[]; reason: string }
): Promise<{ mapped: string[]; errors: { wo_number: string; message: string }[] }> {
  const { data } = await api.post(`/api/v1/planning/setups/${encodeURIComponent(setupNumber)}/work-orders`, payload);
  return data;
}

export async function moveWorkOrderToSetup(
  woNumber: string,
  payload: { to_setup_number: string; reason: string }
): Promise<{ wo_number: string; from: string | null; to: string }> {
  const { data } = await api.post(`/api/v1/planning/work-orders/${encodeURIComponent(woNumber)}/move`, payload);
  return data;
}

export async function setWorkOrderHeats(
  woNumber: string,
  payload: { heat_numbers: string[]; reason: string }
): Promise<{ wo_number: string; heat_numbers: string[]; plan_version: number }> {
  const { data } = await api.put(`/api/v1/planning/work-orders/${encodeURIComponent(woNumber)}/heats`, payload);
  return data;
}

export async function updateWorkOrderPlan(
  woNumber: string,
  payload: {
    gates: { stage: string; planned_start?: string | null; planned_end?: string | null; clear?: boolean }[];
    heat_numbers?: string[];
    reason: string;
    expected_plan_version?: number;
  }
): Promise<{ wo_number: string; changed_gates: string[]; heat_numbers: string[] | null; warnings: { stage: string; level: string; message: string }[]; plan_version: number }> {
  const { data } = await api.patch(`/api/v1/planning/work-orders/${encodeURIComponent(woNumber)}/plan`, payload);
  return data;
}

export async function getUnassignedWorkOrders(): Promise<PlanWorkOrder[]> {
  const { data } = await api.get("/api/v1/planning/unassigned");
  return data.work_orders || [];
}

export async function getDelayBoard(params?: { setup?: string; status?: string }): Promise<{ today: string; count: number; work_orders: PlanWorkOrder[] }> {
  const { data } = await api.get("/api/v1/planning/delays", { params });
  return data;
}

/** Downloads the setup's Excel sheet (needs the auth header, so it is fetched as a blob). */
export async function downloadSetupExcel(setupNumber: string): Promise<void> {
  const res = await api.get(`/api/v1/planning/setups/${encodeURIComponent(setupNumber)}/export.xlsx`, { responseType: "blob" });
  const cd: string = res.headers?.["content-disposition"] || "";
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const name = m ? m[1] : `setup-${setupNumber}-plan.xlsx`;
  const url = window.URL.createObjectURL(res.data as Blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

export async function uploadPlanImport(file: File, setupNumber?: string): Promise<PlanImportOut> {
  const form = new FormData();
  form.append("file", file);
  if (setupNumber) form.append("setup_number", setupNumber);
  const { data } = await api.post("/api/v1/planning/imports", form);
  return data;
}

export async function getPlanImport(importId: string): Promise<PlanImportOut> {
  const { data } = await api.get(`/api/v1/planning/imports/${encodeURIComponent(importId)}`);
  return data;
}

export async function applyPlanImport(importId: string, overwriteStale: boolean): Promise<PlanImportOut> {
  const { data } = await api.post(`/api/v1/planning/imports/${encodeURIComponent(importId)}/apply`, { overwrite_stale: overwriteStale });
  return data;
}

export async function discardPlanImport(importId: string): Promise<PlanImportOut> {
  const { data } = await api.delete(`/api/v1/planning/imports/${encodeURIComponent(importId)}`);
  return data;
}

export async function undoPlanImport(importId: string): Promise<PlanImportOut> {
  const { data } = await api.post(`/api/v1/planning/imports/${encodeURIComponent(importId)}/undo`);
  return data;
}

/** One Excel sheet with the work orders of several setups (default: all open setups). */
export async function downloadAllSetupsExcel(status: "OPEN" | "CLOSED" | "ALL" = "OPEN"): Promise<void> {
  const res = await api.get("/api/v1/planning/export-all.xlsx", { params: { status }, responseType: "blob" });
  const cd: string = res.headers?.["content-disposition"] || "";
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const url = window.URL.createObjectURL(res.data as Blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = m ? m[1] : "setups-plan.xlsx";
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

export interface PlanDigest {
  date: string;
  counts: { delayed: number; at_risk: number; no_plan: number };
  delayed: PlanWorkOrder[];
  at_risk: PlanWorkOrder[];
}

export async function getPlanDigest(): Promise<PlanDigest> {
  const { data } = await api.get("/api/v1/planning/digest");
  return data;
}

export async function sendPlanDigest(): Promise<PlanDigest & { email_sent: boolean; recipients: string[] }> {
  const { data } = await api.post("/api/v1/planning/digest/send");
  return data;
}


// --- split work orders (planning information only)
export interface WoSplits {
  wo_number: string;
  total_qty: number;
  primary_setup: string | null;
  primary_qty: number;
  splits: { setup_number: string; qty: number; note?: string | null }[];
}
export async function getWoSplits(woNumber: string): Promise<WoSplits> {
  const { data } = await api.get(`/api/v1/planning/work-orders/${encodeURIComponent(woNumber)}/splits`);
  return data;
}
export async function saveWoSplits(woNumber: string, parts: { setup_number: string; qty: number }[], reason: string): Promise<WoSplits> {
  const { data } = await api.put(`/api/v1/planning/work-orders/${encodeURIComponent(woNumber)}/splits`, { parts, reason });
  return data;
}

// Sales order status dashboard (Sales and Admin only; the server enforces it)
export type SalesSource = "OAR" | "PO_LINE" | "SCHEDULE";
export interface SalesStatusBucket {
  key: string;
  label: string;
  count: number;
  value: number;
  qty: number;
  by_source?: Record<SalesSource, { count: number; value: number }>;
}
/** What a price edit on a dashboard row changes (set by the server). */
export type PriceTarget =
  | { type: "PO_LINE"; po_id: string; line_id: string }
  | { type: "SCHEDULE"; id: string }
  | { type: "ORDER"; order_id: string };     // an order with no PO line or schedule: its PO line gets recorded

export interface OarQty { count: number; qty: number; value: number }
/** Pending pieces split by whether an OAR has been generated for them. */
export interface OarSplit {
  done: OarQty;                                   // accepted orders (OARs) still to dispatch
  not_done: OarQty;                               // no OAR yet: PO lines not covered by an OAR + schedules with no OAR/PO
  not_done_split?: { PO_LINE: OarQty; SCHEDULE: OarQty };
}

export interface SalesStatusItem {
  source: "OAR" | "PO_LINE" | "SCHEDULE";
  total_qty?: number;                             // PO line / schedule quantity
  oar_done_qty?: number;                          // pieces of it already in OARs
  oar_status?: string;                            // "Done" | "Partly (x of y pcs)" | "Not done"
  oar_number?: string;                            // the OAR number for accepted orders, "" for PO lines / schedules
  oar_done?: boolean;                             // true when the row is an accepted order (OAR)
  overdue?: boolean;                              // delivery date has passed
  line_no?: number | null;                        // position of the line within its PO
  commitment_date?: string | null;                // commitment date assigned when the OAR was made
  revised_commitment_date?: string | null;
  plan_month?: string;                            // "YYYY-MM" (revised commitment, else commitment, else delivery date) or "NODATE"
  plan_month_label?: string;                      // e.g. "Jan-2027"
  price_target?: PriceTarget | null;
  ref: string;
  customer: string;
  po: string;
  part: string;
  description?: string;                           // part description
  pending_qty: number;
  unit_price: number | null;
  value: number;
  has_price: boolean;
  date: string | null;
  bucket: string;
}
export interface CustomerTotal {
  customer: string; count: number; value: number; qty: number;
  allocated_qty: number;     // pieces already in an accepted order (OAR)
  unallocated_qty: number;   // pieces with no OAR yet
}
export interface OarBucket { count: number; qty: number; value: number; overdue_count: number; overdue_value: number; pct_value?: number }
export interface CustomerOarRow {
  customer: string;
  total: OarBucket;       // every open line of the customer
  done: OarBucket;        // accepted orders (OARs) still to dispatch
  not_done: OarBucket;    // PO lines / schedules whose pieces have no OAR yet
  oar_count: number;      // distinct OARs done
}
export interface OarMonthCell {
  customer: string | null;   // null = all customers
  month: string; label: string;
  total: { count: number; qty: number; value: number };
  done: { count: number; qty: number; value: number; pct_value?: number };
  not_done: { count: number; qty: number; value: number; pct_value?: number };
  overdue_count: number;
}
export interface SalesOrderStatus {
  as_of: string;
  buckets: SalesStatusBucket[];
  total: { count: number; value: number; qty: number };
  by_source: Record<"OAR" | "PO_LINE" | "SCHEDULE", { count: number; value: number; qty?: number }>;
  oar: OarSplit;
  oar_flow?: Record<"generated" | "delivered" | "to_deliver" | "generated_this_month", { count: number; qty: number; value: number }>;
  top_customers: { customer: string; count: number; value: number }[];
  overdue: { count: number; value: number };
  no_price_count: number;
  customer?: string | null;                       // the one customer the report is limited to
  customers?: CustomerTotal[];   // every customer with open orders
  oar_by_customer?: { rows: CustomerOarRow[]; total: CustomerOarRow };
  oar_by_month?: OarMonthCell[];
  items: SalesStatusItem[];
}

export async function getSalesOrderStatus(sources?: string[], customer?: string): Promise<SalesOrderStatus> {
  const params: Record<string, string> = {};
  if (sources && sources.length) params.sources = sources.join(",");
  if (customer) params.customer = customer;
  const { data } = await api.get("/api/v1/sales/order-status", { params });
  return data;
}

// Downloads a server-generated spreadsheet. Throws an Error carrying the real server message
// (and HTTP status) when the server answers with an error, so the page can show it.
async function downloadReportFile(path: string, params: Record<string, string>, fallbackName: string): Promise<void> {
  const blobText = async (b: any): Promise<string> => {
    try {
      return b && typeof b.text === "function" ? await b.text() : "";
    } catch {
      return "";
    }
  };
  const serverMessage = (raw: string): string => {
    try {
      const j = JSON.parse(raw);
      if (typeof j?.detail === "string") return j.detail;
      if (Array.isArray(j?.detail)) return j.detail.map((d: any) => d?.msg || JSON.stringify(d)).join(", ");
    } catch {
      /* not JSON */
    }
    return raw.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim().slice(0, 200);
  };
  let res: any;
  try {
    res = await api.get(path, { params, responseType: "blob" });
  } catch (e: any) {
    const status = e?.response?.status;
    const msg = serverMessage(await blobText(e?.response?.data)) || e?.message || "Network error";
    throw new Error(status ? `Download failed (HTTP ${status}): ${msg}` : `Download failed: ${msg}`);
  }
  const type = String(res.headers?.["content-type"] || res.data?.type || "").toLowerCase();
  if (type.includes("json") || type.includes("html") || type.startsWith("text/")) {
    throw new Error(`Download failed (HTTP ${res.status}): ${serverMessage(await blobText(res.data)) || "the server did not return a spreadsheet"}`);
  }
  const cd: string = res.headers?.["content-disposition"] || "";
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const url = window.URL.createObjectURL(res.data as Blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = m ? m[1] : fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => window.URL.revokeObjectURL(url), 15000);
}

export async function downloadSalesOrderStatusExcel(sources?: string[], customer?: string): Promise<void> {
  const params: Record<string, string> = {};
  if (sources && sources.length) params.sources = sources.join(",");
  if (customer) params.customer = customer;
  await downloadReportFile("/api/v1/sales/order-status.xlsx", params, "sales-order-status.xlsx");
}

// One workbook: a summary of every customer plus one sheet of open orders per customer
export async function downloadSalesByCustomerExcel(sources?: string[]): Promise<void> {
  await downloadReportFile(
    "/api/v1/sales/order-status-by-customer.xlsx",
    sources && sources.length ? { sources: sources.join(",") } : {},
    "open-orders-by-customer.xlsx",
  );
}

// Customer schedule status dashboard (Sales and Admin only)
export interface ScheduleStatusItem {
  price_target?: PriceTarget | null;
  oar_qty: number;                                // scheduled pieces already in OARs
  not_oar_qty: number;                            // scheduled pieces with no OAR yet
  schedule: string;
  customer: string;
  customer_ref: string;
  part: string;
  qty: number;
  unit_price: number | null;
  value: number;
  has_price: boolean;
  status: "scheduled" | "awaiting_po" | "po_received" | "matched" | "cancelled" | string;
  date: string | null;
  bucket: string;
}
export interface ScheduleStatus {
  as_of: string;
  buckets: { key: string; label: string; count: number; value: number; qty: number }[];
  total: { count: number; value: number; qty: number };
  overdue: { count: number; value: number };
  awaiting_po: { count: number; value: number };
  oar: { done: OarQty; not_done: OarQty };
  status_split: { status: string; label: string; count: number; value: number }[];
  top_customers: { customer: string; count: number; value: number }[];
  customers?: CustomerTotal[];
  no_price_count: number;
  items: ScheduleStatusItem[];
}

export async function getScheduleStatus(): Promise<ScheduleStatus> {
  const { data } = await api.get("/api/v1/sales/schedule-status");
  return data;
}

export async function downloadScheduleStatusExcel(): Promise<void> {
  await downloadReportFile("/api/v1/sales/schedule-status.xlsx", {}, "schedule-status.xlsx");
}

// --- Route card (docs/route-card-architecture.md): read-only printable card of a work order -----
export interface RouteCardVendorTrip {
  vendor_name: string; dc_number: string; process_name: string | null;
  sent_qty: number; out_qty: number; status: string;
}
export interface RouteCardGate {
  gate: string; sequence: number; process: string; start_date: string | null; end_date: string | null;
  responsibility: string | null; part_route: "IN_HOUSE" | "VENDOR"; vendor_trips: RouteCardVendorTrip[];
  qty_out_at_vendor: number; production_qty: number; accepted_qty: number; rejected_qty: number;
  pending_qty: number; quantity_source: "MRB" | "FLOOR" | "NONE";
}
export interface RouteCard {
  doc_number: string; doc_rev_date: string; issue_date: string; generated_at: string; revision: number;
  is_draft: boolean; release_status: string; wo_number: string; wo_type: string; source_wo_number: string | null;
  customer_name: string | null; customer_code: string | null; po_numbers: string[]; oar_numbers: string[];
  internal_part_number: string | null; unique_production_code: string | null; customer_part_number: string | null;
  tool_assembly_description: string | null; internal_grade: string | null; fg_qty: number; rc_qty: number | null;
  wo_qty: number; heat_numbers: string[]; setup_number: string | null; casting_process: string | null;
  die_id: string | null; machine_cost: string | null; bin_id: string | null; bath_no: string | null;
  gates: RouteCardGate[];
}
export async function getRouteCard(woNumber: string): Promise<RouteCard> {
  const { data } = await api.get(`/api/v1/work-orders/${encodeURIComponent(woNumber)}/route-card`);
  return data;
}

// --- DC Software link (v2): the gate sends pieces + a receive gate, DC Software creates / dispatches / counts the DC,
// OMS follows it through MRB to SCM's approval ---
export type DcIntentStatus = "PLANNED" | "DC_CREATED" | "AT_VENDOR" | "SECURITY_IN" | "RECEIVED" | "MRB_DONE" | "APPROVED" | "CANCELLED";
export interface DcIntent {
  id: string;
  wo_number: string | null;
  part_number: string | null;
  stage: string;
  source_state: string | null;
  qty: number;
  vendor_name: string | null;
  process_name: string | null;
  target_return_stage: string;
  remarks: string | null;
  expected_return_date: string | null;
  status: DcIntentStatus;
  dc_number: string | null;
  dc_date: string | null;
  received_qty: number;
  mrb_applicable: boolean | null;
  reviewed_ok: number;
  reviewed_reject: number;
  reviewed_scrap: number;
  missing_qty: number;
  trip_status: string | null;
  planned_by_name: string | null;
  planned_at: string | null;
  dc_notified_at: string | null;
  dc_notify_error: string | null;
  outbound_error: string | null;
  outbound_pending: number;
  dc_created_at: string | null;
  out_at: string | null;
  security_in_at: string | null;
  received_at: string | null;
  mrb_done_at: string | null;
  approved_at: string | null;
  approved_by_name: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  cancellable_with_dc?: boolean;   // DC exists, nothing received: SCM/Admin may cancel it (the DC is deleted)
}
export interface DcPlanPayload {
  wo_number: string;
  stage: string;
  qty: number;
  target_return_stage?: string;
  source_state?: string;
}
export async function getDcLinkConfig(): Promise<{ enabled: boolean; dc_configured: boolean; inbound_configured: boolean }> {
  const { data } = await api.get("/api/v1/vendor/intents/config");
  return data;
}
export async function listDcIntents(status: "OPEN" | "APPROVED" | "CANCELLED" | "ALL" = "OPEN"): Promise<DcIntent[]> {
  const { data } = await api.get("/api/v1/vendor/intents", { params: { status } });
  return data;
}
/** Production Entry, At Vendor with the DC link: the pieces and the receive gate. Returns the new dispatch. */
export async function planDcDispatch(payload: DcPlanPayload): Promise<DcIntent> {
  const { data } = await api.post("/api/v1/vendor/intents", payload);
  return data;
}
export async function resendDcIntent(id: string): Promise<DcIntent> {
  const { data } = await api.post(`/api/v1/vendor/intents/${encodeURIComponent(id)}/resend`);
  return data;
}
/** Only SCM and Admin are shown the buttons that cancel a trip together with its DC (the backend enforces it). */
export function canCancelDcTrip(): boolean {
  const all = [getCurrentUserRole(), ...getCurrentUserRoles()].map((r) => String(r || "").toLowerCase());
  return all.includes("scm") || all.includes("admin");
}
export async function cancelDcTripWithDc(id: string, reason: string): Promise<DcIntent> {
  const { data } = await api.post(`/api/v1/vendor/intents/${encodeURIComponent(id)}/cancel-with-dc`, { reason });
  return data;
}
export async function cancelDcIntent(id: string, reason: string): Promise<DcIntent> {
  const { data } = await api.post(`/api/v1/vendor/intents/${encodeURIComponent(id)}/cancel`, { reason });
  return data;
}
export async function closeShortDcIntent(id: string, reason: string): Promise<DcIntent> {
  const { data } = await api.post(`/api/v1/vendor/intents/${encodeURIComponent(id)}/close-short`, { reason });
  return data;
}
export async function approveDcIntent(id: string): Promise<DcIntent> {
  const { data } = await api.post(`/api/v1/vendor/intents/${encodeURIComponent(id)}/approve`);
  return data;
}

// ---------------------------------------------------------------------------
// Tax invoices raised before dispatch (docs/INVOICE_GENERATOR_ARCHITECTURE.md)
// ---------------------------------------------------------------------------
export interface EligibleInvoiceWO {
  work_order_id: string;
  wo_number: string;
  oar_number?: string | null;
  customer_id?: string | null;
  customer_code?: string | null;
  customer_po?: string | null;
  part_number?: string | null;
  customer_part_number?: string | null;
  ready_qty: number;
  already_invoiced_qty: number;
  available_qty: number;
  unit_price: number;
  po_matched: boolean;
  blocked_reason?: string | null;
}

export interface SalesInvoiceLine {
  line_no: number;
  work_order_id: string;
  wo_number?: string | null;
  oar_number?: string | null;
  customer_po?: string | null;
  part_number?: string | null;
  customer_part_number?: string | null;
  description?: string | null;
  hsn_code?: string | null;
  qty: number;
  unit: string;
  rate: number;
  amount: number;
  gst_rate?: number | null;
}

export interface SalesInvoice {
  id: string;
  invoice_number?: string | null;
  status: "DRAFT" | "ISSUED" | "CANCELLED";
  invoice_date?: string | null;
  customer_id: string;
  customer_code?: string | null;
  seller_name?: string | null;
  seller_gstin?: string | null;
  bill_to_name?: string | null;
  bill_to_gstin?: string | null;
  bill_to_address?: string | null;
  ship_to_address?: string | null;
  place_of_supply?: string | null;
  customer_po?: string | null;
  transporter?: string | null;
  vehicle_number?: string | null;
  eway_bill_no?: string | null;
  remarks?: string | null;
  taxable_total: number;
  cgst_total: number;
  sgst_total: number;
  igst_total: number;
  round_off: number;
  grand_total: number;
  amount_in_words: string;
  tax_mode?: "INTRA" | "INTER" | "NONE" | null;
  lines: SalesInvoiceLine[];
  issues: string[];
  issued_by_name?: string | null;
  issued_at?: string | null;
  cancel_reason?: string | null;
}

export interface SalesInvoiceListItem {
  id: string;
  invoice_number?: string | null;
  status: "DRAFT" | "ISSUED" | "CANCELLED";
  invoice_date?: string | null;
  customer_code?: string | null;
  bill_to_name?: string | null;
  lines_count: number;
  grand_total: number;
}

export interface InvoiceHeaderInput {
  place_of_supply?: string;
  ship_to_address?: string;
  transporter?: string;
  vehicle_number?: string;
  eway_bill_no?: string;
  remarks?: string;
  invoice_date?: string;
}
export interface InvoiceLineInput { work_order_id: string; qty: number; rate?: number }

export interface CompanyProfile {
  legal_name: string;
  gstin?: string | null;
  address?: string | null;
  state_code?: string | null;
  pan?: string | null;
  bank_details?: string | null;
  terms?: string | null;
  series_prefix: string;
}

export async function getEligibleInvoiceWOs(customerId?: string): Promise<EligibleInvoiceWO[]> {
  const { data } = await api.get("/api/v1/invoices/eligible-wos", { params: customerId ? { customer_id: customerId } : undefined });
  return data;
}
export async function listSalesInvoices(statusFilter?: string): Promise<SalesInvoiceListItem[]> {
  const { data } = await api.get("/api/v1/invoices", { params: statusFilter ? { status_filter: statusFilter } : undefined });
  return data;
}
export async function getSalesInvoice(id: string): Promise<SalesInvoice> {
  const { data } = await api.get(`/api/v1/invoices/${id}`);
  return data;
}
export async function createInvoiceDraft(payload: InvoiceHeaderInput & { lines: InvoiceLineInput[] }): Promise<SalesInvoice> {
  const { data } = await api.post("/api/v1/invoices/drafts", payload);
  return data;
}
export async function updateInvoiceDraft(id: string, payload: InvoiceHeaderInput & { lines?: InvoiceLineInput[] }): Promise<SalesInvoice> {
  const { data } = await api.put(`/api/v1/invoices/${id}`, payload);
  return data;
}
export async function deleteInvoiceDraft(id: string): Promise<void> {
  await api.delete(`/api/v1/invoices/${id}`);
}
export async function issueSalesInvoice(id: string): Promise<SalesInvoice> {
  const { data } = await api.post(`/api/v1/invoices/${id}/issue`);
  return data;
}
export async function cancelSalesInvoice(id: string, reason: string): Promise<SalesInvoice> {
  const { data } = await api.post(`/api/v1/invoices/${id}/cancel`, { reason });
  return data;
}
/** Opens the invoice PDF in a new tab (fetched as a blob because it needs the auth header). */
export async function openInvoicePdf(id: string): Promise<void> {
  const res = await api.get(`/api/v1/invoices/${id}/pdf`, { responseType: "blob" });
  const url = window.URL.createObjectURL(res.data as Blob);
  window.open(url, "_blank");
}
export async function getInvoiceCompany(): Promise<CompanyProfile | null> {
  const { data } = await api.get("/api/v1/invoices/company");
  return data;
}
export async function saveInvoiceCompany(payload: CompanyProfile): Promise<CompanyProfile> {
  const { data } = await api.put("/api/v1/invoices/company", payload);
  return data;
}
export async function setCustomerTax(codeOrId: string, payload: { gst?: string; state_code?: string }) {
  const { data } = await api.put(`/api/v1/invoices/tax-details/customers/${encodeURIComponent(codeOrId)}`, payload);
  return data;
}
export async function setPartTax(codeOrId: string, payload: { hsn_code?: string; gst_rate?: number }) {
  const { data } = await api.put(`/api/v1/invoices/tax-details/parts/${encodeURIComponent(codeOrId)}`, payload);
  return data;
}
export async function getIssuedInvoicesForWO(woNumber: string): Promise<{ id: string; invoice_number: string; invoice_date?: string; qty: number; rate: number; grand_total: number }[]> {
  const { data } = await api.get("/api/v1/invoices/issued-for-wo", { params: { wo_number: woNumber } });
  return data;
}


// ---------------------------------------------------------------------------------------------
// Super admin Data Editor (server enforces super-admin on every call)
export interface SAColumn {
  name: string; kind: string; nullable: boolean; editable: boolean; primary_key: boolean;
  max_length?: number | null; enum?: string[] | null; references?: string | null;
}
export interface SASchema { entity: string; primary_key: string; columns: SAColumn[] }
export interface SARecord { entity: string; id: string; values: Record<string, any>; version: string }
export interface SAResult {
  applied: boolean; entity: string; id: string;
  changes: Record<string, { from: any; to: any }>; cascades: string[];
  values?: Record<string, any>; version?: string;
}
export interface SACorrection {
  id: string; entity: string; record_id: string; actor_name: string; reason: string;
  changes: Record<string, { from: any; to: any }>; cascades: string[]; created_at?: string | null;
}
export async function saEntities(): Promise<{ entity: string; columns: number }[]> {
  const { data } = await api.get("/api/v1/superadmin/entities");
  return data;
}
export async function saSchema(entity: string): Promise<SASchema> {
  const { data } = await api.get(`/api/v1/superadmin/${encodeURIComponent(entity)}/schema`);
  return data;
}
export async function saList(entity: string, q: string, offset = 0): Promise<{ total: number; rows: { id: string; values: Record<string, any> }[] }> {
  const { data } = await api.get(`/api/v1/superadmin/${encodeURIComponent(entity)}`, { params: { q: q || undefined, offset, limit: 50 } });
  return data;
}
export async function saGet(entity: string, id: string): Promise<SARecord> {
  const { data } = await api.get(`/api/v1/superadmin/${encodeURIComponent(entity)}/${encodeURIComponent(id)}`);
  return data;
}
export async function saEdit(entity: string, id: string, body: { changes: Record<string, any>; reason: string; expected_version: string; dry_run?: boolean }): Promise<SAResult> {
  const { data } = await api.patch(`/api/v1/superadmin/${encodeURIComponent(entity)}/${encodeURIComponent(id)}`, body);
  return data;
}
export async function saHistory(entity?: string, recordId?: string): Promise<SACorrection[]> {
  const { data } = await api.get("/api/v1/superadmin/history", { params: { entity, record_id: recordId } });
  return data;
}

// Part Tracker (read-only): every open OAR / WO of a part with where the pieces are and the commitment.
export interface PartTrackerRow {
  key: string; wo_id: string | null; wo_number: string | null; wo_status: string | null;
  oar_id: string; oar_number: string | null; oar_numbers: string[];
  customer_code: string | null; customer_name: string | null; customer_po: string | null;
  part_number: string | null; customer_part_number: string | null;
  order_qty: number; wo_qty: number; current_stage: string | null;
  primary_location: { stage: string; kind: string; qty: number; vendor?: string | null } | null;
  where: { stage: string; kind: string; qty: number; vendor?: string; dc_number?: string }[];
  vendor_trips: { vendor: string; dc_number: string; stage: string; qty: number; return_stage: string | null; status: string; sent_at: string | null }[];
  planned_vendor_trips: { vendor: string | null; stage: string; qty: number; status: string; dc_number: string | null; expected_return: string | null }[];
  packing: { awaiting_packing: number; ready_to_dispatch: number; packed_total: number };
  dispatched_qty: number; remaining_qty: number; rejected_qty: number;
  delivery_date: string | null; commitment_date: string | null; revised_commitment_date: string | null;
  effective_date: string | null; effective_date_source: string | null;
  days_left: number | null; health: "OVERDUE" | "DUE_SOON" | "ON_TRACK" | "NO_DATE" | "DONE";
  classification: string | null; is_replacement: boolean; released: boolean; route: string[];
  timeline: { stage: string; sequence: number; target_qty: number | null; ok_qty: number; rejected_qty: number;
    in_process: number; on_hand: number; at_vendor: number; planned_start: string | null; planned_end: string | null;
    state: "DONE" | "CURRENT" | "PENDING" }[];
}
export interface PartTrackerResult {
  query: string;
  parts: { id: string; part_number: string; description: string | null; grade: string | null }[];
  rows: PartTrackerRow[];
  summary: Record<string, number>;
  permissions: { move: boolean; vendor: boolean; packing: boolean; dispatch: boolean; edit_wo: boolean };
}
export async function trackPart(q: string, includeClosed = false): Promise<PartTrackerResult> {
  const { data } = await api.get("/api/v1/tracking/part", { params: { q, include_closed: includeClosed } });
  return data;
}

// Super admin Work Order control (server enforces super-admin)
export interface SAWoStage { stage: string; target: number; ent: number; ok: number; inproc: number; onhand: number; rejected: number }
export interface SAWoState {
  wo_number: string; status: string; current_stage: string; quantity: number; oar_number?: string | null; part_number?: string | null;
  stages: SAWoStage[]; packing: { packed: number; pending: number; ready: number; dispatched: number; status: string } | null;
  dispatched_qty: number; vendor_trips: { dc: string; status: string; stage?: string; at_vendor?: number; sent: number; received: number }[]; merged: boolean;
  targets: string[]; version: string;
  allocations: { order_id: string; oar?: string | null; qty: number }[]; payments_total: number;
  dc_sync?: SADcSync[];
}
export interface SADcSync { event_id: string; dc_number?: string | null; counted_qty?: number | null; status: "PENDING" | "SENT" | "REFUSED"; error?: string | null; attempts: number; created_at?: string | null; sent_at?: string | null }
export interface SAWoResult { applied: boolean; wo_number: string; changes: Record<string, { from: any; to: any }>; notes: string[]; after: SAWoState }
export async function saWoState(woNumber: string): Promise<SAWoState> {
  const { data } = await api.get(`/api/v1/superadmin-wo/${encodeURIComponent(woNumber.trim())}`);
  return data;
}
export async function saWoApply(woNumber: string, body: { action: "set_quantity" | "place"; new_qty?: number; target?: string; reason: string; expected_version: string; dry_run?: boolean; allocations?: Record<string, number>; force_payments?: boolean; dc_sync?: boolean }): Promise<SAWoResult> {
  const { data } = await api.post(`/api/v1/superadmin-wo/${encodeURIComponent(woNumber)}`, body);
  return data;
}

export async function saDcSyncResend(eventId: string): Promise<{ event_id: string; status: string; error?: string | null }> {
  const { data } = await api.post(`/api/v1/superadmin-wo/dc-sync/${encodeURIComponent(eventId)}/resend`);
  return data;
}

export async function saSearch(q: string): Promise<{ entity: string; more: boolean; rows: { id: string; values: Record<string, any> }[] }[]> {
  const { data } = await api.get("/api/v1/superadmin/search", { params: { q } });
  return data;
}

// Dispatch Center dashboard / reports
export interface DispatchReport {
  from_date: string; to_date: string;
  totals: Record<string, number>;
  daily: { day: string; shipments: number; pieces: number; value: number }[];
  monthly: { year: number; month: number; shipments: number; pieces: number; value: number }[];
  shipments: { day: string; invoice_number: string; wo_number?: string | null; customer?: string | null; customer_po?: string | null; part_number?: string | null; qty: number; unit_price: number; value: number; payment_status: string; paid: number }[];
  invoices: { invoice_number: string; day: string; customer?: string | null; work_orders: string; pieces: number; amount: number; paid: number; outstanding: number; status: string }[];
  payments: { day: string; invoice_number: string; amount: number; mode?: string | null; reference?: string | null }[];
  returns: { day: string; return_number: string; customer: string; invoice_number?: string | null; wo_number?: string | null; part_number: string; qty: number; value: number; reason: string; status: string }[];
  ready: { wo_number: string; customer: string; customer_po: string; part_number: string; order_qty: number; ready: number; shipped: number; value: number }[];
}
export async function getDispatchReport(from: string, to: string): Promise<DispatchReport> {
  const { data } = await api.get("/api/v1/reports/dispatch-center", { params: { from_date: from, to_date: to } });
  return data;
}
export async function downloadDispatchReportXlsx(from: string, to: string): Promise<void> {
  await downloadFile(`/api/v1/reports/export/dispatch-center-xlsx?from_date=${from}&to_date=${to}`, `Dispatch_Center_Report_${from}_${to}.xlsx`);
}

// Routing Master (information only)
export interface RMFamily {
  family_code: string; name: string; gate_path?: string | null; stage_count: number; gates: string[]; oms_route: string[] | null;
  usable_as_oms_route: boolean; route_issues: string[]; parts: number;
  gate_rows?: { seq: number; gate: string; occurrence: number; closing_stage?: string | null; closing_seq?: number | null }[];
  stages?: { seq: number; stage_code: string; stage: string; gate_seq: number; gate: string }[];
}
export interface RMImport {
  id: string; file_name?: string | null; status: string; uploaded_by?: string | null; uploaded_at?: string | null; errors: number; warnings: number;
  rows: Record<string, number>; mapping_status: Record<string, number>; auto_map_preview?: Record<string, number>;
  auto_mapped?: { total: number; suggestions: { mapped: Record<string, number>; total: number }; customer_pattern: { strong: number; weaker: number; total: number; no_data_left: number } } | null; can_apply: boolean; applied_at?: string | null; applied_by?: string | null;
  issues?: { level: string; sheet?: string | null; row?: number | null; key?: string | null; message: string }[];
}
export interface RMSummary {
  loaded: boolean; gates: number; stages: number; families: number; family_stages: number; parts: number; exceptions: number;
  mapping_status: Record<string, number>; how_mapped: Record<string, number>; last_import?: RMImport | null;
}
export interface RMPart {
  part_code: string; internal_id?: string | null; customer?: string | null; customer_part_number?: string | null; tool_assembly_code?: string | null;
  part_status?: string | null; family_code?: string | null; family?: string | null; suggested_family?: string | null; suggestion_basis?: string | null;
  confidence?: string | null; mapping_status: string; in_oms_part_master: boolean; mapped_by?: string | null; how: string;
}
export const rmSummary = async (): Promise<RMSummary> => (await api.get("/api/v1/routing-master/summary")).data;
export const rmFamilies = async (): Promise<RMFamily[]> => (await api.get("/api/v1/routing-master/families")).data;
export const rmFamily = async (code: string): Promise<RMFamily> => (await api.get(`/api/v1/routing-master/families/${encodeURIComponent(code)}`)).data;
export const rmGates = async (): Promise<{ code: string; name: string; standard_order: number; oms_stage?: string | null; stages: number; family_routes: number }[]> => (await api.get("/api/v1/routing-master/gates")).data;
export interface RMStage {
  stage_code: string; name: string; used_in_routes: boolean; special_process: boolean; closes_gate?: string | null;
  family_routes: number; gate?: string | null; gates: { gate: string; family_routes: number }[]; mixed_gates: boolean;
}
export const rmStages = async (q?: string, gate?: string): Promise<RMStage[]> =>
  (await api.get("/api/v1/routing-master/stages", { params: { q: q || undefined, gate: gate || undefined } })).data;
export const rmParts = async (p: { q?: string; mapping_status?: string; family_code?: string; how?: string; offset?: number }): Promise<{ total: number; rows: RMPart[] }> =>
  (await api.get("/api/v1/routing-master/parts", { params: { ...p, limit: 50 } })).data;
export const rmMapPart = async (partCode: string, familyCode: string) => (await api.patch(`/api/v1/routing-master/parts/${encodeURIComponent(partCode)}`, { family_code: familyCode })).data;
export const rmExceptions = async (): Promise<{ type: string; key?: string | null; detail?: string | null; action_needed?: string | null }[]> => (await api.get("/api/v1/routing-master/exceptions")).data;
export const rmImports = async (): Promise<RMImport[]> => (await api.get("/api/v1/routing-master/imports")).data;
export async function rmUpload(file: File): Promise<RMImport> {
  const fd = new FormData(); fd.append("file", file);
  return (await api.post("/api/v1/routing-master/imports", fd)).data;
}
export const rmApply = async (id: string): Promise<RMImport> => (await api.post(`/api/v1/routing-master/imports/${id}/apply`)).data;
export const rmDiscard = async (id: string): Promise<RMImport> => (await api.delete(`/api/v1/routing-master/imports/${id}`)).data;
export const rmUndo = async (id: string): Promise<RMImport> => (await api.post(`/api/v1/routing-master/imports/${id}/undo`)).data;

export const rmAutoMap = async (levels: string[]): Promise<{ total: number; suggestions: { mapped: Record<string, number>; total: number }; customer_pattern: { strong: number; weaker: number; total: number; no_data_left: number } }> =>
  (await api.post("/api/v1/routing-master/auto-map", { levels })).data;
export const rmOpenCount = async (q?: string, mapping_status?: string): Promise<number> =>
  (await api.get("/api/v1/routing-master/parts/open-count", { params: { q: q || undefined, mapping_status: mapping_status || undefined } })).data.count;
export const rmBulkMap = async (b: { family_code: string; q?: string; mapping_status?: string; expected_count: number }) =>
  (await api.post("/api/v1/routing-master/parts/bulk-map", b)).data;

export interface RMPartRoute { part: string; codes_found: number; unmapped_codes: string[]; ambiguous: boolean; families: (RMFamily & { part_codes: string[] })[]; }
export const rmPartRoute = async (part: string): Promise<RMPartRoute> => (await api.get("/api/v1/routing-master/part-route", { params: { part } })).data;


// --- Customer production schedule (planning): a customer's OARs with a WO, per-stage plan vs actual dates ---
export interface CustomerScheduleStage {
  stage: string; key: string; sequence: number; planned_start: string | null; planned_end: string | null;
  actual_end: string | null; done: boolean; status: string | null; late_days: number | null; plan_source: string | null;
}
export interface CustomerScheduleRow {
  fifo?: number; wo_number: string; status: string; current_stage: string | null; qty: number; oar_numbers: string[]; customer_po: string;
  part_number: string; description: string; setup_number: string | null; commitment_date: string | null;
  completes_on: string | null; slip_days: number | null; on_time: boolean | null; stages: CustomerScheduleStage[];
}
export interface CustomerSchedule {
  customer: string; as_of: string; stage_order: string[]; include_closed: boolean; parts?: string[]; count: number; late_count: number; rows: CustomerScheduleRow[];
}
export async function getCustomerScheduleCustomers(includeClosed = false): Promise<{ customer: string; work_orders: number }[]> {
  const { data } = await api.get("/api/v1/planning/customer-schedule/customers", { params: { include_closed: includeClosed } });
  return data.customers;
}
export async function getCustomerSchedule(customer: string, includeClosed = false, part = "", q = ""): Promise<CustomerSchedule> {
  const { data } = await api.get("/api/v1/planning/customer-schedule", { params: { customer, include_closed: includeClosed, part: part || undefined, q: q || undefined } });
  return data;
}
export async function downloadCustomerScheduleExcel(customer: string, includeClosed = false, part = "", q = ""): Promise<void> {
  const safe = customer.replace(/[^A-Za-z0-9]+/g, "_").slice(0, 40) || "customer";
  await downloadFile(`/api/v1/planning/customer-schedule/export.xlsx?customer=${encodeURIComponent(customer)}&include_closed=${includeClosed}&part=${encodeURIComponent(part)}&q=${encodeURIComponent(q)}`, `schedule_${safe}.xlsx`);
}


// ---- Plant Head weekly dashboard ----
export interface PlantHeadStageTodo { stage: string; planned_end: string | null; late_days?: number | null }
export interface PlantHeadRow {
  wo_number: string; customer: string; setup_number: string | null; part_number: string; description: string; qty: number;
  oar_numbers: string[]; customer_po: string; current_stage: string | null; status: string; commitment_date: string | null;
  completes_on: string | null; slip_days: number | null; on_time: boolean | null; fifo: number | null;
  due: "OVERDUE" | "THIS_WEEK" | "NEXT_WEEK" | "LATER" | "NO_DATE";
  dispatch_this_week: boolean; dispatch_next_week: boolean; at_packing: boolean;
  next_stage: string | null; next_stage_due: string | null;
  todo_this_week: PlantHeadStageTodo[]; todo_next_week: PlantHeadStageTodo[]; behind_stages: PlantHeadStageTodo[];
}
export interface PlantHeadTotals { wos: number; pcs: number }
export interface PlantHeadDashboard {
  as_of: string; weeks: { this_start: string; this_end: string; next_start: string; next_end: string };
  setups: string[]; customers: string[];
  kpis: { overdue: PlantHeadTotals; dispatch_this_week: PlantHeadTotals; dispatch_next_week: PlantHeadTotals; later: PlantHeadTotals; no_date: PlantHeadTotals; ready_to_dispatch: PlantHeadTotals; total: PlantHeadTotals };
  stages_this_week: { stage: string; wos: number; pcs: number }[]; stages_next_week: { stage: string; wos: number; pcs: number }[];
  rows: PlantHeadRow[];
}
export async function getPlantHeadDashboard(params: { setup?: string; customer?: string; q?: string; date_from?: string; date_to?: string }): Promise<PlantHeadDashboard> {
  const { data } = await api.get("/api/v1/planning/plant-head", { params: { setup: params.setup || undefined, customer: params.customer || undefined, q: params.q || undefined, date_from: params.date_from || undefined, date_to: params.date_to || undefined } });
  return data;
}


// ---------------------------------------------------------------- setup F1 outcome + bell
export interface F1OutcomeHeat { heat_number: string; status: "DONE" | "NOT_DONE" | "PENDING"; f1_qty: number; remarks: string | null; remarks_by: string | null; remarks_at: string | null }
export interface F1OutcomeWO { wo_number: string; customer: string | null; part: string | null; oar: string | null; qty: number | null; due: string | null; heats: F1OutcomeHeat[] }
export interface F1OutcomeBoard {
  setup: { setup_number: string; setup_date: string | null; status: string; day_over: boolean };
  counts: { done: number; not_done: number; pending: number; remark_missing: number };
  work_orders: F1OutcomeWO[];
}

export async function getF1Outcomes(setupNumber: string): Promise<F1OutcomeBoard> {
  const { data } = await api.get(`/api/v1/planning/setups/${encodeURIComponent(setupNumber)}/f1-outcomes`);
  return data;
}

export async function saveF1Remark(setupNumber: string, woNumber: string, heat: string, remarks: string): Promise<{ ok: boolean; status: string; notified: boolean }> {
  const { data } = await api.put(
    `/api/v1/planning/setups/${encodeURIComponent(setupNumber)}/f1-outcomes/${encodeURIComponent(woNumber)}/heats/${encodeURIComponent(heat)}/remark`,
    { remarks }
  );
  return data;
}

export interface AppNotification {
  id: string; kind: string; severity: string; title: string; body: string | null;
  setup_number: string | null; wo_number: string | null; heat_number: string | null;
  link: string | null; created_at: string | null; read: boolean;
}

export async function getNotifications(limit = 30): Promise<{ unread: number; items: AppNotification[] }> {
  const { data } = await api.get("/api/v1/notifications", { params: { limit } });
  return data;
}

export async function getUnreadNotificationCount(): Promise<number> {
  const { data } = await api.get("/api/v1/notifications/unread-count");
  return data.unread as number;
}

export async function markNotificationRead(id: string): Promise<number> {
  const { data } = await api.post(`/api/v1/notifications/${encodeURIComponent(id)}/read`);
  return data.unread as number;
}

export async function markAllNotificationsRead(): Promise<number> {
  const { data } = await api.post("/api/v1/notifications/read-all");
  return data.unread as number;
}
