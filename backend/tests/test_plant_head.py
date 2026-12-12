"""Plant Head weekly dashboard: dispatch and stage work due this week / next week, from the commitment date."""
from datetime import date, timedelta

from app.models.work_order import WOStatus
from app.services import plant_head_service as ph
from test_setup_planning import env, mkwo, mksetup, T, d  # noqa: F401

ROUTE = ["F1", "F2", "FI", "PACKING", "DISPATCH"]
MON = T - timedelta(days=T.weekday())


def plan(ends):
    return {s: (e - timedelta(days=1), e) for s, e in zip(ROUTE, ends)}


def test_weeks_run_monday_to_sunday():
    w = ph.week_bounds(date(2026, 12, 12))          # a Saturday
    assert (w["this_start"], w["this_end"], w["next_start"], w["next_end"]) == (date(2026, 12, 7), date(2026, 12, 13), date(2026, 12, 14), date(2026, 12, 20))


def test_buckets_by_commitment_and_stage_work_for_each_week(env):
    s = mksetup(env, "S-PH")
    # commitment this week; F1 done, F2 planned this week, the rest next week
    mkwo(env, "WO-THIS", stages=ROUTE, setup=s, commitment=MON + timedelta(days=4),
         planned=plan([MON - timedelta(days=2), MON + timedelta(days=1), MON + timedelta(days=8), MON + timedelta(days=9), MON + timedelta(days=11)]))
    mkwo(env, "WO-NEXT", stages=ROUTE, setup=s, commitment=MON + timedelta(days=9), planned=plan([MON + timedelta(days=2), MON + timedelta(days=8), MON + timedelta(days=9), MON + timedelta(days=10), MON + timedelta(days=11)]))
    mkwo(env, "WO-OLD", stages=ROUTE, setup=s, commitment=MON - timedelta(days=3), planned=plan([MON - timedelta(days=9)] * 5))
    mkwo(env, "WO-LATER", stages=ROUTE, setup=s, commitment=MON + timedelta(days=30), planned=plan([MON + timedelta(days=20)] * 5))
    mkwo(env, "WO-NONE", stages=ROUTE, setup=s, commitment=None, planned=plan([MON + timedelta(days=2)] * 5))
    mkwo(env, "WO-DONE", stages=ROUTE, setup=s, commitment=MON + timedelta(days=2), planned=plan([MON] * 5), status=WOStatus.DISPATCHED)
    rep = ph.build(env.db, today=MON + timedelta(days=2))
    by = {r["wo_number"]: r for r in rep["rows"]}
    assert "WO-DONE" not in by                                                    # dispatched work orders are not followed up
    assert by["WO-THIS"]["due"] == "THIS_WEEK" and by["WO-THIS"]["dispatch_this_week"]
    assert by["WO-NEXT"]["due"] == "NEXT_WEEK" and by["WO-OLD"]["due"] == "OVERDUE" and by["WO-LATER"]["due"] == "LATER" and by["WO-NONE"]["due"] == "NO_DATE"
    assert [x["stage"] for x in by["WO-NEXT"]["todo_this_week"]] == ["F1"] and [x["stage"] for x in by["WO-NEXT"]["todo_next_week"]][:2] == ["F2", "FI"]
    assert rep["kpis"]["dispatch_this_week"]["wos"] == 1 and rep["kpis"]["overdue"]["wos"] == 1 and rep["kpis"]["no_date"]["wos"] == 1
    # FIFO: earliest commitment first, no date last
    assert [r["wo_number"] for r in rep["rows"]][0] == "WO-OLD" and rep["rows"][-1]["wo_number"] == "WO-NONE"
    # filters
    assert [r["wo_number"] for r in ph.build(env.db, today=MON, q="wo-next")["rows"]] == ["WO-NEXT"]
    assert len(ph.build(env.db, today=MON, setup="S-PH")["rows"]) == 5 and ph.build(env.db, today=MON, setup="NOPE")["rows"] == []


def test_date_filter_keeps_only_commitment_dates_in_the_range(env):
    mkwo(env, "WO-A", stages=ROUTE, commitment=MON + timedelta(days=1), planned=plan([MON] * 5))
    mkwo(env, "WO-B", stages=ROUTE, commitment=MON + timedelta(days=9), planned=plan([MON] * 5))
    mkwo(env, "WO-C", stages=ROUTE, commitment=None, planned=plan([MON] * 5))
    names = lambda **k: [r["wo_number"] for r in ph.build(env.db, today=MON, **k)["rows"]]
    assert names(date_from=MON + timedelta(days=8), date_to=MON + timedelta(days=14)) == ["WO-B"]
    assert names(date_to=MON + timedelta(days=1)) == ["WO-A"]                      # up to and including that day
    assert names(date_from=MON + timedelta(days=1)) == ["WO-A", "WO-B"]            # no date -> left out once a date filter is on
    assert sorted(names()) == ["WO-A", "WO-B", "WO-C"]
