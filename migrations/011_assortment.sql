ALTER TABLE organizations
 ADD COLUMN assortment jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(assortment)='object');

ALTER TABLE requests
 ADD COLUMN category text NOT NULL DEFAULT 'fasteners',
 ADD COLUMN company_name text,
 ADD COLUMN definition jsonb,
 ADD CONSTRAINT request_category CHECK(
   (category='fasteners' AND definition IS NULL) OR
   (category<>'fasteners' AND definition IS NOT NULL AND definition ? 'code' AND definition->>'code'=category)
 );

ALTER TABLE templates ADD COLUMN category text NOT NULL DEFAULT 'fasteners';
ALTER TABLE templates DROP CONSTRAINT templates_pkey;
ALTER TABLE templates ADD PRIMARY KEY(org,supplier,category,version);
