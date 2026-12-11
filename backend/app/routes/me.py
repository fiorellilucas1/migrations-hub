from fastapi import APIRouter, Depends

from ..auth import current_user

router = APIRouter(tags=["users"])


@router.get("/me")
def get_me(user=Depends(current_user)):
    """Quem age agora. Com "entrar como", é a pessoa simulada e `impersonated_by` diz quem está por trás."""
    return {k: user[k] for k in ("id", "github_id", "github_login", "name", "role", "can_approve", "is_active",
                                 "can_impersonate", "impersonated_by", "can_manage_users", "can_create", "can_merge",
                                 "can_deploy_dev", "can_deploy_stg", "can_deploy_prod", "can_self_approve")}
