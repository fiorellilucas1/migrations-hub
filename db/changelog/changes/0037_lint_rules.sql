--liquibase formatted sql

-- Linter configurável (Gestão → Linter). O gestor muda o nível das regras prontas (Squawk e irreversible) e cria as
-- regras da casa: nome de objeto, trecho obrigatório e trecho proibido.
--
-- As regras prontas ficam no código (app/lint_rules.py), com o nível de fábrica; hub.lint_levels só guarda o que
-- alguém mudou. Valem para os próximos checks: os achados de cada check já ficam gravados com o nível da hora.

--changeset hub:0037-lint-rules
--comment: hub.lint_levels, hub.lint_house_rules e hub.lint_rule_changes
--rollback DROP TABLE hub.lint_rule_changes;
--rollback DROP TABLE hub.lint_house_rules;
--rollback DROP TABLE hub.lint_levels;
CREATE TABLE hub.lint_levels (
    rule_key    text        NOT NULL,
    level       text        NOT NULL,
    updated_by  bigint,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_lint_levels PRIMARY KEY (rule_key),
    CONSTRAINT fk_lint_levels_updated_by FOREIGN KEY (updated_by) REFERENCES hub.users (id),
    CONSTRAINT ck_lint_levels_level CHECK (level IN ('off', 'warning', 'error')),
    -- É a irreversible que pede a confirmação do DBA em DROP e TRUNCATE.
    CONSTRAINT ck_lint_levels_irreversible_on CHECK (rule_key <> 'irreversible' OR level <> 'off')
);
COMMENT ON TABLE hub.lint_levels IS 'Nível das regras prontas do linter que o gestor mudou. Sem linha, vale o de fábrica (app/lint_rules.py).';

CREATE TABLE hub.lint_house_rules (
    key         text        NOT NULL,
    name        text        NOT NULL,
    target      text        NOT NULL,
    kind        text        NOT NULL,
    pattern     text        NOT NULL,
    message     text        NOT NULL DEFAULT '',
    level       text        NOT NULL DEFAULT 'warning',
    updated_by  bigint,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_lint_house_rules PRIMARY KEY (key),
    CONSTRAINT uq_lint_house_rules_name UNIQUE (name),
    CONSTRAINT fk_lint_house_rules_updated_by FOREIGN KEY (updated_by) REFERENCES hub.users (id),
    CONSTRAINT ck_lint_house_rules_key CHECK (key ~ '^casa-[a-z0-9-]{1,60}$'),
    CONSTRAINT ck_lint_house_rules_name CHECK (length(btrim(name)) BETWEEN 1 AND 80),
    CONSTRAINT ck_lint_house_rules_target CHECK (target IN (
        'table', 'column', 'index', 'primary_key', 'foreign_key', 'unique', 'check', 'view', 'function',
        'trigger_function', 'procedure', 'trigger', 'schema', 'sequence', 'type', 'any')),
    CONSTRAINT ck_lint_house_rules_kind CHECK (kind IN ('name', 'require', 'forbid')),
    CONSTRAINT ck_lint_house_rules_pattern CHECK (length(pattern) BETWEEN 1 AND 500),
    CONSTRAINT ck_lint_house_rules_message CHECK (length(message) <= 300),
    CONSTRAINT ck_lint_house_rules_level CHECK (level IN ('off', 'warning', 'error'))
);
COMMENT ON TABLE hub.lint_house_rules IS 'Regras da casa do linter: padrão de nome, trecho obrigatório e trecho proibido, por tipo de objeto.';
COMMENT ON COLUMN hub.lint_house_rules.pattern IS 'Expressão regular (Python). Em name, o nome inteiro tem que bater; {tabela} vira o nome da tabela do objeto.';

CREATE TABLE hub.lint_rule_changes (
    id          bigint      GENERATED ALWAYS AS IDENTITY,
    rule_key    text        NOT NULL,
    old         jsonb,
    new         jsonb,
    changed_by  bigint      NOT NULL,
    changed_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_lint_rule_changes PRIMARY KEY (id),
    CONSTRAINT fk_lint_rule_changes_changed_by FOREIGN KEY (changed_by) REFERENCES hub.users (id),
    CONSTRAINT ck_lint_rule_changes_something CHECK (old IS NOT NULL OR new IS NOT NULL)
);
COMMENT ON TABLE hub.lint_rule_changes IS 'Histórico do linter: old nulo é regra criada, new nulo é regra apagada.';

-- Sugestões, todas desligadas: nada muda até o gestor ajustar e ligar. A chave primária aceita também
-- <tabela>_pkey, que é o nome que o Liquibase dá nas tabelas do modo guiado.
INSERT INTO hub.lint_house_rules (key, name, target, kind, pattern, message, level) VALUES
    ('casa-tabela-snake-case',   'Tabela em snake_case',          'table',            'name',    '[a-z][a-z0-9_]*',               'Use minúsculas, números e _.', 'off'),
    ('casa-coluna-snake-case',   'Coluna em snake_case',          'column',           'name',    '[a-z][a-z0-9_]*',               'Use minúsculas, números e _.', 'off'),
    ('casa-indice-prefixo',      'Índice com prefixo e tabela',   'index',            'name',    '(ix|uq)_{tabela}_[a-z0-9_]+',   'Use ix_ (ou uq_ se for único), a tabela e as colunas.', 'off'),
    ('casa-pk-prefixo',          'Nome da chave primária',        'primary_key',      'name',    'pk_{tabela}|{tabela}_pkey',     'Use pk_ e a tabela.', 'off'),
    ('casa-fk-prefixo',          'Nome da chave estrangeira',     'foreign_key',      'name',    'fk_{tabela}_[a-z0-9_]+',        'Use fk_, a tabela e a coluna.', 'off'),
    ('casa-uq-prefixo',          'Nome da restrição única',       'unique',           'name',    'uq_{tabela}_[a-z0-9_]+',        'Use uq_, a tabela e as colunas.', 'off'),
    ('casa-ck-prefixo',          'Nome do check',                 'check',            'name',    'ck_{tabela}_[a-z0-9_]+',        'Use ck_, a tabela e o que confere.', 'off'),
    ('casa-view-prefixo',        'Prefixo de view',               'view',             'name',    'vw_[a-z0-9_]+',                 'Use vw_ no começo.', 'off'),
    ('casa-view-sem-asterisco',  'View sem SELECT *',             'view',             'forbid',  'SELECT\s+\*',                   'Liste as colunas.', 'off'),
    ('casa-function-prefixo',    'Prefixo de function',           'function',         'name',    'fn_[a-z0-9_]+',                 'Use fn_ no começo.', 'off'),
    ('casa-function-search-path', 'Function com search_path fixo', 'function',        'require', 'SET search_path',               'Fixe o search_path na function.', 'off'),
    ('casa-function-exception',  'Function trata exceção',        'function',         'require', 'EXCEPTION WHEN',                'Inclua o bloco EXCEPTION.', 'off'),
    ('casa-procedure-prefixo',   'Prefixo de procedure',          'procedure',        'name',    'sp_[a-z0-9_]+',                 'Use sp_ no começo.', 'off'),
    ('casa-trigger-prefixo',     'Trigger com prefixo e tabela',  'trigger',          'name',    'trg_{tabela}_[a-z0-9_]+',       'Use trg_, a tabela e o evento.', 'off'),
    ('casa-sem-grant-public',    'Sem GRANT para PUBLIC',         'any',              'forbid',  '^GRANT .* TO PUBLIC',           'Dê a permissão a um papel específico.', 'off');

GRANT SELECT, INSERT, UPDATE, DELETE ON hub.lint_levels, hub.lint_house_rules TO hub_app;
GRANT SELECT, INSERT ON hub.lint_rule_changes TO hub_app;
