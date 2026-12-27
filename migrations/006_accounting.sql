CREATE TABLE contracts (
 org text NOT NULL DEFAULT tenant() REFERENCES organizations,
 effective date NOT NULL CHECK(extract(day from effective)=1),
 name text NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 100),
 allowance int NOT NULL CHECK(allowance BETWEEN 0 AND 100000000),
 monthly numeric(15,2) NOT NULL CHECK(monthly>=0),
 setup numeric(15,2) NOT NULL CHECK(setup>=0),
 reference text NOT NULL, recorded timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,effective), UNIQUE(org,reference)
);
CREATE UNIQUE INDEX one_setup_fee ON contracts(org) WHERE setup>0;

CREATE TABLE usage_entries (
 org text NOT NULL DEFAULT tenant(), job text NOT NULL, period date NOT NULL,
 lines int NOT NULL CHECK(lines>=0), recorded timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,job), FOREIGN KEY(org,job) REFERENCES jobs
);
CREATE INDEX usage_by_month ON usage_entries(org,period);

CREATE TABLE notices (
 org text NOT NULL DEFAULT tenant(), login text NOT NULL, event bigint NOT NULL, seen timestamptz,
 PRIMARY KEY(org,login,event), FOREIGN KEY(org,event) REFERENCES events, FOREIGN KEY(org,login) REFERENCES members
);
CREATE INDEX unread ON notices(org,login,event DESC) WHERE seen IS NULL;
CREATE INDEX to_send ON outbox(org,event) WHERE sent IS NULL;
CREATE INDEX by_kind ON events(org,kind,recorded DESC);
