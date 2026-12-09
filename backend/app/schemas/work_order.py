from typing import Optional, List
from datetime import datetime, date
from pydantic import BaseModel, ConfigDict

class WORouteItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    stage: str
    sequence: int
    stage_target_qty: int
    cumulative_ok_qty: int
    cumulative_rej_qty: int
    cumulative_inproc_qty: int
    cumulative_onhand_qty: int
    stage_status: str

class MergedOARAllocationOut(BaseModel):
    oar_number: str
    order_id: str
    customer_po: Optional[str] = None
    allocated_qty: int


class WorkOrderListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    wo_number: str
    oar_number: Optional[str] = None
    customer_code: str
    customer_name: str
    customer_po: Optional[str] = None
    source_type: Optional[str] = "po"
    po_coverage_status: Optional[str] = None
    part_number: str
    customer_part_number: Optional[str] = None
    part_name: Optional[str] = None
    grade: Optional[str] = None
    order_qty: int
    physical_wo_qty: int
    casting_process: Optional[str] = None
    match_size: Optional[int] = None
    current_stage: str
    next_allowed_stage: Optional[str] = None
    available_wip_at_current_stage: int
    status: str
    delivery_risk: str
    shortfall: str
    delivery_date: Optional[date] = None
    created_at: datetime
    po_date: Optional[date] = None
    oar_date: Optional[datetime] = None
    wo_date: Optional[datetime] = None
    release_date: Optional[datetime] = None
    release_status: Optional[str] = None
    is_released: bool = False
    ready_for_production: bool = False
    excess_qty: Optional[int] = 0
    shortfall_qty: Optional[int] = 0
    shortfall_reason: Optional[str] = None
    heat_number: Optional[str] = None
    classification: Optional[str] = "Production"
    commitment_date: Optional[date] = None
    revised_commitment_date: Optional[date] = None
    effective_commitment_date: Optional[date] = None
    commitment_date_revision_count: int = 0
    route_stages: Optional[List[str]] = None
    setup_number: Optional[str] = None     # the setup (F1 plan) this work order is in
    setup_status: Optional[str] = None     # OPEN / CLOSED
    is_at_vendor: bool = False
    vendor_name: Optional[str] = None
    vendor_dc: Optional[str] = None
    vendor_qty: Optional[int] = 0
    vendor_dispatch_stage: Optional[str] = None
    vendor_target_return_stage: Optional[str] = None
    is_merged: bool = False
    merged_oars: List[MergedOARAllocationOut] = []

class StageTimelineStep(BaseModel):
    stage: str
    sequence: int
    name: str
    is_current: bool
    is_completed: bool
    is_pending: bool
    is_skip: bool
    rag_status: str
    target_qty: int
    ok_completed_qty: int
    in_process_qty: int
    on_hand_wip: int
    rejected_qty: int
    last_movement_at: Optional[datetime] = None
    machine: Optional[str] = None
    operator: Optional[str] = None
    duration_hours: Optional[float] = None
    # Read-only Material Review Board status of this stage (display only; movement rules are unchanged):
    # NONE (no review ticket), PENDING (all waiting), PARTIAL (some cleared, some waiting), CLEARED.
    mrb_state: str = "NONE"
    mrb_pending_qty: int = 0
    mrb_pending_tickets: List[str] = []
    mrb_approved_qty: int = 0

class TransactionHistoryItem(BaseModel):
    id: str
    timestamp: datetime
    transaction_type: str
    stage: str
    to_stage: Optional[str] = None
    quantity: int
    rejected_qty: int = 0
    defect_code: Optional[str] = None
    machine_id: Optional[str] = None
    operator_name: Optional[str] = None
    shift: Optional[str] = None
    remarks: Optional[str] = None
    heat_number: Optional[str] = None
    client_request_id: Optional[str] = None

class WorkOrderTrackingDetail(BaseModel):
    id: str
    wo_number: str
    oar_number: Optional[str] = None
    customer_code: str
    customer_name: str
    customer_po: str
    source_type: Optional[str] = "po"
    po_coverage_status: Optional[str] = None
    part_number: str
    customer_part_number: Optional[str] = None
    part_name: Optional[str] = None
    grade: Optional[str] = None
    order_qty: int
    physical_wo_qty: int
    casting_process: Optional[str] = None
    match_size: Optional[int] = None
    current_stage: str
    next_allowed_stage: Optional[str] = None
    available_wip: int
    # The stage the Move Parts screen must actually use for a new movement. `current_stage`
    # is the OMS "furthest stage touched" snapshot (used for dashboards/RAG/reporting) --
    # it advances to the next stage as soon as ANY quantity has been moved into it, even
    # while the prior stage still has movable WIP sitting available. Movement eligibility
    # is a different question: it's the earliest stage (by route sequence) that still has
    # available_wip > 0. Both are derived from the same authoritative StageWIP.available_wip
    # values already computed above; this is not a new quantity engine, just picking the
    # correct one of two existing, legitimate readings for the movement use case.
    movable_from_stage: Optional[str] = None
    movable_to_stage: Optional[str] = None
    movable_wip: int = 0
    status: str
    shortfall: str
    projected_final_good: int
    delivery_risk: str
    delivery_date: Optional[date] = None
    route_string: str
    timeline: List[StageTimelineStep]
    transactions: List[TransactionHistoryItem] = []
    total_wip_on_hand: int
    total_rejected: int
    excess_qty: Optional[int] = 0
    shortfall_qty: Optional[int] = 0
    shortfall_reason: Optional[str] = None
    yield_pct: float
    created_at: datetime
    heat_number: Optional[str] = None
    classification: Optional[str] = "Production"
    is_at_vendor: Optional[bool] = False
    active_vendor_name: Optional[str] = None
    active_vendor_dc: Optional[str] = None
    # Direct link to this DC's record in DC Software (from VendorDispatchIntent.dc_id + DC_API_URL),
    # so the UI can open it straight from here. None for a legacy trip with no DC Software counterpart.
    active_vendor_dc_url: Optional[str] = None
    active_vendor_qty: Optional[int] = 0
    active_vendor_stage: Optional[str] = None
    # Most recent vendor-dispatch intent for this WO that has a real DC Software DC behind it,
    # regardless of whether material is currently at vendor right now.
    last_dc_number: Optional[str] = None
    last_dc_url: Optional[str] = None

class OARWorkOrderSummary(BaseModel):
    wo_id: str
    wo_number: str
    wo_type: str = "ORIGINAL"  # "ORIGINAL" | "PATCH"
    is_replacement: bool = False
    source_wo_id: Optional[str] = None
    source_wo_number: Optional[str] = None
    replacement_qty: int = 0
    allocated_qty: int
    production_qty: int = 0
    good_qty: int = 0
    rejected_qty: int = 0
    final_good_contribution: int = 0
    release_status: str
    current_stage: str
    wo_status: str
    casting_process: Optional[str] = None
    ok_completed: int = 0
    rejected: int = 0
    movable_wip: int = 0
    dispatched_qty: int = 0
    wo_date: Optional[datetime] = None
    created_at: Optional[datetime] = None
    release_date: Optional[datetime] = None
    is_released: bool = False
    ready_for_production: bool = False
    excess_qty: Optional[int] = 0
    heat_number: Optional[str] = None
    classification: Optional[str] = "Production"

class PlanningSummaryResponse(BaseModel):
    unreleased_count: int
    released_count: int
    producing_today_count: int
    ready_for_production_count: int
    active_in_production_count: int
    total_active_wos: int
    total_dispatched_wos: int

class OARListItem(BaseModel):
    oar_number: str
    order_id: str
    customer_code: str
    customer_name: str
    customer_po: str
    source_type: Optional[str] = "po"
    oar_po_status: Optional[str] = None
    po_matched: bool = False
    po_coverage_status: Optional[str] = "COMMERCIAL_PO_PENDING"
    order_type: Optional[str] = "Production"
    classification: Optional[str] = "Production"
    part_number: str
    customer_part_number: Optional[str] = None
    part_name: Optional[str] = None
    oar_qty: int
    allocated_qty: int
    remaining_qty: int
    num_wos: int
    num_original_wos: int = 0
    num_patch_wos: int = 0
    total_produced: int = 0
    total_good: int = 0
    total_rejected: int
    excess_qty: Optional[int] = 0
    fulfilled_from_stock_qty: Optional[int] = 0
    part_id: Optional[str] = None
    oar_fulfilled: int = 0
    oar_shortfall: int = 0
    # Dispatch progress of the whole OAR: pieces dispatched (plus any filled from stock) and what is still to go.
    dispatched_qty: int = 0
    to_dispatch_qty: int = 0
    dispatch_state: str = "OPEN"   # OPEN | PARTIAL | CLOSED | REJECTED
    status: str
    delivery_date: Optional[date] = None
    commitment_date: Optional[date] = None
    revised_commitment_date: Optional[date] = None
    effective_commitment_date: Optional[date] = None
    commitment_date_revision_count: int = 0
    route_stages: Optional[List[str]] = None
    commitment_date_last_revised_at: Optional[datetime] = None
    commitment_date_revision_reason: Optional[str] = None
    created_at: datetime
    po_date: Optional[date] = None
    oar_date: Optional[datetime] = None
    work_orders: List[OARWorkOrderSummary]

class OARGenealogyResponse(BaseModel):
    oar_number: str
    order_id: str
    customer_code: str
    customer_name: str
    customer_po: str
    source_type: Optional[str] = "po"
    oar_po_status: Optional[str] = None
    po_matched: bool = False
    po_coverage_status: Optional[str] = "COMMERCIAL_PO_PENDING"
    order_type: Optional[str] = "Production"
    classification: Optional[str] = "Production"
    part_number: str
    oar_qty: int
    delivery_date: Optional[date] = None
    commitment_date: Optional[date] = None
    revised_commitment_date: Optional[date] = None
    effective_commitment_date: Optional[date] = None
    commitment_date_revision_count: int = 0
    route_stages: Optional[List[str]] = None
    commitment_date_last_revised_at: Optional[datetime] = None
    commitment_date_revision_reason: Optional[str] = None
    num_wos: int
    num_original_wos: int
    num_patch_wos: int
    total_produced: int
    total_good: int
    total_rejected: int
    excess_qty: Optional[int] = 0
    shortfall_qty: Optional[int] = 0
    shortfall_reason: Optional[str] = None
    oar_fulfilled: int
    oar_shortfall: int
    status: str
    delivery_date: Optional[date] = None
    created_at: datetime
    po_date: Optional[date] = None
    oar_date: Optional[datetime] = None
    work_orders: List[OARWorkOrderSummary]

class WorkOrderRouteResponse(BaseModel):
    wo_number: str
    physical_wo_qty: int
    match_size: Optional[int] = None
    current_stage: str
    route_stages: List[str]
    next_stage: Optional[str] = None
    stage_targets: dict
    # {stage: {"planned_start": "YYYY-MM-DD"|None, "planned_end": ...}} for routed WOs.
    stage_plans: Optional[dict] = None

class MovableWorkOrderItem(BaseModel):
    wo_id: str
    wo_number: str
    oar_number: Optional[str] = None
    customer_code: str
    customer_name: str
    part_number: str
    part_name: Optional[str] = None
    from_stage: str
    to_stage: Optional[str] = None
    movable_wip: int
    current_stage: str
    heat_number: Optional[str] = None
    delivery_date: Optional[date] = None
    created_at: Optional[datetime] = None
    priority_rank: int = 1
    mrb_status: str = "APPROVED"  # APPROVED, PENDING_MRB, PARTIAL
    pending_mrb_count: int = 0
    mrb_pending_qty: int = 0

