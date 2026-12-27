CREATE TABLE enrollments (
 org text NOT NULL DEFAULT tenant(),
 login text NOT NULL,
 digest text NOT NULL,
 issuer text,
 issuer_epoch int,
 roles text[] NOT NULL CHECK (cardinality(roles)>0),
 max_amount numeric(16,2) NOT NULL CHECK (max_amount>=0),
 category text NOT NULL,
 expires timestamptz NOT NULL,
 created timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(org,login),
 UNIQUE(org,digest),
 CHECK ((issuer IS NULL)=(issuer_epoch IS NULL))
);
CREATE UNIQUE INDEX initial_enrollment ON enrollments(org) WHERE issuer IS NULL;
CREATE INDEX enrollment_expiry ON enrollments(org,expires);
