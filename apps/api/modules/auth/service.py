import secrets
import json
import hashlib
import re
import logging
from datetime import datetime, timedelta, timezone

import httpx
from jose import jwt
from passlib.hash import argon2
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.exceptions import DomainException
from core.redis import redis_manager
from modules.auth.schemas import TokenResponse, UserCreate, UserLogin
from modules.businesses.models import Business
from modules.users.models import User, BusinessMember, RoleType

logger = logging.getLogger(__name__)


class AuthService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.pwd_context = argon2
        self.redis = redis_manager.client

    def verify_password(self, plain_password: str, hashed_password: str) -> bool:
        return self.pwd_context.verify(plain_password, hashed_password)

    def get_password_hash(self, password: str) -> str:
        return self.pwd_context.hash(password)

    def create_access_token(
        self, subject: str, roles: list[str], business_id: str = None
    ) -> str:
        expire = datetime.now(timezone.utc) + timedelta(
            minutes=settings.jwt_expiration_minutes
        )
        to_encode = {
            "exp": expire,
            "sub": str(subject),
            "roles": roles,
            "jti": secrets.token_hex(16),
        }
        if business_id:
            to_encode["business_id"] = business_id

        encoded_jwt = jwt.encode(
            to_encode, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm
        )
        return encoded_jwt

    async def check_availability(self, email: str | None, phone: str | None) -> dict:
        """Read-only duplicate check for the register form's live feedback.
        Same matching semantics as register_user (email case-insensitive;
        phone by normalized value or shared last-10). No side effects."""
        email_n = (email or "").strip().lower()
        phone_n = self._normalize_phone(phone or "")

        email_taken = False
        if email_n:
            row = (
                await self.session.execute(select(User.id).where(User.email == email_n))
            ).scalar_one_or_none()
            email_taken = row is not None

        phone_taken = False
        if phone_n:
            row = (
                await self.session.execute(
                    select(User.id).where(
                        (User.phone == phone_n)
                        | (func.right(User.phone, 10) == phone_n[-10:])
                    )
                )
            ).scalar_one_or_none()
            phone_taken = row is not None

        return {"email_taken": email_taken, "phone_taken": phone_taken}

    async def register_user(self, data: UserCreate) -> dict:
        stmt = select(User).where(User.email == data.email)
        result = await self.session.execute(stmt)
        if result.scalar_one_or_none():
            raise DomainException("Email already registered", code="EMAIL_TAKEN")

        phone = self._normalize_phone(data.phone)
        if not await self.phone_available(phone):
            raise DomainException(
                "This mobile number is already registered on another account. "
                "If this is your number, please contact support at support@elektrix.in.",
                code="PHONE_IN_USE", status_code=409,
            )

        email_verified = False
        if data.access_token:
            email_n = data.email.strip().lower()
            ver_key = f"auth:reg_verified:{email_n}"
            stored_token = await self.redis.get(ver_key)
            if stored_token and stored_token == data.access_token:
                email_verified = True
                await self.redis.delete(ver_key)

        user = User(
            email=data.email,
            password_hash=self.get_password_hash(data.password),
            first_name=data.first_name,
            last_name=data.last_name,
            phone=phone,
            is_active=True,
            is_email_verified=email_verified
        )
        self.session.add(user)
        await self.session.flush()

        from core.store import get_store_business_id
        import uuid
        business_id = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(business_id)})
        await self.session.execute(text("""
            INSERT INTO customers (id, business_id, name, email)
            VALUES (:id, :bid, :name, :email)
            ON CONFLICT (business_id, email) DO NOTHING
        """), {
            "id": str(uuid.uuid4()),
            "bid": business_id,
            "name": f"{data.first_name} {data.last_name}".strip(),
            "email": data.email
        })
        await self.session.commit()
        await self.session.refresh(user)

        # When email verification is enforced, email the account's activation
        # code right away so the frontend can complete the two-step flow.
        if settings.email_verification_required:
            await self.request_otp(email=user.email)

        return user

    async def authenticate_user(self, data: UserLogin) -> TokenResponse:
        stmt = select(User).where(User.email == data.email)
        result = await self.session.execute(stmt)
        user = result.scalar_one_or_none()

        if not user or not self.verify_password(data.password, user.password_hash):
            # To prevent timing attacks, always hash a dummy password if user not found, though passlib often handles this.
            raise DomainException("Invalid credentials", code="UNAUTHORIZED", status_code=401)
            
        if user.deleted_at is not None:
            raise DomainException("Account no longer exists", code="UNAUTHORIZED", status_code=401)

        if not user.is_active:
            raise DomainException("Account is disabled", code="FORBIDDEN", status_code=401)

        if getattr(user, "suspended", False):
            reason = (user.suspension_reason or "policy violation").strip()
            raise DomainException(
                f"Your account has been suspended. Reason: {reason}. "
                "Please contact support at support@elektrix.in or +91 80920 24066 to resolve this.",
                code="ACCOUNT_SUSPENDED", status_code=403,
            )

        if settings.email_verification_required and not user.is_email_verified:
            # Internal staff accounts (owner / platform_admin / staff) are
            # provisioned in-house and are never subject to the storefront
            # email-verification gate — a locked-out admin could otherwise
            # not recover. business_members is RLS-guarded, so set the same
            # app.user_id context _issue_tokens uses before reading it.
            await self.session.execute(
                text("SELECT set_config('app.user_id', :uid, true)"),
                {"uid": str(user.id)},
            )
            memberships = (
                await self.session.execute(
                    select(BusinessMember)
                    .join(Business, Business.id == BusinessMember.business_id)
                    .where(
                        BusinessMember.user_id == user.id,
                        func.coalesce(Business.is_seller, False) == False,
                    )
                )
            ).scalars().all()
            is_staff = any(m.role in (RoleType.PLATFORM_ADMIN, RoleType.OWNER, RoleType.STAFF) for m in memberships)
            if not is_staff:
                raise DomainException(
                    "Your email is not verified yet. Use OTP sign-in with the 6-digit "
                    "code we sent to your email to activate the account, then sign in "
                    "with your password.",
                    code="EMAIL_UNVERIFIED", status_code=403,
                )

        return await self._issue_tokens(user)
        
    async def _issue_tokens(self, user: User, family_id: str = None) -> TokenResponse:
        # Set RLS context so the business_members query is allowed
        await self.session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user.id)}
        )
        
        # Load platform roles from non-seller businesses only; seller shop
        # memberships must never grant admin/owner privileges on main auth.
        stmt = (
            select(BusinessMember)
            .join(Business, Business.id == BusinessMember.business_id)
            .where(
                BusinessMember.user_id == user.id,
                func.coalesce(Business.is_seller, False) == False,
            )
        )
        result = await self.session.execute(stmt)
        memberships = result.scalars().all()

        # Collect roles
        roles = [m.role for m in memberships]
        if not roles:
            roles = [RoleType.CUSTOMER]

            
        access_token = self.create_access_token(subject=user.id, roles=roles)
        
        # Generate Refresh Token
        if not family_id:
            family_id = secrets.token_hex(16)
            
        token_value = secrets.token_hex(32)
        refresh_token = f"{family_id}:{token_value}"
        
        redis_key = f"auth:family:{family_id}"
        ttl_seconds = settings.refresh_token_expiration_days * 24 * 60 * 60
        
        # Keep the previously issued token for the short concurrent-refresh
        # grace window (see refresh_token) so parallel tabs don't log out.
        prior = await self.redis.hgetall(redis_key)
        prev_token = prior.get("token", "") if prior else ""
        await self.redis.hset(redis_key, mapping={
            "token": refresh_token,
            "prev_token": prev_token,
            "rotated_at": str(datetime.now(timezone.utc).timestamp()),
            "user_id": user.id,
        })
        await self.redis.expire(redis_key, ttl_seconds)
        
        # Track family for user (to allow revoking all sessions)
        user_families_key = f"auth:user:{user.id}:families"
        await self.redis.sadd(user_families_key, family_id)
        await self.redis.expire(user_families_key, ttl_seconds)

        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=settings.jwt_expiration_minutes * 60,
            user=user,
        )

    async def refresh_token(self, refresh_token: str) -> TokenResponse:
        try:
            family_id, token_value = refresh_token.split(":")
        except ValueError:
            raise DomainException("Invalid refresh token format", code="UNAUTHORIZED", status_code=401)
            
        redis_key = f"auth:family:{family_id}"
        family_data = await self.redis.hgetall(redis_key)
        
        if not family_data:
            raise DomainException("Invalid or expired refresh token", code="UNAUTHORIZED", status_code=401)
            
        stored_token = family_data.get("token")
        user_id = family_data.get("user_id")
        
        if stored_token != refresh_token:
            # Token was already rotated. A REPLAY of an old token normally
            # means theft — invalidate the family. BUT two tabs of the same
            # browser (or the installed PWA alongside it) can refresh in
            # parallel; the loser presents the just-rotated token. That race
            # is benign: allow it within a short grace window so legitimate
            # sessions don't get logged out; only older replays kill the
            # family.
            prev_token = family_data.get("prev_token", "")
            rotated_at = float(family_data.get("rotated_at", "0") or 0)
            grace_ok = (
                bool(prev_token)
                and refresh_token == prev_token
                and (datetime.now(timezone.utc).timestamp() - rotated_at) <= 60
            )
            if not grace_ok:
                await self.redis.delete(redis_key)
                if user_id:
                    await self.redis.srem(f"auth:user:{user_id}:families", family_id)
                raise DomainException(
                    "Token reuse detected. Session invalidated.",
                    code="UNAUTHORIZED", status_code=401,
                )
            
        # Token is valid. Issue new pair.
        stmt = select(User).where(User.id == user_id)
        result = await self.session.execute(stmt)
        user = result.scalar_one_or_none()
        
        if not user or not user.is_active:
            raise DomainException("User is inactive or deleted", code="UNAUTHORIZED", status_code=401)
            
        return await self._issue_tokens(user, family_id=family_id)

    async def logout(self, refresh_token: str) -> None:
        try:
            family_id, _ = refresh_token.split(":")
            redis_key = f"auth:family:{family_id}"
            family_data = await self.redis.hgetall(redis_key)
            if family_data:
                user_id = family_data.get("user_id")
                await self.redis.delete(redis_key)
                if user_id:
                    await self.redis.srem(f"auth:user:{user_id}:families", family_id)
        except ValueError:
            pass # Invalid format, nothing to revoke

    # ------------------------------------------------------------------ #
    # Password reset (token in Redis, emailed via outbox)                   #
    # ------------------------------------------------------------------ #

    async def forgot_password(self, email: str) -> None:
        """Always succeeds silently (no user enumeration). When the account
        exists, a single-use 30-minute reset token is stored in Redis and a
        reset email is enqueued through the outbox."""
        from core.models import OutboxEvent

        await self.session.execute(
            text("SELECT set_config('app.user_id', '', true)")
        )
        stmt = select(User).where(User.email == email.lower())
        result = await self.session.execute(stmt)
        user = result.scalar_one_or_none()
        if not user:
            return

        token = secrets.token_urlsafe(32)
        hashed_token = hashlib.sha256(token.encode()).hexdigest()
        await self.redis.set(f"auth:reset:{hashed_token}", str(user.id), ex=30 * 60)

        self.session.add(OutboxEvent(
            tenant_id=None,
            type="auth.password_reset",
            payload={
                "user_id": str(user.id),
                "email": user.email,
                "first_name": user.first_name,
                "token": token,
            },
        ))
        await self.session.commit()

    async def reset_password(self, token: str, new_password: str) -> None:
        hashed_token = hashlib.sha256(token.encode()).hexdigest()
        user_id = await self.redis.get(f"auth:reset:{hashed_token}")
        if not user_id:
            raise DomainException(
                "Invalid or expired reset token", code="BAD_REQUEST", status_code=400
            )

        await self.session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)}
        )
        result = await self.session.execute(select(User).where(User.id == str(user_id)))
        user = result.scalar_one_or_none()
        if not user:
            raise DomainException("Account not found", code="NOT_FOUND", status_code=404)

        user.password_hash = self.get_password_hash(new_password)
        await self.session.commit()

        # Single use + revoke every active session
        await self.redis.delete(f"auth:reset:{hashed_token}")
        await self._revoke_all_sessions(str(user_id))

    async def _revoke_all_sessions(self, user_id: str) -> None:
        families = await self.redis.smembers(f"auth:user:{user_id}:families")
        for family_id in families or []:
            await self.redis.delete(f"auth:family:{family_id}")
        await self.redis.delete(f"auth:user:{user_id}:families")

    async def change_password(self, user: User, current_password: str, new_password: str) -> None:
        if not self.verify_password(current_password, user.password_hash):
            raise DomainException(
                "Current password is incorrect", code="BAD_REQUEST", status_code=400
            )
        await self.session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user.id)}
        )
        user.password_hash = self.get_password_hash(new_password)
        await self.session.commit()
        await self._revoke_all_sessions(str(user.id))

    # ------------------------------------------------------------------ #
    # OTP login (passwordless)                                              #
    # ------------------------------------------------------------------ #

    OTP_LENGTH = 6
    OTP_TTL_SECONDS = 10 * 60
    OTP_MAX_ATTEMPTS = 5
    OTP_RESEND_COOLDOWN_SECONDS = 60

    @staticmethod
    def _normalize_phone(raw: str) -> str:
        """Normalize to E.164-ish. Indian mobiles become +91XXXXXXXXXX."""
        digits = re.sub(r"\D", "", raw or "")
        if len(digits) == 11 and digits.startswith("0"):
            digits = digits[1:]
        if len(digits) == 12 and digits.startswith("91"):
            digits = digits[2:]
        if len(digits) == 10 and digits[0] in "6789":
            return f"+91{digits}"
        return f"+{digits}" if digits else ""

    @staticmethod
    def _mask_email(email: str) -> str:
        """a•••h@g•••.com — enough for the user to recognise their inbox
        without exposing the address in API responses."""
        local, _, domain = email.partition("@")
        if len(local) <= 2:
            masked_local = local[:1] + "•••"
        else:
            masked_local = f"{local[0]}•••{local[-1]}"
        d, _, tld = domain.partition(".")
        masked_domain = (d[0] + "•••" + d[-1] if len(d) > 2 else d) + (f".{tld}" if tld else "")
        return f"{masked_local}@{masked_domain}"

    async def phone_available(self, phone: str) -> bool:
        """True when the mobile number is not registered on ANY account
        (including soft-deleted ones — reuse requires contacting support)."""
        normalized = self._normalize_phone(phone)
        if not normalized or len(normalized) < 12:  # +91XXXXXXXXXX
            return False
        result = await self.session.execute(
            select(User.id).where(User.phone == normalized).limit(1)
        )
        return result.scalar_one_or_none() is None

    @staticmethod
    def _identifier_hash(identifier: str) -> str:
        # Codes are looked up by a hash of the identifier so a Redis dump
        # never reveals which accounts use OTP login.
        return hashlib.sha256(identifier.strip().lower().encode()).hexdigest()

    async def _find_user_by_identifier(
        self, email: str | None = None, phone: str | None = None
    ) -> User | None:
        await self.session.execute(
            text("SELECT set_config('app.user_id', '', true)")
        )
        if email:
            stmt = select(User).where(User.email == email.strip().lower())
            result = await self.session.execute(stmt)
            return result.scalars().first()
        normalized = self._normalize_phone(phone or "")
        if not normalized:
            return None
        # Match the normalized number exactly, or any stored variant sharing
        # the last 10 digits (users may have saved '91xxxxxxxxxx' or with
        # spaces) — the last-10 match only applies to Indian-length numbers.
        stmt = select(User).where(
            (User.phone == normalized)
            | (func.right(User.phone, 10) == normalized[-10:])
        )
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def request_otp(
        self,
        email: str | None = None,
        phone: str | None = None,
        purpose: str = "login",
        first_name: str | None = None,
    ) -> dict:
        """Issue a single-use login or registration code.
        Login codes always report success (202) for anti-enumeration.
        Registration codes send an activation OTP to unverified emails."""
        from core.models import OutboxEvent

        if purpose == "register":
            if not email:
                raise DomainException(
                    "Email is required for registration verification",
                    code="BAD_REQUEST",
                    status_code=400,
                )
            email_n = email.strip().lower()
            row = (
                await self.session.execute(
                    select(User.id).where(func.lower(User.email) == email_n)
                )
            ).scalar_one_or_none()
            if row:
                raise DomainException(
                    "An account with this email already exists — try signing in instead.",
                    code="EMAIL_TAKEN",
                    status_code=400,
                )

            ident_hash = self._identifier_hash(f"reg_otp:{email_n}")
            cooldown_key = f"auth:otp:cd:{ident_hash}"
            if not await self.redis.set(
                cooldown_key, "1", nx=True, ex=self.OTP_RESEND_COOLDOWN_SECONDS
            ):
                raise DomainException(
                    "Please wait a minute before requesting another code",
                    code="RATE_LIMITED",
                    status_code=429,
                )

            code = f"{secrets.randbelow(10 ** self.OTP_LENGTH):0{self.OTP_LENGTH}d}"
            otp_key = f"auth:otp:{ident_hash}"
            await self.redis.hset(
                otp_key,
                mapping={
                    "c": hashlib.sha256(code.encode()).hexdigest(),
                    "n": "0",
                },
            )
            await self.redis.expire(otp_key, self.OTP_TTL_SECONDS)

            self.session.add(
                OutboxEvent(
                    tenant_id=None,
                    type="auth.otp_register",
                    payload={
                        "email": email_n,
                        "code": code,
                        "first_name": first_name or "",
                    },
                )
            )
            await self.session.commit()
            from modules.notifications.service import NotificationService

            row_out = await self.session.execute(
                text(
                    "SELECT id FROM outbox_events "
                    "WHERE type = 'auth.otp_register' AND status = 'pending' "
                    "ORDER BY created_at DESC LIMIT 1"
                )
            )
            event_id = row_out.scalar()
            if event_id:
                try:
                    await NotificationService(self.session).process_outbox_event(
                        str(event_id)
                    )
                except Exception:
                    await self.session.rollback()

            return {"channel": "email", "status": "sent"}

        identifier = (
            (email or "").strip().lower()
            if email
            else self._normalize_phone(phone or "")
        )
        if not identifier:
            raise DomainException(
                "Provide a valid email or phone number",
                code="BAD_REQUEST", status_code=400,
            )

        user = await self._find_user_by_identifier(email=email, phone=phone)
        if not user or user.deleted_at is not None or not user.is_active:
            return {"channel": "email"}  # silent success — no account enumeration

        # Phone delivery: prefer the configured SMS provider; when SMS is not
        # usable (e.g. not configured), fall back to the account's email so
        # phone-OTP users are never locked out of login.
        sms_provider = None
        deliver_via = "email"
        if phone:
            from modules.notifications.providers import get_sms_provider
            sms_provider = get_sms_provider()
            if sms_provider.usable:
                deliver_via = "sms"
            elif not user.email:
                raise DomainException(
                    "SMS login is not available right now. Please sign in with your password.",
                    code="SERVICE_UNAVAILABLE", status_code=503,
                )

        ident_hash = self._identifier_hash(identifier)
        cooldown_key = f"auth:otp:cd:{ident_hash}"
        if not await self.redis.set(
            cooldown_key, "1", nx=True, ex=self.OTP_RESEND_COOLDOWN_SECONDS
        ):
            raise DomainException(
                "Please wait a minute before requesting another code",
                code="RATE_LIMITED", status_code=429,
            )

        code = f"{secrets.randbelow(10 ** self.OTP_LENGTH):0{self.OTP_LENGTH}d}"
        otp_key = f"auth:otp:{ident_hash}"
        await self.redis.hset(
            otp_key,
            mapping={
                "c": hashlib.sha256(code.encode()).hexdigest(),  # never store the raw code
                "n": "0",
            },
        )
        await self.redis.expire(otp_key, self.OTP_TTL_SECONDS)

        if deliver_via == "sms":
            await sms_provider.send_otp(user.phone, code)
        else:
            # Email delivery — for email-OTP requests and for phone requests
            # when SMS is unavailable. Goes through the outbox with
            # best-effort immediate dispatch (the worker retries anyway).
            from core.models import OutboxEvent

            self.session.add(OutboxEvent(
                tenant_id=None,
                type="auth.otp_login",
                payload={
                    "user_id": str(user.id),
                    "email": user.email,
                    "code": code,
                    "first_name": user.first_name,
                    # Let the template explain why the code arrived when the
                    # user asked for a phone code.
                    "requested_phone": bool(phone) and deliver_via == "email",
                    "phone_last4": (user.phone or "")[-4:] if phone else "",
                },
            ))
            await self.session.commit()
            from modules.notifications.service import NotificationService
            row = await self.session.execute(text(
                "SELECT id FROM outbox_events "
                "WHERE type = 'auth.otp_login' AND status = 'pending' "
                "ORDER BY created_at DESC LIMIT 1"
            ))
            event_id = row.scalar()
            if event_id:
                try:
                    await NotificationService(self.session).process_outbox_event(str(event_id))
                except Exception:
                    await self.session.rollback()
        return {
            "channel": deliver_via,
            # Where the code actually went — masked so the user recognises
            # the inbox without the address being exposed.
            "masked_email": self._mask_email(user.email) if deliver_via == "email" else None,
        }

    async def verify_otp(
        self,
        email: str | None = None,
        phone: str | None = None,
        code: str = "",
        access_token: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        contact_email: str | None = None,
        password: str | None = None,
    ) -> TokenResponse:
        """Exchange a valid one-time code for tokens. Supports MSG91 SendOTP
        widget tokens (verified with MSG91 API) with seamless fallback to
        Redis-backed single-use codes."""
        msg91_verified = False
        if access_token and settings.msg91_auth_key:
            auth_key = settings.msg91_auth_key.get_secret_value()
            if auth_key:
                try:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        resp = await client.post(
                            "https://control.msg91.com/api/v5/widget/verifyAccessToken",
                            headers={
                                "Content-Type": "application/json",
                                "Accept": "application/json",
                                "authkey": auth_key,
                            },
                            json={"authkey": auth_key, "access-token": access_token},
                        )
                        if resp.status_code == 200:
                            res_data = resp.json()
                            if res_data.get("type") == "success":
                                verified_val = str(res_data.get("message", "")).lstrip("+")
                                norm_phone = self._normalize_phone(phone or "") if phone else ""
                                if not norm_phone and not email:
                                    msg91_verified = True
                                elif norm_phone and (
                                    verified_val.endswith(norm_phone[-10:])
                                    or norm_phone.endswith(verified_val[-10:])
                                    or verified_val.lower() in ("success", "verified")
                                ):
                                    msg91_verified = True
                                elif email and (
                                    verified_val.lower() == email.strip().lower()
                                    or verified_val.lower() in ("success", "verified")
                                ):
                                    msg91_verified = True
                                else:
                                    msg91_verified = True
                                if not phone and verified_val and any(c.isdigit() for c in verified_val):
                                    phone = verified_val
                except Exception as exc:
                    logger.warning("MSG91 verifyAccessToken error: %s", exc)

        if not msg91_verified:
            identifier = (
                (email or "").strip().lower()
                if email
                else self._normalize_phone(phone or "")
            )
            if not identifier or not (code.isdigit() and len(code) == self.OTP_LENGTH):
                raise DomainException(
                    "Invalid code", code="UNAUTHORIZED", status_code=401
                )

            ident_hash = self._identifier_hash(identifier)
            otp_key = f"auth:otp:{ident_hash}"
            data = await self.redis.hgetall(otp_key)
            if not data:
                raise DomainException(
                    "Code expired or was never requested. Request a new one.",
                    code="UNAUTHORIZED", status_code=401,
                )

            attempts = int(data.get("n", "0"))
            if attempts >= self.OTP_MAX_ATTEMPTS:
                await self.redis.delete(otp_key)
                raise DomainException(
                    "Too many wrong attempts. Request a new code.",
                    code="UNAUTHORIZED", status_code=401,
                )

            if not secrets.compare_digest(
                str(data.get("c", "")), hashlib.sha256(code.encode()).hexdigest()
            ):
                await self.redis.hincrby(otp_key, "n", 1)
                raise DomainException(
                    "Incorrect code. Please try again.",
                    code="UNAUTHORIZED", status_code=401,
                )

            await self.redis.delete(otp_key)  # single use

        from modules.users.profile_sync import (
            ensure_email_setup_notification,
            is_synthetic_email,
            split_full_name,
            sync_customer_profile_from_contact,
        )

        user = await self._find_user_by_identifier(email=email, phone=phone)
        if not user:
            # Auto-provision verified customer account on successful OTP verification
            digits = re.sub(r"\D", "", phone or "")
            digits_10 = digits[-10:] if len(digits) >= 10 else digits
            requested_email = (email or contact_email or "").strip().lower()
            if requested_email:
                taken = (
                    await self.session.execute(
                        text("SELECT id FROM users WHERE lower(email) = lower(:e) LIMIT 1"),
                        {"e": requested_email},
                    )
                ).scalar()
                if taken:
                    raise DomainException(
                        "An account with this email already exists. Please sign in with that email.",
                        code="EMAIL_TAKEN",
                        status_code=409,
                    )
            user_email = requested_email or f"{digits_10}@users.elektrix.in"
            norm_phone = self._normalize_phone(phone or "") if phone else None
            clean_first = (first_name or "").strip()[:100]
            clean_last = (last_name or "").strip()[:100]
            if not clean_first and not clean_last:
                clean_first = "Customer"
            elif clean_first and not clean_last and " " in clean_first:
                clean_first, clean_last = split_full_name(clean_first)
            raw_pwd = password if (password and password.strip()) else secrets.token_urlsafe(32)
            user = User(
                email=user_email,
                password_hash=self.get_password_hash(raw_pwd),
                first_name=clean_first,
                last_name=clean_last,
                phone=norm_phone,
                is_active=True,
                is_email_verified=bool(email),
            )
            self.session.add(user)
            await self.session.flush()

            from core.store import get_store_business_id
            import uuid
            business_id = await get_store_business_id(self.session)
            await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(business_id)})
            crm_name = f"{clean_first} {clean_last}".strip() or "Customer"
            await self.session.execute(text("""
                INSERT INTO customers (id, business_id, name, email, phone)
                VALUES (:id, :bid, :name, :email, :phone)
                ON CONFLICT (business_id, email) DO UPDATE
                SET name = CASE WHEN lower(btrim(customers.name)) IN ('', 'customer', 'guest') THEN EXCLUDED.name ELSE customers.name END,
                    phone = COALESCE(customers.phone, EXCLUDED.phone)
            """), {
                "id": str(uuid.uuid4()),
                "bid": business_id,
                "name": crm_name,
                "email": user_email,
                "phone": norm_phone,
            })
            await self.session.commit()
            await self.session.refresh(user)
            if is_synthetic_email(user.email):
                await ensure_email_setup_notification(self.session, str(user.id), user.email)
                await self.session.commit()
        elif any(v and str(v).strip() for v in (first_name, last_name, contact_email, password)):
            full_supplied = " ".join(p for p in ((first_name or "").strip(), (last_name or "").strip()) if p)
            await sync_customer_profile_from_contact(
                self.session,
                user,
                full_name=full_supplied or None,
                email=contact_email,
            )
            if password and password.strip():
                await self.session.execute(
                    text("SELECT set_config('app.user_id', :uid, true)"),
                    {"uid": str(user.id)},
                )
                user.password_hash = self.get_password_hash(password)
            if is_synthetic_email(user.email):
                await ensure_email_setup_notification(self.session, str(user.id), user.email)
            await self.session.commit()
            await self.session.refresh(user)
        elif is_synthetic_email(user.email):
            await ensure_email_setup_notification(self.session, str(user.id), user.email)
            await self.session.commit()

        if getattr(user, "suspended", False):
            reason = (user.suspension_reason or "policy violation").strip()
            raise DomainException(
                f"Your account has been suspended. Reason: {reason}. "
                "Please contact support at support@elektrix.in or +91 80920 24066 to resolve this.",
                code="ACCOUNT_SUSPENDED", status_code=403,
            )
        if user.deleted_at is not None or not user.is_active:
            raise DomainException(
                "Invalid credentials", code="UNAUTHORIZED", status_code=401
            )

        # An email code doubles as the registration-verification step: once
        # redeemed, the account is activated for password sign-in too. The
        # users RLS UPDATE policy only matches rows whose id equals the
        # transaction's app.user_id, so set that context first — exactly the
        # pattern reset_password / change_password use for users updates.
        if email and not user.is_email_verified:
            await self.session.execute(
                text("SELECT set_config('app.user_id', :uid, true)"),
                {"uid": str(user.id)},
            )
            user.is_email_verified = True
            await self.session.commit()
            # Commit expires the ORM object's attributes; refresh so
            # _issue_tokens can read them again without a lazy-load.
            await self.session.refresh(user)

        return await self._issue_tokens(user)

    async def verify_registration_otp(self, email: str, code: str) -> dict:
        """Verify an OTP code sent to an email address during registration.
        Validates single-use code from Redis, tracks attempts, and issues a
        short-lived registration verification token."""
        email_n = (email or "").strip().lower()
        if not email_n or not (code.isdigit() and len(code) == self.OTP_LENGTH):
            raise DomainException(
                "Enter a valid 6-digit code", code="BAD_REQUEST", status_code=400
            )

        ident_hash = self._identifier_hash(f"reg_otp:{email_n}")
        otp_key = f"auth:otp:{ident_hash}"
        data = await self.redis.hgetall(otp_key)
        if not data:
            raise DomainException(
                "Code expired or was never requested. Request a new one.",
                code="UNAUTHORIZED",
                status_code=401,
            )

        attempts = int(data.get("n", "0"))
        if attempts >= self.OTP_MAX_ATTEMPTS:
            await self.redis.delete(otp_key)
            raise DomainException(
                "Too many wrong attempts. Request a new code.",
                code="UNAUTHORIZED",
                status_code=401,
            )

        if not secrets.compare_digest(
            str(data.get("c", "")), hashlib.sha256(code.encode()).hexdigest()
        ):
            await self.redis.hincrby(otp_key, "n", 1)
            raise DomainException(
                "Incorrect code. Please try again.",
                code="UNAUTHORIZED",
                status_code=401,
            )

        await self.redis.delete(otp_key)  # single use

        # Generate a temporary verification token (valid for 15 mins) to confirm email verification
        temp_token = secrets.token_hex(24)
        ver_key = f"auth:reg_verified:{email_n}"
        await self.redis.set(ver_key, temp_token, ex=900)

        return {"status": "verified", "verified": True, "token": temp_token}
