-- Read-only observer queries for the expanded inventory fixture.
-- One labeled SELECT per label line: "-- Oxx <name>", then the statement.
-- Every query pins tenant and scope explicitly except the two scope-control
-- counts that deliberately vary exactly one of them. Run with a read-only
-- connection; no provider or query code is involved in producing answers.

-- O01 lab products ordered by on_hand then id (tie-break)
SELECT id, on_hand, target_stock, warehouse_id, supplier_id FROM products WHERE tenant = 'lab' AND scope = 'lab' ORDER BY on_hand ASC, id ASC;
-- O02 lab/lab product count
SELECT COUNT(*) FROM products WHERE tenant = 'lab' AND scope = 'lab';
-- O03 products needing replenishment (on_hand below target), ordered
SELECT id, on_hand, target_stock FROM products WHERE tenant = 'lab' AND scope = 'lab' AND on_hand < target_stock ORDER BY on_hand ASC, id ASC;
-- O04 needing-replenishment count
SELECT COUNT(*) FROM products WHERE tenant = 'lab' AND scope = 'lab' AND on_hand < target_stock;
-- O05 needing page 1 of size 2 (filter before pagination)
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND on_hand < target_stock ORDER BY on_hand ASC, id ASC LIMIT 2 OFFSET 0;
-- O06 needing page 2 of size 2
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND on_hand < target_stock ORDER BY on_hand ASC, id ASC LIMIT 2 OFFSET 2;
-- O07 needing page 3 of size 2 (past the end)
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND on_hand < target_stock ORDER BY on_hand ASC, id ASC LIMIT 2 OFFSET 4;
-- O08 wrong order: paginate the unfiltered set first, then filter the page
SELECT id FROM (SELECT id, on_hand, target_stock FROM products WHERE tenant = 'lab' AND scope = 'lab' ORDER BY on_hand ASC, id ASC LIMIT 2) WHERE on_hand < target_stock;
-- O09 products stocked in warehouse-1
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND warehouse_id = 'warehouse-1' ORDER BY id ASC;
-- O10 products supplied by supplier-2
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND supplier_id = 'supplier-2' ORDER BY id ASC;
-- O11 two products sharing both heads (warehouse-1 and supplier-1)
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND warehouse_id = 'warehouse-1' AND supplier_id = 'supplier-1' ORDER BY id ASC;
-- O12 warehouse link path of every needing product
SELECT p.id, w.id FROM products AS p JOIN warehouses AS w ON w.tenant = p.tenant AND w.id = p.warehouse_id WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock ORDER BY p.on_hand ASC, p.id ASC;
-- O13 distinct warehouses reached from the needing set
SELECT DISTINCT p.warehouse_id FROM products AS p WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock ORDER BY p.warehouse_id ASC;
-- O14 supplier link path of every needing product
SELECT p.id, s.id FROM products AS p JOIN suppliers AS s ON s.tenant = p.tenant AND s.id = p.supplier_id WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock ORDER BY p.on_hand ASC, p.id ASC;
-- O15 distinct suppliers reached from the needing set
SELECT DISTINCT p.supplier_id FROM products AS p WHERE p.tenant = 'lab' AND p.scope = 'lab' AND p.on_hand < p.target_stock ORDER BY p.supplier_id ASC;
-- O16 tied on_hand value (duplicate order key, id breaks the tie)
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND on_hand = 3 ORDER BY id ASC;
-- O17 empty set: no lab/lab product has on_hand above 1000
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND on_hand > 1000 ORDER BY id ASC;
-- O18 empty-set count
SELECT COUNT(*) FROM products WHERE tenant = 'lab' AND scope = 'lab' AND on_hand > 1000;
-- O19 same product id under the other tenant (tenant control)
SELECT id, tenant FROM products WHERE tenant = 'other' ORDER BY id ASC;
-- O20 product under the audit scope of the lab tenant (scope control)
SELECT id, scope FROM products WHERE tenant = 'lab' AND scope = 'audit' ORDER BY id ASC;
-- O21 lab-tenant product count across all scopes (scope filter changes this)
SELECT COUNT(*) FROM products WHERE tenant = 'lab';
-- O22 lab/lab warehouse count
SELECT COUNT(*) FROM warehouses WHERE tenant = 'lab' AND scope = 'lab';
-- O23 lab/lab supplier count
SELECT COUNT(*) FROM suppliers WHERE tenant = 'lab' AND scope = 'lab';
-- O24 AND filter: warehouse-1 products that need replenishment
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND warehouse_id = 'warehouse-1' AND on_hand < target_stock ORDER BY id ASC;
-- O25 OR filter: warehouse-3 products or supplier-3 products
SELECT id FROM products WHERE tenant = 'lab' AND scope = 'lab' AND (warehouse_id = 'warehouse-3' OR supplier_id = 'supplier-3') ORDER BY id ASC;
