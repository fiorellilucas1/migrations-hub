--liquibase formatted sql

-- Andamento do check: os passos que já terminaram enquanto ele roda, para a tela mostrar ao vivo. Coluna própria, e não
-- `result`: quem lê `result` conta que ele só existe no check terminado.

--changeset hub:0038-check-progress
--comment: hub.check_runs.progress
--rollback ALTER TABLE hub.check_runs DROP COLUMN progress;
ALTER TABLE hub.check_runs ADD COLUMN progress jsonb;
COMMENT ON COLUMN hub.check_runs.progress IS
    'Passos já terminados do check que está rodando ([{name, status, seconds}]). Nulo na fila e depois que ele termina.';
