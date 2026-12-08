CREATE SCHEMA iam;
CREATE TABLE iam.member (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name text NOT NULL DEFAULT 'x', email varchar(255));
CREATE TABLE iam.member_login (id serial PRIMARY KEY, member_id bigint NOT NULL REFERENCES iam.member(id), at timestamptz DEFAULT now());
CREATE INDEX ix_login_member ON iam.member_login(member_id);
CREATE VIEW iam.v_members AS SELECT id, name FROM iam.member;
CREATE FUNCTION iam.f_up() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
-- comentário dentro da função
RETURN NEW; END $$;
CREATE TRIGGER trg_up BEFORE UPDATE ON iam.member FOR EACH ROW EXECUTE FUNCTION iam.f_up();
