ALTER TABLE warehouses
 ADD COLUMN active boolean NOT NULL DEFAULT true,
 ADD COLUMN preferred boolean NOT NULL DEFAULT false,
 ADD CONSTRAINT preferred_active CHECK (NOT preferred OR active);

CREATE UNIQUE INDEX preferred_warehouse ON warehouses(org) WHERE preferred;

ALTER TABLE requests
 ADD COLUMN warehouse_name text,
 ADD COLUMN warehouse_division text;
