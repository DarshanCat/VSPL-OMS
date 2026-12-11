-- READ-ONLY diagnosis for WO-17861 (run in Cloud Shell via cloud-sql-proxy, db vspl_smes). Changes nothing.
\echo '--- stage WIP per stage'
SELECT s.stage, s.ent_qty, s.ok_qty, s.inproc_qty, s.onhand_qty, s.rejected_qty, s.moved_out_qty, s.available_wip
FROM stage_wips s JOIN work_orders w ON w.id = s.work_order_id WHERE w.wo_number = 'WO-17861' ORDER BY s.ent_qty DESC;
\echo '--- packing record'
SELECT p.* FROM packing_records p JOIN work_orders w ON w.id = p.work_order_id WHERE w.wo_number = 'WO-17861';
\echo '--- packing transactions'
SELECT t.packing_unit_code, t.packed_quantity, t.created_at FROM packing_transactions t JOIN work_orders w ON w.id = t.work_order_id WHERE w.wo_number = 'WO-17861' ORDER BY t.created_at;
\echo '--- work order'
SELECT wo_number, status, physical_wo_qty FROM work_orders WHERE wo_number = 'WO-17861';
\echo '--- recent audit entries'
SELECT created_at, user_name, action, details FROM audit_logs WHERE entity_id = 'WO-17861' ORDER BY created_at DESC LIMIT 25;
