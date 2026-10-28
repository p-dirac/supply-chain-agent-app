-- Run once, as the postgres superuser, to create the app's database and
-- login role. On Windows this is normally done via psql.exe (installed
-- alongside PostgreSQL), see scripts/Init-Database.ps1, which runs this
-- file for you. Table creation itself is handled by SQLAlchemy
-- (Base.metadata.create_all, called on FastAPI startup), this script
-- only needs to exist once per machine.

DO
$$
BEGIN
   IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'scm_user') THEN
      CREATE ROLE scm_user LOGIN PASSWORD 'scm_pass';
   END IF;
END
$$;

SELECT 'CREATE DATABASE supply_chain OWNER scm_user'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'supply_chain')\gexec

GRANT ALL PRIVILEGES ON DATABASE supply_chain TO scm_user;
