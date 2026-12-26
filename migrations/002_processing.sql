CREATE TABLE files (
 org text NOT NULL DEFAULT tenant() REFERENCES organizations, id text NOT NULL,
 digest text NOT NULL, original text NOT NULL, length int NOT NULL CHECK(length>0),
 preview jsonb NOT NULL, creator text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,id), UNIQUE(org,digest), FOREIGN KEY(org,creator) REFERENCES members
);

CREATE TABLE templates (
 org text NOT NULL DEFAULT tenant() REFERENCES organizations, supplier text NOT NULL,
 version int NOT NULL, headers jsonb NOT NULL, mapping jsonb NOT NULL,
 PRIMARY KEY(org,supplier,version)
);

CREATE TABLE jobs (
 org text NOT NULL DEFAULT tenant() REFERENCES organizations, id text NOT NULL,
 kind text NOT NULL CHECK(kind IN ('import','calculate')), request_id text NOT NULL, revision int NOT NULL,
 source text NOT NULL, actor text NOT NULL, payload jsonb NOT NULL, state text NOT NULL DEFAULT 'queued'
 CHECK(state IN ('queued','running','done','failed','cancelled')),
 processed int NOT NULL DEFAULT 0, errors int NOT NULL DEFAULT 0,
 result jsonb NOT NULL DEFAULT '{}', attempt int NOT NULL DEFAULT 0,
 lease timestamptz, created timestamptz NOT NULL DEFAULT now(), updated timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,id), UNIQUE(org,kind,request_id,revision,source),
 FOREIGN KEY(org,actor) REFERENCES members, FOREIGN KEY(org,request_id,revision) REFERENCES revisions
);
CREATE INDEX jobs_pending ON jobs(org,created) WHERE state IN ('queued','running');

CREATE TABLE offers (
 org text NOT NULL DEFAULT tenant(), batch text NOT NULL, ordinal int NOT NULL,
 id text NOT NULL, sku text NOT NULL, body jsonb NOT NULL, original jsonb NOT NULL,
 PRIMARY KEY(org,id), UNIQUE(org,batch,ordinal), UNIQUE(org,batch,id),
 FOREIGN KEY(org,batch) REFERENCES jobs
);

CREATE TABLE errors (
 org text NOT NULL DEFAULT tenant(), batch text NOT NULL, ordinal int NOT NULL, detail jsonb NOT NULL,
 PRIMARY KEY(org,batch,ordinal), FOREIGN KEY(org,batch) REFERENCES jobs
);

CREATE TABLE candidates (
 org text NOT NULL DEFAULT tenant(), batch text NOT NULL, catalog text NOT NULL, code text NOT NULL,
 offer text NOT NULL, verdict text NOT NULL, reason text NOT NULL, score real,
 model text NOT NULL, rules text NOT NULL,
 PRIMARY KEY(org,batch,catalog,code,offer),
 FOREIGN KEY(org,catalog,code) REFERENCES items,
 FOREIGN KEY(org,batch,offer) REFERENCES offers(org,batch,id)
);

CREATE INDEX candidates_page ON candidates(org,catalog,code,batch);
CREATE TABLE reviews (
 org text NOT NULL DEFAULT tenant(), request_id text NOT NULL, revision int NOT NULL,
 code text NOT NULL, offer text NOT NULL, verdict text NOT NULL, note text NOT NULL, actor text NOT NULL,
 created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,request_id,code,offer,revision),
 FOREIGN KEY(org,request_id,revision) REFERENCES revisions, FOREIGN KEY(org,offer) REFERENCES offers,
 FOREIGN KEY(org,actor) REFERENCES members
);

CREATE TABLE identities (
 org text NOT NULL DEFAULT tenant() REFERENCES organizations,
 code text NOT NULL, spec jsonb NOT NULL, supplier text NOT NULL, sku text NOT NULL, actor text NOT NULL,
 PRIMARY KEY(org,code,spec,supplier,sku), FOREIGN KEY(org,actor) REFERENCES members
);
