CREATE TABLE acceptances (
 org text NOT NULL DEFAULT tenant(), id text NOT NULL, draft text NOT NULL, version int NOT NULL CHECK(version>0),
 actor text NOT NULL, note text NOT NULL, reference text NOT NULL, payload jsonb NOT NULL,
 actual numeric(18,2) NOT NULL CHECK(actual>=0), missing bigint NOT NULL CHECK(missing>=0),
 excess bigint NOT NULL CHECK(excess>=0), late int NOT NULL CHECK(late>=0),
 recorded timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,id), UNIQUE(org,draft,version), FOREIGN KEY(org,draft) REFERENCES receipts(org,draft),
 FOREIGN KEY(org,actor) REFERENCES members
);
CREATE TABLE arrivals (
 org text NOT NULL DEFAULT tenant(), acceptance text NOT NULL, code text NOT NULL, offer text NOT NULL,
 units bigint NOT NULL CHECK(units>=0), goods numeric(15,2) NOT NULL CHECK(goods>=0),
 delivery numeric(15,2) NOT NULL CHECK(delivery>=0), arrived date NOT NULL,
 PRIMARY KEY(org,acceptance,code,offer),
 FOREIGN KEY(org,acceptance) REFERENCES acceptances, FOREIGN KEY(org,offer) REFERENCES offers
);
CREATE INDEX fact_by_offer ON arrivals(org,offer,arrived DESC);
CREATE INDEX quotes_by_specification ON offers(org,(body->'spec'),(body->>'warehouse'));
CREATE INDEX by_request ON exports(org,request_id);
