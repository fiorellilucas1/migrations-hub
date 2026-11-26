from fastapi import APIRouter, Depends

from ..auth import current_user

router = APIRouter(tags=["users"])


@router.get("/me")
def get_me(user=Depends(current_user)):
    return {k: user[k] for k in ("id", "github_id", "github_login", "name", "role", "can_approve", "is_active")}
