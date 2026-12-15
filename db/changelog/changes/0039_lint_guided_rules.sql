--liquibase formatted sql

-- Regras da casa montadas na tela (Gestão → Linter), sem expressão regular: kind diz o que conferir e params, com o quê
-- (app/runner/house.py). As de expressão continuam valendo, com params nulo.
--
-- As sugestões do 0037 que ninguém reescreveu viram regras montadas, com o mesmo nível que tinham.

--changeset hub:0039-lint-guided-rules
--comment: hub.lint_house_rules.params e os tipos de conferência sem expressão regular
--rollback DELETE FROM hub.lint_house_rules WHERE params IS NOT NULL;
--rollback ALTER TABLE hub.lint_house_rules DROP CONSTRAINT ck_lint_house_rules_name, DROP CONSTRAINT ck_lint_house_rules_target, DROP CONSTRAINT ck_lint_house_rules_kind, DROP CONSTRAINT ck_lint_house_rules_pattern;
--rollback UPDATE hub.lint_house_rules SET name = left(name, 80);
--rollback ALTER TABLE hub.lint_house_rules ADD CONSTRAINT ck_lint_house_rules_name CHECK (length(btrim(name)) BETWEEN 1 AND 80), ADD CONSTRAINT ck_lint_house_rules_target CHECK (target IN ('table', 'column', 'index', 'primary_key', 'foreign_key', 'unique', 'check', 'view', 'function', 'trigger_function', 'procedure', 'trigger', 'schema', 'sequence', 'type', 'any')), ADD CONSTRAINT ck_lint_house_rules_kind CHECK (kind IN ('name', 'require', 'forbid')), ADD CONSTRAINT ck_lint_house_rules_pattern CHECK (length(pattern) BETWEEN 1 AND 500);
--rollback ALTER TABLE hub.lint_house_rules DROP COLUMN params;
ALTER TABLE hub.lint_house_rules
    ADD COLUMN params jsonb,
    DROP CONSTRAINT ck_lint_house_rules_name,
    DROP CONSTRAINT ck_lint_house_rules_target,
    DROP CONSTRAINT ck_lint_house_rules_kind,
    DROP CONSTRAINT ck_lint_house_rules_pattern;

UPDATE hub.lint_house_rules r
   SET kind = s.kind, params = s.params::jsonb, pattern = '', message = '', name = s.name
  FROM (VALUES
    ('casa-tabela-snake-case', '[a-z][a-z0-9_]*', 'format', '{"prefixes": [], "with_table": false}', 'Nome de tabela em minúsculas e _'),
    ('casa-coluna-snake-case', '[a-z][a-z0-9_]*', 'format', '{"prefixes": [], "with_table": false}', 'Nome de coluna em minúsculas e _'),
    ('casa-indice-prefixo', '(ix|uq)_{tabela}_[a-z0-9_]+', 'format', '{"prefixes": ["ix", "uq"], "with_table": true}', 'Nome de índice começa com ix_ ou uq_ e a tabela'),
    ('casa-pk-prefixo', 'pk_{tabela}|{tabela}_pkey', 'format', '{"prefixes": ["pk"], "with_table": true}', 'Nome de chave primária começa com pk_ e a tabela'),
    ('casa-fk-prefixo', 'fk_{tabela}_[a-z0-9_]+', 'format', '{"prefixes": ["fk"], "with_table": true}', 'Nome de chave estrangeira começa com fk_ e a tabela'),
    ('casa-uq-prefixo', 'uq_{tabela}_[a-z0-9_]+', 'format', '{"prefixes": ["uq"], "with_table": true}', 'Nome de restrição única começa com uq_ e a tabela'),
    ('casa-ck-prefixo', 'ck_{tabela}_[a-z0-9_]+', 'format', '{"prefixes": ["ck"], "with_table": true}', 'Nome de check começa com ck_ e a tabela'),
    ('casa-view-prefixo', 'vw_[a-z0-9_]+', 'format', '{"prefixes": ["vw"], "with_table": false}', 'Nome de view começa com vw_'),
    ('casa-view-sem-asterisco', 'SELECT\s+\*', 'no_star', '{}', 'Nenhuma view pode usar SELECT *'),
    ('casa-function-prefixo', 'fn_[a-z0-9_]+', 'format', '{"prefixes": ["fn"], "with_table": false}', 'Nome de function começa com fn_'),
    ('casa-function-search-path', 'SET search_path', 'blocks', '{"items": ["search_path"]}', 'Toda function precisa ter search_path fixo'),
    ('casa-function-exception', 'EXCEPTION WHEN', 'blocks', '{"items": ["exception"]}', 'Toda function precisa ter bloco EXCEPTION'),
    ('casa-procedure-prefixo', 'sp_[a-z0-9_]+', 'format', '{"prefixes": ["sp"], "with_table": false}', 'Nome de procedure começa com sp_'),
    ('casa-trigger-prefixo', 'trg_{tabela}_[a-z0-9_]+', 'format', '{"prefixes": ["trg"], "with_table": true}', 'Nome de trigger começa com trg_ e a tabela'),
    ('casa-sem-grant-public', '^GRANT .* TO PUBLIC', 'no_blocks', '{"items": ["grant_public"]}', 'Nenhum comando pode ter GRANT para PUBLIC')
  ) AS s (key, pattern, kind, params, name)
 WHERE r.key = s.key AND r.pattern = s.pattern
   AND NOT EXISTS (SELECT 1 FROM hub.lint_house_rules o WHERE o.name = s.name AND o.key <> s.key);

ALTER TABLE hub.lint_house_rules
    ADD CONSTRAINT ck_lint_house_rules_name CHECK (length(btrim(name)) BETWEEN 1 AND 300),
    ADD CONSTRAINT ck_lint_house_rules_target CHECK (target IN (
        'table', 'column', 'constraint', 'index', 'primary_key', 'foreign_key', 'unique', 'check', 'view', 'function',
        'trigger_function', 'procedure', 'trigger', 'schema', 'sequence', 'type', 'any')),
    ADD CONSTRAINT ck_lint_house_rules_kind CHECK (kind IN (
        'name', 'require', 'forbid', 'columns', 'has_pk', 'has_comment', 'format', 'type_by_name', 'no_types', 'named',
        'blocks', 'no_blocks', 'no_star')),
    -- Ou é de expressão (pattern), ou é montada na tela (params): nunca as duas.
    ADD CONSTRAINT ck_lint_house_rules_pattern CHECK (
        (kind IN ('name', 'require', 'forbid') AND params IS NULL AND length(pattern) BETWEEN 1 AND 500)
        OR (kind NOT IN ('name', 'require', 'forbid') AND params IS NOT NULL AND pattern = ''));
COMMENT ON COLUMN hub.lint_house_rules.params IS
    'O que a regra montada na tela confere, conforme o kind: colunas, tipos, prefixos ou itens. Nulo nas de expressão regular.';
