ALTER TABLE requests ADD COLUMN pilot_date date;
ALTER TABLE requests ADD CONSTRAINT pilot_has_no_order CHECK (
    pilot_date IS NULL OR (pilot_date >= DATE '1900-01-01' AND phase IN ('import','review','ready') AND selected IS NULL)
);
CREATE FUNCTION keep_pilot_date() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.pilot_date IS DISTINCT FROM NEW.pilot_date THEN
        RAISE EXCEPTION 'Дата разбора неизменна';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER immutable_pilot_date BEFORE UPDATE OF pilot_date ON requests
    FOR EACH ROW EXECUTE FUNCTION keep_pilot_date();
