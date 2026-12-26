CREATE TABLE connectors (
 org text NOT NULL DEFAULT tenant(), login text NOT NULL, digest text NOT NULL, epoch int NOT NULL,
 created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,login), UNIQUE(org,digest), FOREIGN KEY(org,login) REFERENCES members
);
CREATE TABLE exports (
 org text NOT NULL DEFAULT tenant(), id text NOT NULL, request_id text NOT NULL, revision int NOT NULL,
 channel text NOT NULL CHECK(channel IN ('onec','file')), scenario text NOT NULL, actor text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,id), UNIQUE(org,scenario), FOREIGN KEY(org,actor) REFERENCES members,
 FOREIGN KEY(org,request_id,revision,scenario) REFERENCES scenarios(org,request_id,revision,id)
);
CREATE TABLE drafts (
 org text NOT NULL DEFAULT tenant(), id text NOT NULL, export_id text NOT NULL, supplier text NOT NULL,
 body jsonb NOT NULL, state text NOT NULL CHECK(state IN ('pending','failed','received','posted')),
 number text, issue text, updated timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,id), UNIQUE(org,export_id,supplier), FOREIGN KEY(org,export_id) REFERENCES exports
);
CREATE TABLE receipts (
 org text NOT NULL DEFAULT tenant(), draft text NOT NULL, number text NOT NULL, posted boolean NOT NULL,
 actor text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,draft), FOREIGN KEY(org,draft) REFERENCES drafts, FOREIGN KEY(org,actor) REFERENCES members
);
CREATE INDEX draft_queue ON drafts(org,updated) WHERE state='pending';
