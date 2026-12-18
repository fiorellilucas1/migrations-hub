"""A ordem de promoção (app/promotion.py), sem banco: dev → stg → prod."""
from app.promotion import blocked_reason

T = [
    {"id": 1, "client": "fla", "environment": "dev"},
    {"id": 2, "client": "fla", "environment": "stg"},
    {"id": 3, "client": "fla", "environment": "prod"},
    {"id": 4, "client": "bota", "environment": "dev"},
    {"id": 5, "client": "bota", "environment": "prod"},
    {"id": 6, "client": "whitelabel", "environment": "dev"},
]
by = {t["id"]: t for t in T}
M = 99


def why(target_id, scope, applied_on=()):
    return blocked_reason(by[target_id], scope, M, T, {(i, M) for i in applied_on})


def test_cliente_segue_dev_stg_prod():
    assert why(1, "fla") is None                                   # dev não espera ninguém
    assert why(2, "fla") == "espera dev: falta em fla/dev"
    assert why(2, "fla", [1]) is None
    assert why(3, "fla", [1]) == "espera stg: falta em fla/stg"   # o anterior mais próximo com banco
    assert why(5, "bota") == "espera dev: falta em bota/dev"      # bota não tem stg: espera o dev


def test_whitelabel_espera_so_o_proprio_cliente():
    assert why(2, "whitelabel") == "espera dev: falta em fla/dev"
    assert why(2, "whitelabel", [1]) is None                       # o dev do bota não importa para o fla
    assert why(5, "whitelabel", [1, 2]) == "espera dev: falta em bota/dev"
    assert why(5, "whitelabel", [4]) is None                       # nem o stg do fla, para o bota
