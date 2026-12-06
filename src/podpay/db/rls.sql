-- Row-level security per operator (Postgres, production). Draft: apply after create_all.
-- The API sets `SET app.operator_id = '<id>'` per request from the authenticated user.
-- Tables that carry operator_id directly:
ALTER TABLE operator ENABLE ROW LEVEL SECURITY;
CREATE POLICY operator_isolation ON operator USING (id = current_setting('app.operator_id')::int);

ALTER TABLE trip ENABLE ROW LEVEL SECURITY;
CREATE POLICY trip_isolation ON trip USING (operator_id = current_setting('app.operator_id')::int);

ALTER TABLE shipper ENABLE ROW LEVEL SECURITY;
CREATE POLICY shipper_isolation ON shipper USING (operator_id = current_setting('app.operator_id')::int);

ALTER TABLE vehicle ENABLE ROW LEVEL SECURITY;
CREATE POLICY vehicle_isolation ON vehicle USING (operator_id = current_setting('app.operator_id')::int);

ALTER TABLE driver ENABLE ROW LEVEL SECURITY;
CREATE POLICY driver_isolation ON driver USING (operator_id = current_setting('app.operator_id')::int);

ALTER TABLE compliance_doc ENABLE ROW LEVEL SECURITY;
CREATE POLICY compliance_isolation ON compliance_doc USING (operator_id = current_setting('app.operator_id')::int);

-- Child tables (document, evidence, bill, deduction, message ...) are reached through trip_id or
-- shipper_id; production adds operator_id to each and the same policy (TODO before multi-tenant).
