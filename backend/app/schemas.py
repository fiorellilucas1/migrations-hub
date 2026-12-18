"""Formato das requisições HTTP de entrada (espelha api/openapi.yaml)."""
from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from .generation import title_has_slug
from .jira_api import parse_ref

ScopeStr = Annotated[str, Field(pattern=r"^[a-z0-9_-]+(:(dev|stg|prod))?$")]


def _check_title(title: str) -> str:
    if not title_has_slug(title):
        raise ValueError("O título precisa ter letras ou números.")
    return title


TitleStr = Annotated[str, Field(min_length=1, pattern=r"\S"), AfterValidator(_check_title)]
# Demanda do Jira: a chave (DB-312) ou o link dela, colado do Jira. Vira a chave, em maiúsculas.
JiraKey = Annotated[str, BeforeValidator(lambda v: (parse_ref(v) or v) if isinstance(v, str) else v),
                    Field(pattern=r"^[A-Za-z][A-Za-z0-9_]+-[0-9]+$", max_length=64), AfterValidator(str.upper)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ColumnDef(Strict):
    name: str
    data_type: str
    nullable: bool = True
    default: str | None = None
    primary_key: bool = False


class CreateTableOp(Strict):
    type: Literal["create_table"]
    table: str
    columns: list[ColumnDef] = Field(min_length=1)


class AddColumnOp(Strict):
    type: Literal["add_column"]
    table: str
    column: ColumnDef


Columns = Annotated[list[str], Field(min_length=1)]


class CreateIndexOp(Strict):
    type: Literal["create_index"]
    table: str
    columns: Columns
    name: str
    unique: bool = False


class AddForeignKeyOp(Strict):
    type: Literal["add_foreign_key"]
    table: str
    columns: Columns
    references_table: str
    references_columns: Columns
    name: str


class AddUniqueOp(Strict):
    type: Literal["add_unique"]
    table: str
    columns: Columns
    name: str


class AddPrimaryKeyOp(Strict):
    type: Literal["add_primary_key"]
    table: str
    columns: Columns
    name: str


class SetNotNullOp(Strict):
    type: Literal["set_not_null"]
    table: str
    column: str


class DropNotNullOp(Strict):
    type: Literal["drop_not_null"]
    table: str
    column: str


class SetDefaultOp(Strict):
    type: Literal["set_default"]
    table: str
    column: str
    default: str


class RenameColumnOp(Strict):
    type: Literal["rename_column"]
    table: str
    column: str
    new_name: str


class RenameTableOp(Strict):
    type: Literal["rename_table"]
    table: str
    new_name: str


class CreateSequenceOp(Strict):
    type: Literal["create_sequence"]
    sequence: str
    start: int | None = None
    increment: int | None = None


class RenameSequenceOp(Strict):
    type: Literal["rename_sequence"]
    sequence: str
    new_name: str


Operation = Annotated[Union[CreateTableOp, AddColumnOp, CreateIndexOp, AddForeignKeyOp, AddUniqueOp, AddPrimaryKeyOp,
                            SetNotNullOp, DropNotNullOp, SetDefaultOp, RenameColumnOp, RenameTableOp,
                            CreateSequenceOp, RenameSequenceOp], Field(discriminator="type")]


class GuidedInput(Strict):
    operations: list[Operation] = Field(min_length=1)


class SqlInput(Strict):
    sql: str = Field(min_length=1)
    rollback_sql: str = Field(min_length=1)


Input = Union[GuidedInput, SqlInput]


def check_mode(mode: str, value: Input) -> None:
    expected = GuidedInput if mode == "guided" else SqlInput
    if not isinstance(value, expected):
        raise ValueError(f"input não combina com mode '{mode}'")


class RequestCreate(Strict):
    title: TitleStr
    mode: Literal["guided", "sql"]
    scope: ScopeStr
    input: Input
    # demanda do Jira: obrigatória quando o Jira está ligado no hub (a rota confere); o hub confere que existe
    jira_issue: JiraKey | None = None

    @model_validator(mode="after")
    def _mode_matches(self):
        check_mode(self.mode, self.input)
        return self


class RequestUpdate(Strict):
    title: TitleStr | None = None
    scope: ScopeStr | None = None
    input: Input | None = None
    jira_issue: JiraKey | None = None  # troca a demanda; ausente mantém; null só tira com o Jira desligado

    @model_validator(mode="after")
    def _not_empty(self):
        if self.title is None and self.scope is None and self.input is None and "jira_issue" not in self.model_fields_set:
            raise ValueError("envie pelo menos um campo")
        return self

    def changes_file(self) -> bool:
        """Se a correção muda o arquivo gerado (título, escopo ou entrada). Só trocar a demanda não muda."""
        return self.title is not None or self.scope is not None or self.input is not None


class DecisionCreate(Strict):
    decision: Literal["approved", "rejected"]
    reason: TitleStr  # obrigatório e não pode ser só espaço
    acknowledge_irreversible: bool = False


class DriftFixDecision(Strict):
    """Decisão do DBA sobre uma correção de drift. Recusar pede motivo."""
    decision: Literal["approved", "rejected"]
    reason: str | None = None


class DriftKeep(Strict):
    """Manter no banco o que mudou fora do hub: vira uma requisição. A demanda do Jira é opcional."""
    jira_issue: JiraKey | None = None


class DeploymentCreate(Strict):
    """Aplicar num banco tudo o que vale para ele até a versão `to_version`, em ordem."""
    target_database_id: int
    to_version: int = Field(ge=1)
    # Só DBA: aplicar mesmo fora da ordem de promoção (ambiente ou onda anterior sem a versão). Fica no deploy.
    override_reason: str | None = Field(default=None, min_length=1, max_length=1000, pattern=r"\S")


class RollbackCreate(Strict):
    """Voltar o banco até a versão `to_version`: desfaz as aplicadas acima dela, da maior para a menor."""
    to_version: int = Field(ge=0)


class TargetMove(Strict):
    """Em que versão o banco deve ficar, o par WL.X: até onde vai cada linha. 0: nada da linha."""
    whitelabel: int = Field(ge=0)
    client: int = Field(ge=0)
    # Só DBA: aplicar mesmo fora da ordem de promoção. Fica no deploy.
    override_reason: str | None = Field(default=None, min_length=1, max_length=1000, pattern=r"\S")


class UserChange(Strict):
    """Mudança de um usuário na tela Gestão. Só os campos enviados mudam.

    Trocar o `cargo` (ou o `role`, que vale como o cargo fixo dele) aplica as permissões do cargo; os campos
    enviados junto valem por cima delas.
    """
    id: int
    role: Literal["viewer", "dev", "dba"] | None = None
    cargo: str | None = Field(default=None, max_length=40)
    can_create: bool | None = None
    can_merge: bool | None = None
    can_approve: bool | None = None
    can_self_approve: bool | None = None
    can_deploy_dev: bool | None = None
    can_deploy_stg: bool | None = None
    can_deploy_prod: bool | None = None
    can_manage_users: bool | None = None
    is_active: bool | None = None


class UsersPatch(Strict):
    changes: list[UserChange] = Field(min_length=1, max_length=200)


class CargoFlags(Strict):
    can_create: bool | None = None
    can_approve: bool | None = None
    can_self_approve: bool | None = None
    can_merge: bool | None = None
    can_deploy_dev: bool | None = None
    can_deploy_stg: bool | None = None
    can_deploy_prod: bool | None = None


CargoName = Annotated[str, Field(min_length=1, max_length=40, pattern=r"\S")]


class CargoCreate(CargoFlags):
    """Cargo novo. Sem as permissões, parte das do cargo fixo do mesmo acesso (`base`)."""
    name: CargoName
    base: Literal["viewer", "dev", "dba"]


class CargoPatch(CargoFlags):
    """Mudar um cargo: o nome (só dos criados) e as permissões. Vale para todo mundo que tem o cargo."""
    name: CargoName | None = None


# --- Linter (Gestão → Linter) -----------------------------------------------------------------------------------

LintLevel = Literal["off", "warning", "error"]


class LintLevelChange(Strict):
    key: str = Field(max_length=80)
    level: LintLevel


class LintLevelsPatch(Strict):
    """Níveis mudados na tela, das regras prontas e das da casa. Tudo ou nada."""
    changes: list[LintLevelChange] = Field(min_length=1, max_length=500)


class HouseRuleIn(Strict):
    """Regra da casa. Montada na tela: `kind` e `params`, e o nome sai sozinho. De expressão regular (`name`, `require`,
    `forbid`): `name` e `pattern`, em que `{tabela}` vira o nome da tabela do objeto."""
    name: str = Field(default="", max_length=80)
    target: Literal["table", "column", "constraint", "index", "primary_key", "foreign_key", "unique", "check", "view", "function",
                    "trigger_function", "procedure", "trigger", "schema", "sequence", "type", "any"]
    kind: Literal["name", "require", "forbid", "columns", "has_pk", "has_comment", "format", "type_by_name", "no_types",
                  "named", "blocks", "no_blocks", "no_star"]
    params: dict[str, Any] | None = None
    pattern: str = Field(default="", max_length=500)
    message: str = Field(default="", max_length=300)
    level: LintLevel = "warning"


class HouseRuleTest(Strict):
    rule: HouseRuleIn
    sql: str = Field(min_length=1, max_length=100_000)


class HouseRuleExample(Strict):
    target: str = Field(max_length=20)
    kind: str = Field(max_length=20)
    params: dict[str, Any]


class LintReview(Strict):
    """O que conferir nos padrões do time: o SQL ou as operações guiadas (vazio devolve só as regras)."""
    sql: str | None = Field(default=None, max_length=1_000_000)
    operations: list[Operation] | None = None

    @model_validator(mode="after")
    def _one(self):
        if (self.sql is None) == (self.operations is None):
            raise ValueError("envie sql ou operations, um dos dois")
        return self
