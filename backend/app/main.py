import math
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from app.core.config import settings
from app.core.database import engine, Base, SessionLocal, auto_migrate_schema, LIFESPAN_STATUS
from app.core.rate_limit import limiter
from app.core.activity_log import ActivityLogMiddleware
from app.core.security_headers import SecurityHeadersMiddleware
from app.api.v1 import (
    auth, oms, production, work_orders, packing,
    dispatch, operations, dashboard, reports, ai, admin, analytics, rejection,
    conversion_mapping, superadmin, superadmin_wo, users, migration, masters, po_matching, roles, continuous_casting,
    mrb, vendor, bsr_stock, planning, activity_log, accounts, subcontract, setup_planning, sales_report, dc_link, mms_link, rejection_stock, mms_conversion, sales_invoices, tracking, routing_master, notifications
)
from app.services.seed_service import seed_database_if_empty

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Ensure tables exist, apply column migrations, then seed initial data.
    # LIFESPAN_STATUS is diagnostics-only (no secrets, no business data) -- it exists
    # so a deployment's startup behavior can be verified via the read-only status
    # endpoint instead of being assumed, after this exact code path was found to never
    # execute under the Vercel mount architecture (see vercel_entry.py).
    import datetime as _dt
    LIFESPAN_STATUS["started_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
    Base.metadata.create_all(bind=engine)
    LIFESPAN_STATUS["create_all_ran"] = True
    auto_migrate_schema()
    db = SessionLocal()
    try:
        seed_database_if_empty(db)
        from app.services.user_admin_service import UserAdminService
        UserAdminService.purge_inactive_users(db)
    finally:
        db.close()
    yield

app = FastAPI(
    title="VSPL Smart Manufacturing Execution System (SMES) API",
    version="1.0.0",
    description="AI Powered Production Tracking, Planning & Manufacturing Intelligence for Vijay Spheroidals Pvt Ltd",
    lifespan=lifespan
)

app.state.limiter = limiter


@app.exception_handler(RateLimitExceeded)
def rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(status_code=429, content={"detail": "Too many requests. Please try again later."})


def _json_safe(obj):
    """Recursively replace non-finite floats (NaN/Infinity/-Infinity) -- which
    Pydantic correctly rejects but Python's spec-compliant JSON encoder cannot
    serialize -- with their string form, so echoing a rejected value back to the
    client in a validation-error body can never itself crash the response."""
    if isinstance(obj, bytes):
        return obj.decode("utf-8", errors="replace")
    if isinstance(obj, float) and not math.isfinite(obj):
        return str(obj)
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


@app.exception_handler(RequestValidationError)
def validation_exception_handler(request: Request, exc: RequestValidationError):
    # FastAPI's default handler echoes the rejected input verbatim, which crashes with
    # an unhandled ValueError when that input is a non-finite float (e.g. a client
    # sending "quantity_moved": NaN) -- Pydantic already correctly rejects it with a
    # "finite_number" error; this only makes *reporting* that rejection crash-proof.
    return JSONResponse(status_code=422, content={"detail": _json_safe(exc.errors())})


# Who-did-what log for every create/update/delete request (observes only; see module).
app.add_middleware(ActivityLogMiddleware)
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register All API Routers
app.include_router(auth.router)
app.include_router(superadmin.router)
app.include_router(superadmin_wo.router)
app.include_router(oms.router)
app.include_router(production.router)
app.include_router(work_orders.router)
app.include_router(packing.router)
app.include_router(dispatch.router)
app.include_router(operations.router)
app.include_router(dashboard.router)
app.include_router(reports.router)
app.include_router(ai.router)
app.include_router(admin.router)
app.include_router(analytics.router)
app.include_router(rejection.router)
app.include_router(conversion_mapping.router)
app.include_router(users.router)
app.include_router(migration.router)  # TEMPORARY -- see app/api/v1/migration.py; remove after use
app.include_router(masters.router)
app.include_router(po_matching.router)
app.include_router(roles.router)
app.include_router(continuous_casting.router)
app.include_router(mrb.router)
app.include_router(vendor.router)
app.include_router(bsr_stock.router)
app.include_router(planning.router)
app.include_router(setup_planning.router)
app.include_router(notifications.router)
app.include_router(routing_master.router)
app.include_router(activity_log.router)
app.include_router(accounts.router)
app.include_router(sales_invoices.router)
app.include_router(sales_report.router)
app.include_router(subcontract.router)
app.include_router(dc_link.router)
app.include_router(dc_link.inbound)
app.include_router(mms_link.router)
app.include_router(mms_link.inbound)
app.include_router(rejection_stock.router)
app.include_router(mms_conversion.router)
app.include_router(tracking.router)

@app.get("/health")
def health():
    """Application liveness AND database readiness, reported as two distinct fields --
    the process can be up while the database is unreachable, and callers must be able
    to tell the difference instead of receiving a blanket "online"."""
    from sqlalchemy import text
    db_status = "connected"
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        db_status = "unavailable"
    return {
        "status": "online" if db_status == "connected" else "degraded",
        "system": "VSPL Smart Manufacturing Execution System (SMES)",
        "oms_engine": "v3.3 connected",
        "database": db_status
    }