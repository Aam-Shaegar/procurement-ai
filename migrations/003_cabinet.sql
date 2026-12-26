CREATE TABLE seen (
 org text NOT NULL DEFAULT tenant(), login text NOT NULL, request_id text NOT NULL,
 updated timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,login,request_id),
 FOREIGN KEY(org,login) REFERENCES members, FOREIGN KEY(org,request_id) REFERENCES requests
);
CREATE TABLE access_windows (
 org text NOT NULL DEFAULT tenant(), subject text NOT NULL, minute_slot bigint NOT NULL, hits int NOT NULL,
 PRIMARY KEY(org,subject)
);
CREATE INDEX request_order ON requests(org,updated DESC);
CREATE INDEX sessions_expiry ON sessions(org,expires);
CREATE INDEX jobs_request ON jobs(org,request_id,created DESC);
CREATE INDEX offers_sku ON offers(org,sku);
CREATE INDEX decision_by_scenario ON decisions(org,request_id,revision,created);
