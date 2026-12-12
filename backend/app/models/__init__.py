from app.models.user import User, UserRole
from app.models.order import Customer, Part, Order, OrderStatus
from app.models.work_order import WorkOrder, WORoute, StageCode, WOStatus
from app.models.production_movement import ProductionMovement, StageWIP
from app.models.packing import PackingRecord, PackingTransaction
from app.models.production import ProductionUpdate, ProductionStatus
from app.models.conversion import Conversion
from app.models.nc import NCRecord
from app.models.rejection_disposition import RejectionDisposition
from app.models.conversion_mapping import ConversionPartMapping
from app.models.dispatch import Dispatch
from app.models.audit import AuditLog
from app.models.routing_master import RoutingGate, RoutingStage, RoutingFamily, RoutingFamilyGate, RoutingFamilyStage, RoutingPartFamily, RoutingException, RoutingImport  # noqa: F401
from app.models.data_correction import DataCorrection as _DC  # noqa: F401  (registers the table)
from app.models.planning import StageLeadTime
from app.models.setup_planning import PlanningSetup, WOHeat, PlanImport, PlanImportRow, WOSetupSplit, PlanningCalendarDay, PlanningCapacity, SetupF1Outcome
from app.models.notification import Notification, NotificationRecipient
from app.models.activity import ActivityLog
from app.models.accounts import CustomerInvoice, InvoicePayment
from app.models.sales_invoice import CompanyProfile, InvoiceSeries, SalesInvoice, SalesInvoiceLine
from app.models.master_data import (
    POMaster, POLine, ScheduleMaster, POScheduleMatch,
    POStatus, ScheduleStatus, OrderSourceType, OARPOStatus
)
from app.models.machine import Machine
from app.models.shift import Shift
from app.models.operator import Operator
from app.models.customer_part_cross_reference import CustomerPartCrossReference
from app.models.customer_part_mapping import CustomerPartMapping
from app.models.continuous_casting import (
    ContinuousCastingMaterial, ContinuousCastingInward, ContinuousCastingStockUnit,
    ContinuousCastingRouting, ContinuousCastingAllocation, ContinuousCastingStockLedger,
    ContinuousCastingCutRecord,
)
from app.models.customer_return import CustomerReturn, next_return_number
from app.models.oms_exception import OMSException
from app.models.mrb import MRBReview, next_mrb_number

__all__ = [
    "CustomerReturn",
    "next_return_number",
    "User",
    "UserRole",
    "Customer",
    "Part",
    "Order",
    "OrderStatus",
    "WorkOrder",
    "WORoute",
    "StageCode",
    "WOStatus",
    "ProductionMovement",
    "StageWIP",
    "PackingRecord",
    "PackingTransaction",
    "ProductionUpdate",
    "ProductionStatus",
    "Conversion",
    "NCRecord",
    "RejectionDisposition",
    "ConversionPartMapping",
    "Dispatch",
    "AuditLog",
    "CustomerInvoice",
    "InvoicePayment",
    "POMaster",
    "POLine",
    "ScheduleMaster",
    "POStatus",
    "ScheduleStatus",
    "OrderSourceType",
    "OARPOStatus",
    "Machine",
    "Shift",
    "Operator",
    "CustomerPartCrossReference",
    "CustomerPartMapping",
    "ContinuousCastingMaterial",
    "ContinuousCastingInward",
    "ContinuousCastingStockUnit",
    "ContinuousCastingRouting",
    "ContinuousCastingAllocation",
    "ContinuousCastingStockLedger",
    "ContinuousCastingCutRecord",
    "OMSException",
    "MRBReview",
    "next_mrb_number",
]



from app.models.vendor import VendorDispatch, VendorTripReturn  # noqa: F401  (registered for the DC intent foreign keys)
from app.models.dc_intent import VendorDispatchIntent, DcIntegrationEvent, DcIntentReview, DcOutboundEvent  # noqa: F401
from app.models.mms_notice import MmsRejectionNotice, MmsRejectionGrn, RejectionLotDecision  # noqa: F401
from app.models.mms_conversion import MmsConversionReservation  # noqa: F401
