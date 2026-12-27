ALTER TABLE enrollments ADD COLUMN recovery_epoch int CHECK (recovery_epoch>0);
DROP INDEX initial_enrollment;
CREATE UNIQUE INDEX initial_enrollment ON enrollments(org) WHERE issuer IS NULL AND recovery_epoch IS NULL;
CREATE INDEX enrollment_issuer ON enrollments(org,issuer) WHERE issuer IS NOT NULL;
