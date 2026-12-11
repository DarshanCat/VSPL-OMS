-- READ-ONLY (run in Cloud Shell via cloud-sql-proxy, db vspl_smes). Changes nothing.
\echo '--- WO-17940 and its OAR / PO'
SELECT w.wo_number, w.status, w.physical_wo_qty, o.id AS order_id, o.oar_number, o.customer_po, o.po_qty, o.po_line_id, o.source_type, o.part_id, o.customer_id
FROM work_orders w JOIN orders o ON o.id = w.order_id WHERE w.wo_number = 'WO-17940';
\echo '--- every OAR that is OAR-7975* or OAR-8339* (qty, PO, part, other WOs)'
SELECT o.oar_number, o.customer_po, o.po_qty, o.fulfilled_from_stock_qty, o.status, o.part_id, o.customer_id, o.po_line_id,
       (SELECT string_agg(w.wo_number || ' qty ' || w.physical_wo_qty || ' ' || w.status::text, ', ') FROM work_orders w WHERE w.order_id = o.id) AS work_orders
FROM orders o WHERE o.oar_number ILIKE 'OAR-7975%' OR o.oar_number ILIKE 'OAR-8339%' ORDER BY o.oar_number;
\echo '--- PO lines for POs ending 327 or P108080'
SELECT pm.*, l.id AS line_id, l.part_id, l.po_qty AS line_qty
FROM po_master pm LEFT JOIN po_lines l ON l.po_id = pm.id
WHERE pm.po_number ILIKE '%327' OR pm.po_number ILIKE '%108080%';
\echo '--- dispatched / packed against WO-17940'
SELECT 'packing' src, p.* FROM packing_records p JOIN work_orders w ON w.id = p.work_order_id WHERE w.wo_number = 'WO-17940';
\echo '--- recent audit for WO-17940'
SELECT created_at, user_name, action, details FROM audit_logs WHERE entity_id = 'WO-17940' ORDER BY created_at DESC LIMIT 15;
\echo '--- Shilpa and Anil accounts: role and secondary role decide PO Matching access (needs sales/planner/admin/ceo)'
SELECT full_name, email, role, secondary_role, is_active FROM users WHERE full_name ILIKE '%shilpa%' OR full_name ILIKE '%anil%' OR email ILIKE '%shilpa%' OR email ILIKE '%anil%';
