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
    reserved_stock INTEGER NOT NULL DEFAULT 0 CHECK (reserved_stock >= 0),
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

INSERT INTO warehouses (id, tenant, scope, name, version)
VALUES ('warehouse-1', 'lab', 'lab', 'Central Warehouse', 1);

INSERT INTO suppliers (id, tenant, scope, name, version)
VALUES ('supplier-1', 'lab', 'lab', 'Acme Supply Co.', 1);

INSERT INTO products (id, tenant, scope, name, warehouse_id, supplier_id, on_hand, reserved_stock, target_stock, version)
VALUES (
    'product-1',
    'lab',
    'lab',
    'Sample Widget',
    'warehouse-1',
    'supplier-1',
    3,
    0,
    10,
    1
),
(
    'product-2',
    'lab',
    'lab',
    'Sample Gadget',
    'warehouse-1',
    'supplier-1',
    12,
    0,
    10,
    1
);

COMMIT;
