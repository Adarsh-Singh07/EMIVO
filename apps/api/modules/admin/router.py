from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from core.dependencies import get_current_user, require_staff, require_roles, set_db_context
from modules.admin.schemas import (
    AdminUserList,
    DashboardStats,
    StoreSettingsResponse,
    StoreSettingsUpdate,
    AdminInviteRequest,
    AdminCustomerUpdate,
)
from modules.admin.service import AdminService
from modules.users.models import RoleType, User

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])

# Inviting/revoking staff changes who controls the store — restricted to
# owners/platform admins, NOT plain staff (privilege-escalation guard).
_OWNER_ONLY = [Depends(require_roles([RoleType.PLATFORM_ADMIN, RoleType.OWNER]))]


def _service(session: AsyncSession = Depends(set_db_context)) -> AdminService:
    return AdminService(session)


@router.get("/dashboard", response_model=DashboardStats, dependencies=[Depends(require_staff)])
async def dashboard(service: AdminService = Depends(_service)):
    """Operational dashboard: today's orders/revenue, pending, stock health,
    payments, 14-day revenue trend, recent orders, top products."""
    return await service.dashboard()


@router.get("/activity", dependencies=[Depends(require_staff)])
async def activity(
    limit: int = Query(15, ge=1, le=50),
    service: AdminService = Depends(_service),
):
    """Recent order/payment activity for the admin notification bell."""
    return {"items": await service.activity(limit)}


@router.get("/users", response_model=AdminUserList, dependencies=[Depends(require_staff)])
async def list_users(
    q: Optional[str] = None,
    team_only: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    service: AdminService = Depends(_service),
):
    items, total = await service.list_users(q, page, page_size, team_only=team_only)
    return AdminUserList(items=items, total=total, page=page, page_size=page_size)


@router.get("/store-settings", response_model=StoreSettingsResponse, dependencies=[Depends(require_staff)])
async def get_store_settings(service: AdminService = Depends(_service)):
    return await service.get_settings()


@router.put("/store-settings", response_model=StoreSettingsResponse, dependencies=[Depends(require_staff)])
async def update_store_settings(
    payload: StoreSettingsUpdate,
    service: AdminService = Depends(_service),
):
    """Runtime commerce switches: COD on/off + fee + max order, shipping rules,
    festival banner content, storefront announcement."""
    return await service.update_settings(payload)

@router.post("/users/{user_id}/suspend", dependencies=[Depends(require_staff)])
async def suspend_user(user_id: str, body: dict, service: AdminService = Depends(_service)):
    """Suspend a customer account; the reason is shown to them at login."""
    await service.suspend_user(user_id, str(body.get("reason", "")))
    return {"status": "suspended"}


@router.post("/users/{user_id}/unsuspend", dependencies=[Depends(require_staff)])
async def unsuspend_user(user_id: str, service: AdminService = Depends(_service)):
    await service.unsuspend_user(user_id)
    return {"status": "active"}


@router.delete("/users/{user_id}", status_code=204, dependencies=_OWNER_ONLY)
async def delete_user(user_id: str, service: AdminService = Depends(_service)):
    """Permanently remove an account. Personal data is anonymized; order and
    payment history is preserved for the business record."""
    await service.delete_user(user_id)


@router.get("/customers/{user_id}/overview", dependencies=[Depends(require_staff)])
async def customer_overview(user_id: str, service: AdminService = Depends(_service)):
    """Live 360 view: profile + orders + payments + addresses for one user."""
    return await service.customer_overview(user_id)


@router.patch("/customers/{user_id}", dependencies=[Depends(require_staff)])
async def update_customer_account(
    user_id: str,
    payload: AdminCustomerUpdate,
    service: AdminService = Depends(_service),
    current_user: User = Depends(get_current_user),
):
    """Full staff edit of a customer's account (`users` + CRM `customers`)."""
    return await service.update_customer_account(
        user_id,
        payload,
        actor_user_id=str(current_user.id),
    )


@router.post("/users/invite", response_model=dict, dependencies=_OWNER_ONLY)
async def invite_admin(
    payload: AdminInviteRequest,
    service: AdminService = Depends(_service),
):
    await service.invite_admin(payload)
    return {"status": "success"}

@router.delete("/users/{user_id}/revoke", status_code=204, dependencies=_OWNER_ONLY)
async def revoke_admin(
    user_id: str,
    service: AdminService = Depends(_service),
):
    await service.revoke_admin(user_id)
