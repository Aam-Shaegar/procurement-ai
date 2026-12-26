CREATE FUNCTION tenant() RETURNS text LANGUAGE sql STABLE AS $$
 SELECT nullif(current_setting('app.org', true),'')
$$;

CREATE TABLE organizations (
 org text PRIMARY KEY DEFAULT tenant(),
 name text NOT NULL,
 separate boolean NOT NULL DEFAULT true,
 quota int NOT NULL CHECK (quota >= 0),
 enabled boolean NOT NULL DEFAULT true,
 created timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE warehouses (
 org text NOT NULL DEFAULT tenant() REFERENCES organizations,
 id text NOT NULL, name text NOT NULL, division text NOT NULL,
 PRIMARY KEY (org,id)
);

CREATE TABLE members (
 org text NOT NULL DEFAULT tenant() REFERENCES organizations,
 login text NOT NULL, roles text[] NOT NULL CHECK(cardinality(roles)>0),
 max_amount numeric(16,2) NOT NULL CHECK(max_amount>=0),
 category text NOT NULL, enabled boolean NOT NULL DEFAULT true,
 password_hash text NOT NULL, second_factor text,
 last_counter bigint NOT NULL DEFAULT -1,
 epoch int NOT NULL DEFAULT 1,
 PRIMARY KEY(org,login)
);

CREATE TABLE sessions (
 org text NOT NULL DEFAULT tenant(), digest text NOT NULL,
 login text NOT NULL, epoch int NOT NULL, expires timestamptz NOT NULL, mfa boolean NOT NULL,
 PRIMARY KEY(org,digest), FOREIGN KEY(org,login) REFERENCES members
);

CREATE TABLE requests (
 org text NOT NULL DEFAULT tenant(), id text NOT NULL, title text NOT NULL,
 author text NOT NULL, warehouse text NOT NULL,
 number int NOT NULL CHECK(number>0),
 phase text NOT NULL CHECK(phase IN ('import','review','ready','pending','approved','exporting','sent','received')),
 selected text, updated timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,id), FOREIGN KEY(org,author) REFERENCES members,
 FOREIGN KEY(org,warehouse) REFERENCES warehouses
);

CREATE TABLE catalogs (
 org text NOT NULL DEFAULT tenant(), id text NOT NULL, request_id text NOT NULL,
 PRIMARY KEY(org,id), UNIQUE(org,request_id,id),
 FOREIGN KEY(org,request_id) REFERENCES requests
);

CREATE TABLE items (
 org text NOT NULL DEFAULT tenant(), catalog text NOT NULL, code text NOT NULL,
 ordinal int NOT NULL CHECK(ordinal>0), body jsonb NOT NULL,
 PRIMARY KEY(org,catalog,code), UNIQUE(org,catalog,ordinal),
 FOREIGN KEY(org,catalog) REFERENCES catalogs
);

CREATE TABLE revisions (
 org text NOT NULL DEFAULT tenant(), request_id text NOT NULL,
 number int NOT NULL CHECK(number>0), catalog text NOT NULL, due date NOT NULL,
 suppliers text[] NOT NULL, budget numeric(16,2) CHECK(budget>=0), batches jsonb NOT NULL,
 changes jsonb NOT NULL, editor text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,request_id,number),
 FOREIGN KEY(org,request_id,catalog) REFERENCES catalogs(org,request_id,id),
 FOREIGN KEY(org,editor) REFERENCES members
);

ALTER TABLE requests ADD CONSTRAINT current_revision FOREIGN KEY(org,id,number)
 REFERENCES revisions DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE scenarios (
 org text NOT NULL DEFAULT tenant(), id text NOT NULL, request_id text NOT NULL,
 revision int NOT NULL, policy jsonb NOT NULL, body jsonb NOT NULL, creator text NOT NULL,
 created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,id), UNIQUE(org,request_id,revision,id),
 FOREIGN KEY(org,request_id,revision) REFERENCES revisions,
 FOREIGN KEY(org,creator) REFERENCES members
);

ALTER TABLE requests ADD CONSTRAINT selected_scenario FOREIGN KEY(org,id,number,selected)
 REFERENCES scenarios(org,request_id,revision,id);

CREATE TABLE decisions (
 org text NOT NULL DEFAULT tenant(), id uuid NOT NULL DEFAULT gen_random_uuid(),
 request_id text NOT NULL, revision int NOT NULL, scenario text NOT NULL,
 actor text NOT NULL, phase text NOT NULL, note text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,id), FOREIGN KEY(org,request_id,revision,scenario) REFERENCES scenarios(org,request_id,revision,id),
 FOREIGN KEY(org,actor) REFERENCES members
);

CREATE UNIQUE INDEX one_approval ON decisions(org,request_id,revision) WHERE phase='approved';

CREATE TABLE events (
 org text NOT NULL DEFAULT tenant() REFERENCES organizations, id bigint GENERATED ALWAYS AS IDENTITY,
 kind text NOT NULL, subject text NOT NULL, actor text NOT NULL, details jsonb NOT NULL,
 schema_version smallint NOT NULL DEFAULT 1, occurred timestamptz NOT NULL DEFAULT now(),
 recorded timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(org,id)
);

CREATE TABLE outbox (
 org text NOT NULL DEFAULT tenant(), event bigint NOT NULL, sent timestamptz,
 PRIMARY KEY(org,event), FOREIGN KEY(org,event) REFERENCES events
);
CREATE INDEX events_subject ON events(org,subject,id DESC);
