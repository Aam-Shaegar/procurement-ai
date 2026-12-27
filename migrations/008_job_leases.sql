ALTER TABLE jobs ADD COLUMN max_attempt int NOT NULL DEFAULT 3 CHECK(max_attempt>0);
UPDATE jobs SET max_attempt=attempt+3 WHERE attempt>=3;
CREATE INDEX lease_expiry ON jobs(org,kind,lease) WHERE state='running';
