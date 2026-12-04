"""O estado da rodada (um check por banco), igual no Python (views.batch_status) e no banco (check_batch_status)."""
import pytest

from app.views import batch_status


def rs(*pairs):
    return [{"batch": b, "status": st} for b, st in pairs]


@pytest.mark.parametrize("runs, expected", [
    ([], None),
    (rs((1, "queued"), (1, "queued")), "queued"),
    (rs((1, "succeeded"), (1, "queued")), "running"),
    (rs((1, "failed"), (1, "running")), "running"),
    (rs((1, "failed"), (1, "succeeded")), "failed"),
    (rs((1, "error"), (1, "succeeded")), "error"),
    (rs((1, "error"), (1, "failed")), "failed"),
    (rs((1, "succeeded"), (1, "succeeded")), "succeeded"),
    (rs((1, "failed"), (2, "succeeded")), "succeeded"),   # vale a rodada mais recente
])
def test_batch_status(runs, expected):
    assert batch_status(runs) == expected
