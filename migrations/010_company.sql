ALTER TABLE organizations
 ADD COLUMN config_version int NOT NULL DEFAULT 1 CHECK(config_version>0),
 ADD COLUMN preferences jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(preferences)='object');
