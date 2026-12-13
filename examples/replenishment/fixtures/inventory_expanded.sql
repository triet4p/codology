-- Expanded inventory seed for object-set reads over the replenishment model.
-- Same tables as the base seed; the base seed file is left untouched and its
-- warehouse-1 / supplier-1 / product-1 / product-2 rows are kept identical.
-- Extra rows add: more warehouses and suppliers, products sharing one
-- warehouse+supplier head, tied on_hand values, a zero-stock row that a
-- replenishment filter excludes, and same-id rows in another tenant / scope
-- as scope controls. Purchase-order tables stay empty.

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
    target_stock INTEGER NOT NULL CHECK (target_stock >= 0),
    version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, warehouse_id) REFERENCES warehouses (tenant, id),
    FOREIGN KEY (tenant, supplier_id) REFERENCES suppliers (tenant, id)
);

CREATE TABLE purchase_orders (
    id TEXT NOT NULL,
    tenant TEXT NOT NULL DEFAULT 'lab',
    scope TEXT NOT NULL DEFAULT 'lab',
    product_id TEXT NOT NULL,
    warehouse_id TEXT NOT NULL,
    supplier_id TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    request_key TEXT NOT NULL UNIQUE,
    version INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, product_id) REFERENCES products (tenant, id),
    FOREIGN KEY (tenant, warehouse_id) REFERENCES warehouses (tenant, id),
    FOREIGN KEY (tenant, supplier_id) REFERENCES suppliers (tenant, id)
);

CREATE TABLE request_ledger (
    tenant TEXT NOT NULL,
    principal TEXT NOT NULL,
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    intent_fingerprint TEXT NOT NULL,
    execution_id TEXT NOT NULL,
    action_version TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (tenant, principal, action, request_key)
);

CREATE TABLE outbox (
    id TEXT PRIMARY KEY,
    dedup_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING'
);

INSERT INTO warehouses (id, tenant, scope, name, version) VALUES
    ('warehouse-1', 'lab', 'lab', 'Central Warehouse', 1),
    ('warehouse-2', 'lab', 'lab', 'North Warehouse', 1),
    ('warehouse-3', 'lab', 'lab', 'South Warehouse', 1),
    ('warehouse-1', 'other', 'lab', 'Central Warehouse (other tenant)', 1);

INSERT INTO suppliers (id, tenant, scope, name, version) VALUES
    ('supplier-1', 'lab', 'lab', 'Acme Supply Co.', 1),
    ('supplier-2', 'lab', 'lab', 'Globex Supply', 1),
    ('supplier-3', 'lab', 'lab', 'Initech Supply', 1),
    ('supplier-1', 'other', 'lab', 'Acme Supply Co. (other tenant)', 1);

INSERT INTO products
    (id, tenant, scope, name, warehouse_id, supplier_id, on_hand, target_stock, version)
VALUES
    ('product-1', 'lab', 'lab', 'Sample Widget', 'warehouse-1', 'supplier-1', 3, 10, 1),
    ('product-2', 'lab', 'lab', 'Sample Gadget', 'warehouse-1', 'supplier-1', 12, 10, 1),
    ('product-3', 'lab', 'lab', 'North Bolt', 'warehouse-2', 'supplier-2', 3, 10, 1),
    ('product-4', 'lab', 'lab', 'North Gear', 'warehouse-2', 'supplier-1', 5, 10, 1),
    ('product-5', 'lab', 'lab', 'South Panel', 'warehouse-3', 'supplier-3', 10, 10, 1),
    ('product-6', 'lab', 'lab', 'South Valve', 'warehouse-3', 'supplier-2', 1, 4, 1),
    ('product-7', 'lab', 'lab', 'North Motor', 'warehouse-2', 'supplier-3', 20, 10, 1),
    ('product-8', 'lab', 'lab', 'Sample Sprocket', 'warehouse-1', 'supplier-2', 7, 7, 1),
    ('product-9', 'lab', 'lab', 'South Seal', 'warehouse-3', 'supplier-1', 0, 0, 1),
    ('product-1', 'other', 'lab', 'Sample Widget (other tenant)',
     'warehouse-1', 'supplier-1', 3, 10, 1),
    ('product-10', 'lab', 'audit', 'Audited Widget', 'warehouse-1', 'supplier-1', 2, 9, 1);

COMMIT;
