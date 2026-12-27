-- Um usuário de login por serviço, todos membros do hub_app (quem é dono do banco é só o hub-migrate e o hub-seed).
-- Roda a cada `up`, pelo serviço hub-roles, depois do hub-migrate. Idempotente: a senha acompanha o .env.
\set ON_ERROR_STOP on
\getenv api_pw HUB_API_DB_PASSWORD
\getenv publisher_pw HUB_PUBLISHER_DB_PASSWORD
\getenv checker_pw HUB_CHECKER_DB_PASSWORD
\getenv deployer_pw HUB_DEPLOYER_DB_PASSWORD
\getenv notifier_pw HUB_NOTIFIER_DB_PASSWORD

SELECT format('CREATE ROLE %I LOGIN IN ROLE hub_app', r)
  FROM unnest(ARRAY['hub_api', 'hub_publisher', 'hub_checker', 'hub_deployer', 'hub_notifier']) AS r
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r)
\gexec

ALTER ROLE hub_api PASSWORD :'api_pw';
ALTER ROLE hub_publisher PASSWORD :'publisher_pw';
ALTER ROLE hub_checker PASSWORD :'checker_pw';
ALTER ROLE hub_deployer PASSWORD :'deployer_pw';
ALTER ROLE hub_notifier PASSWORD :'notifier_pw';
