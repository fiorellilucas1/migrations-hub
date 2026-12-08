--
-- PostgreSQL database dump
--

\restrict oMFzcEVXhkufNCO1sl9jaFKcoEOh6mFbdJ2YphW6bjpUqIkP83LYd4Sk4ERlTTl

-- Dumped from database version 16.16 (Debian 16.16-1.pgdg13+1)
-- Dumped by pg_dump version 16.16 (Debian 16.16-1.pgdg13+1)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: iam; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA iam;


--
-- Name: f_up(); Type: FUNCTION; Schema: iam; Owner: -
--

CREATE FUNCTION iam.f_up() RETURNS trigger
    LANGUAGE plpgsql
    AS $$ BEGIN
-- comentário dentro da função
RETURN NEW; END $$;


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: member; Type: TABLE; Schema: iam; Owner: -
--

CREATE TABLE iam.member (
    id bigint NOT NULL,
    name text DEFAULT 'x'::text NOT NULL,
    email character varying(255)
);


--
-- Name: member_id_seq; Type: SEQUENCE; Schema: iam; Owner: -
--

ALTER TABLE iam.member ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME iam.member_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);


--
-- Name: member_login; Type: TABLE; Schema: iam; Owner: -
--

CREATE TABLE iam.member_login (
    id integer NOT NULL,
    member_id bigint NOT NULL,
    at timestamp with time zone DEFAULT now()
);


--
-- Name: member_login_id_seq; Type: SEQUENCE; Schema: iam; Owner: -
--

CREATE SEQUENCE iam.member_login_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--
-- Name: member_login_id_seq; Type: SEQUENCE OWNED BY; Schema: iam; Owner: -
--

ALTER SEQUENCE iam.member_login_id_seq OWNED BY iam.member_login.id;


--
-- Name: v_members; Type: VIEW; Schema: iam; Owner: -
--

CREATE VIEW iam.v_members AS
 SELECT id,
    name
   FROM iam.member;


--
-- Name: member_login id; Type: DEFAULT; Schema: iam; Owner: -
--

ALTER TABLE ONLY iam.member_login ALTER COLUMN id SET DEFAULT nextval('iam.member_login_id_seq'::regclass);


--
-- Name: member_login member_login_pkey; Type: CONSTRAINT; Schema: iam; Owner: -
--

ALTER TABLE ONLY iam.member_login
    ADD CONSTRAINT member_login_pkey PRIMARY KEY (id);


--
-- Name: member member_pkey; Type: CONSTRAINT; Schema: iam; Owner: -
--

ALTER TABLE ONLY iam.member
    ADD CONSTRAINT member_pkey PRIMARY KEY (id);


--
-- Name: ix_login_member; Type: INDEX; Schema: iam; Owner: -
--

CREATE INDEX ix_login_member ON iam.member_login USING btree (member_id);


--
-- Name: member trg_up; Type: TRIGGER; Schema: iam; Owner: -
--

CREATE TRIGGER trg_up BEFORE UPDATE ON iam.member FOR EACH ROW EXECUTE FUNCTION iam.f_up();


--
-- Name: member_login member_login_member_id_fkey; Type: FK CONSTRAINT; Schema: iam; Owner: -
--

ALTER TABLE ONLY iam.member_login
    ADD CONSTRAINT member_login_member_id_fkey FOREIGN KEY (member_id) REFERENCES iam.member(id);


--
-- PostgreSQL database dump complete
--

\unrestrict oMFzcEVXhkufNCO1sl9jaFKcoEOh6mFbdJ2YphW6bjpUqIkP83LYd4Sk4ERlTTl

