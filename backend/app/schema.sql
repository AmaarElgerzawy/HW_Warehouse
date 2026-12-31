-- Applied inside the application's own schema (search_path is set by the caller).
CREATE TABLE IF NOT EXISTS users (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username TEXT NOT NULL,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','store_repair','installer')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('active','pending','disabled')),
    permissions TEXT[],
    must_change_password BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS users_username_uq ON users (lower(username));

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user_ix ON sessions (user_id);

CREATE TABLE IF NOT EXISTS login_attempts (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind TEXT NOT NULL,
    username TEXT NOT NULL,
    ip TEXT NOT NULL,
    at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS login_attempts_ix ON login_attempts (ip, at);

CREATE TABLE IF NOT EXISTS sequences (
    code_type TEXT PRIMARY KEY,
    last_num BIGINT NOT NULL
);

CREATE TABLE IF NOT EXISTS warehouses (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS warehouses_name_uq ON warehouses (lower(name));

CREATE TABLE IF NOT EXISTS locations (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    warehouse_id BIGINT NOT NULL REFERENCES warehouses(id) ON DELETE CASCADE,
    name TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS locations_name_uq ON locations (warehouse_id, lower(name));

CREATE TABLE IF NOT EXISTS models (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name TEXT NOT NULL,
    category_type TEXT NOT NULL CHECK (category_type IN ('inventory','other')),
    brand TEXT NOT NULL DEFAULT '',
    item_type TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    alert_enabled BOOLEAN NOT NULL DEFAULT false,
    min_stock INTEGER NOT NULL DEFAULT 0 CHECK (min_stock >= 0),
    low_notified BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS models_name_uq ON models (category_type, lower(name));

CREATE TABLE IF NOT EXISTS devices (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    barcode TEXT NOT NULL,
    serial TEXT NOT NULL,
    model_id BIGINT NOT NULL REFERENCES models(id),
    item_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('Under Test','Tested / Working','In Operation','Faulty / Problem','Under Repair','Damaged / Scrap')),
    workflow_stage TEXT NOT NULL CHECK (workflow_stage IN
        ('IN_STORE','RESERVED','DISPATCHED','ACKNOWLEDGED','INSTALLED','PULLED','RETURNED','IN_REPAIR','MISSING')),
    -- The warehouse the device sits in, or the last one it left.
    warehouse_id BIGINT NOT NULL REFERENCES warehouses(id),
    location_id BIGINT REFERENCES locations(id) ON DELETE SET NULL,
    site_name TEXT NOT NULL DEFAULT '',
    assigned_to BIGINT REFERENCES users(id) ON DELETE SET NULL,
    ios_version TEXT NOT NULL DEFAULT '',
    fault_description TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    last_code TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS devices_barcode_uq ON devices (lower(barcode));
CREATE UNIQUE INDEX IF NOT EXISTS devices_serial_uq ON devices (lower(serial));
CREATE INDEX IF NOT EXISTS devices_model_ix ON devices (model_id, workflow_stage, status);
CREATE INDEX IF NOT EXISTS devices_assigned_ix ON devices (assigned_to);
CREATE INDEX IF NOT EXISTS devices_warehouse_ix ON devices (warehouse_id, workflow_stage);

CREATE TABLE IF NOT EXISTS items (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_id BIGINT NOT NULL REFERENCES models(id),
    name TEXT NOT NULL,
    sku TEXT,
    unit TEXT NOT NULL DEFAULT 'PCS',
    alert_enabled BOOLEAN NOT NULL DEFAULT false,
    min_stock INTEGER NOT NULL DEFAULT 0 CHECK (min_stock >= 0),
    low_notified BOOLEAN NOT NULL DEFAULT false,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS items_sku_uq ON items (lower(sku));

CREATE TABLE IF NOT EXISTS item_stock (
    item_id BIGINT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    warehouse_id BIGINT NOT NULL REFERENCES warehouses(id),
    location_id BIGINT REFERENCES locations(id) ON DELETE SET NULL,
    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    PRIMARY KEY (item_id, warehouse_id)
);

CREATE TABLE IF NOT EXISTS requests (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    req_code TEXT NOT NULL UNIQUE,
    requested_by BIGINT REFERENCES users(id) ON DELETE SET NULL,
    requester_name TEXT NOT NULL,
    install_date DATE NOT NULL,
    site_name TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low','normal','high','urgent')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','fulfilled','rejected','cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS requests_user_ix ON requests (requested_by, status);

CREATE TABLE IF NOT EXISTS request_lines (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id BIGINT NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('device','item')),
    model_id BIGINT REFERENCES models(id) ON DELETE SET NULL,
    item_id BIGINT REFERENCES items(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    unit TEXT NOT NULL DEFAULT 'PCS',
    quantity INTEGER NOT NULL CHECK (quantity > 0)
);
CREATE INDEX IF NOT EXISTS request_lines_ix ON request_lines (request_id);

-- Exactly which devices / which warehouse quantities each line took.
CREATE TABLE IF NOT EXISTS request_devices (
    line_id BIGINT NOT NULL REFERENCES request_lines(id) ON DELETE CASCADE,
    device_id BIGINT REFERENCES devices(id) ON DELETE SET NULL,
    barcode TEXT NOT NULL,
    serial TEXT NOT NULL,
    PRIMARY KEY (line_id, serial)
);
CREATE INDEX IF NOT EXISTS request_devices_ix ON request_devices (device_id);
CREATE TABLE IF NOT EXISTS request_item_allocs (
    line_id BIGINT NOT NULL REFERENCES request_lines(id) ON DELETE CASCADE,
    warehouse_id BIGINT NOT NULL REFERENCES warehouses(id),
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (line_id, warehouse_id)
);

CREATE TABLE IF NOT EXISTS transactions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tx_code TEXT NOT NULL,
    tx_type TEXT NOT NULL,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('device','item')),
    device_id BIGINT REFERENCES devices(id) ON DELETE SET NULL,
    item_id BIGINT REFERENCES items(id) ON DELETE SET NULL,
    model_id BIGINT REFERENCES models(id) ON DELETE SET NULL,
    request_id BIGINT REFERENCES requests(id) ON DELETE SET NULL,
    serial TEXT NOT NULL DEFAULT '',
    barcode TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',
    item_name TEXT NOT NULL DEFAULT '',
    warehouse_name TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL DEFAULT 1,
    from_state TEXT NOT NULL DEFAULT '',
    to_state TEXT NOT NULL DEFAULT '',
    is_fault BOOLEAN NOT NULL DEFAULT false,
    notes TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL,
    user_role TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS transactions_at_ix ON transactions (created_at DESC);
CREATE INDEX IF NOT EXISTS transactions_device_ix ON transactions (device_id);

CREATE TABLE IF NOT EXISTS audit_log (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL,
    user_role TEXT NOT NULL,
    ip_address TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS audit_at_ix ON audit_log (created_at DESC);

CREATE TABLE IF NOT EXISTS notifications (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    params JSONB NOT NULL DEFAULT '{}',
    read_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS notifications_user_ix ON notifications (user_id, id DESC);

CREATE TABLE IF NOT EXISTS stocktakes (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    warehouse_id BIGINT NOT NULL REFERENCES warehouses(id),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed','cancelled')),
    created_by TEXT NOT NULL,
    result JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS stocktakes_one_open ON stocktakes (warehouse_id) WHERE status = 'open';
CREATE TABLE IF NOT EXISTS stocktake_scans (
    stocktake_id BIGINT NOT NULL REFERENCES stocktakes(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    device_id BIGINT REFERENCES devices(id) ON DELETE CASCADE,
    scanned_by TEXT NOT NULL,
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (stocktake_id, code)
);
CREATE TABLE IF NOT EXISTS stocktake_counts (
    stocktake_id BIGINT NOT NULL REFERENCES stocktakes(id) ON DELETE CASCADE,
    item_id BIGINT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    counted INTEGER NOT NULL CHECK (counted >= 0),
    PRIMARY KEY (stocktake_id, item_id)
);

-- Photos live in the database because the app servers share nothing else.
CREATE TABLE IF NOT EXISTS photos (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    device_id BIGINT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('fault','install','other')),
    mime TEXT NOT NULL,
    data BYTEA NOT NULL,
    caption TEXT NOT NULL DEFAULT '',
    uploaded_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS photos_device_ix ON photos (device_id);
