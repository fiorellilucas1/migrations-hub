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


def test_whitelabel_espera_o_ambiente_anterior_inteiro():
    assert why(2, "whitelabel", [1]) == "espera dev: falta em bota/dev, whitelabel/dev"
    assert why(2, "whitelabel", [1, 4, 6]) is None
    assert why(5, "whitelabel", [1, 4, 6]) == "espera stg: falta em fla/stg"
    assert why(5, "whitelabel", [1, 4, 6, 2]) is None
