-- Reserved inventory seed for the read-only derived available-stock slice.
-- Same warehouse/supplier tables as the base seed; the products table adds
-- the explicit reservation source column reserved_stock. There is
-- deliberately no available_stock column: that attribute is derived at
-- read time from on_hand - reserved_stock and is never stored. The
-- partial-reservation case is product-1 (8 on hand, 3 reserved, target
-- 10); product-2 is fully reserved (available 0 by subtraction, not by
-- default) and product-3 holds more than its target once its reservation
-- is subtracted. The other-tenant product-1 row is a scope control.
-- Purchase-order tables are intentionally absent: this slice binds no
-- write target.

PRAGMA foreign_keys = ON;

BEGIN TRANSACTION;

CREATE TABLE warehouses (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL DEFAULT 'lab',
    scope TEXT NOT NULL DEFAULT 'lab',
    name TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id)
);

CREATE TABLE suppliers (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL DEFAULT 'lab',
    scope TEXT NOT NULL DEFAULT 'lab',
    name TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id)
);

CREATE TABLE products (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL DEFAULT 'lab',
    scope TEXT NOT NULL DEFAULT 'lab',
    name TEXT NOT NULL,
    warehouse_id TEXT NOT NULL,
    supplier_id TEXT NOT NULL,
    on_hand INTEGER NOT NULL CHECK (on_hand >= 0),
    reserved_stock INTEGER NOT NULL CHECK (reserved_stock >= 0 AND reserved_stock <= on_hand),
    target_stock INTEGER NOT NULL CHECK (target_stock >= 0),
    version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, warehouse_id) REFERENCES warehouses (tenant, id),
    FOREIGN KEY (tenant, supplier_id) REFERENCES suppliers (tenant, id)
);

INSERT INTO warehouses (id, tenant, scope, name, version) VALUES
    ('warehouse-1', 'lab', 'lab', 'Central Warehouse', 1),
    ('warehouse-1', 'other', 'lab', 'Central Warehouse (other tenant)', 1);

INSERT INTO suppliers (id, tenant, scope, name, version) VALUES
    ('supplier-1', 'lab', 'lab', 'Acme Supply Co.', 1),
    ('supplier-1', 'other', 'lab', 'Acme Supply Co. (other tenant)', 1);

INSERT INTO products
    (id, tenant, scope, name, warehouse_id, supplier_id, on_hand, reserved_stock, target_stock, version)
VALUES
    ('product-1', 'lab', 'lab', 'Sample Widget', 'warehouse-1', 'supplier-1', 8, 3, 10, 1),
    ('product-2', 'lab', 'lab', 'Sample Gadget', 'warehouse-1', 'supplier-1', 5, 5, 10, 1),
    ('product-3', 'lab', 'lab', 'Sample Sprocket', 'warehouse-1', 'supplier-1', 12, 2, 10, 1),
    ('product-1', 'other', 'lab', 'Sample Widget (other tenant)', 'warehouse-1', 'supplier-1', 8, 3, 10, 1);

COMMIT;
