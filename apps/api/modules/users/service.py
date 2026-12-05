from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import DomainException
from modules.users.models import User
from modules.users.repository import UserRepository
from modules.users.schemas import UserUpdate

class UserService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.repository = UserRepository(session)

    async def _bind_rls_owner(self, user_id: str) -> None:
        """users UPDATE RLS requires the owner GUC before flushing changes."""
        await self.session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)}
        )

    async def get_user_by_id(self, user_id: str) -> User:
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise DomainException("User not found", code="NOT_FOUND", status_code=404)
        return user

    async def update_user(self, user_id: str, data: UserUpdate) -> User:
        user = await self.get_user_by_id(user_id)
        await self._bind_rls_owner(user_id)
        from modules.users.profile_sync import is_synthetic_email, sync_customer_profile_from_contact

        requested_email: str | None = None
        if getattr(data, "email", None) is not None:
            cleaned_email = str(data.email).strip().lower()
            if is_synthetic_email(cleaned_email):
                raise DomainException(
                    "Please enter your real personal email address.",
                    code="INVALID_EMAIL",
                    status_code=400,
                )
            requested_email = cleaned_email
        if data.first_name is not None:
            user.first_name = data.first_name
        if data.last_name is not None:
            user.last_name = data.last_name
        if data.phone is not None:
            from modules.auth.service import AuthService
            normalized = AuthService._normalize_phone(data.phone)
            if normalized != (user.phone or ""):
                if not await AuthService(self.session).phone_available(normalized):
                    raise DomainException(
                        "This mobile number is already registered on another account. "
                        "If this is your number, please contact support at support@elektrix.in.",
                        code="PHONE_IN_USE", status_code=409,
                    )
            user.phone = normalized or None
        if data.mfa_enabled is not None:
            user.mfa_enabled = data.mfa_enabled
        if data.addresses is not None:
            user.addresses = data.addresses
        if data.wishlist is not None:
            user.wishlist = data.wishlist

        if requested_email is not None or not is_synthetic_email(user.email):
            await self.session.flush()
            await sync_customer_profile_from_contact(
                self.session,
                user,
                full_name=f"{user.first_name or ''} {user.last_name or ''}".strip() or None,
                email=requested_email,
                phone=user.phone,
                force=bool(requested_email),
            )
        return await self.repository.update(user)
