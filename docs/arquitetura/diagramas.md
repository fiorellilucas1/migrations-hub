# Tela Diagramas

A tela **Diagramas** (qualquer papel) mostra as tabelas e as FKs de cada escopo cadastrado em Gestão → Escopos. Como usar
está em [Uso](../uso.md#diagramas); aqui está de onde vêm os dados e como o desenho é feito.

## De onde vêm os dados

Não há coletor, fila nem banco próprio: a tela lê o estado do schema que o [checker](checker.md) já grava em
`scope.scope_schema` (a v0 do escopo + as versões que valem para ele), por `GET /scopes` e `GET /scopes/{escopo}/schema`.

- **Quando atualiza:** a cada versão nova da `main`, quando o escopo troca de v0 e uma vez por dia
  (`HUB_DIAGRAM_INTERVAL_HOURS`, padrão 24; 0 desliga só a rotina diária). O checker faz isso com a fila de checks vazia,
  e só a instância principal faz: ver [Estado do schema](filas.md#estado-do-schema-hub-checker).
- **O que não aparece:** requisição sem merge, e o que foi mudado direto num banco de destino (isso é o drift). O hub não
  conecta em banco de destino para desenhar.
- **Só FK que existe no banco:** nenhuma ligação é deduzida pelo nome da coluna. As de auditoria (`created_by`,
  `updated_by`, `deleted_by`) ficam fora do desenho, e os detalhes da tabela dizem quantas são.
- **Exclusivas do cliente:** o front compara com o schema do whitelabel; os detalhes da tabela
  dizem quando ela só existe no cliente, e dá para mostrar só essas.

## A cor de cada schema

`objects.schema_order` guarda os schemas na ordem em que apareceram no escopo; um novo entra no fim, e um que saiu do banco
guarda o lugar. A cor sai dessa posição, então um schema novo não troca a cor dos outros. Os primeiros usam uma lista fixa e
os demais ganham uma cor sorteada com semente fixa, longe das que já existem. O cinza é só do granulado, que não é tabela.

## Como o front desenha

Fica em [`web/src/diagram/`](../../web/src/diagram/). As posições são calculadas no navegador por funções puras com semente
fixa: o mesmo schema dá sempre o mesmo desenho, e ninguém arruma nada à mão.

| Arquivo | O que faz |
| --- | --- |
| `model.ts` | Tabelas e ligações a partir da resposta da API, os tipos que dá para esconder e a busca |
| `cloud.ts` | O mapa de pontos: um ponto por tabela, os schemas centralizados e a massa cinza em volta, que é só desenho |
| `layout.ts` | Os cartões e as setas do Foco na tabela e do Schema inteiro |
| `colors.ts` | A cor de cada schema, nos dois temas |
| `points.ts`, `stage.ts` | O desenho no SVG: zoom, arrasto, realce e a cópia para baixar em SVG ou PNG |
| `Diagram.tsx` e os outros `.tsx` | A página: barra, busca, filtros, detalhes e download |

O endereço diz o que está aberto: `/diagramas/<escopo>`, `/diagramas/<escopo>/<schema>` (com `/inteiro` no fim, o
Schema inteiro) e `/diagramas/<escopo>/<schema>.<tabela>`.

---

[← Arquitetura](../arquitetura.md)
