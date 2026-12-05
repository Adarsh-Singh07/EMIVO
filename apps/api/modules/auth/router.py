from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.dependencies import get_current_user, get_db_session
from core.models import OutboxEvent
from modules.auth.schemas import (
    TokenResponse, UserCreate, UserLogin, UserResponse, RefreshTokenRequest,
    ForgotPasswordRequest, ResetPasswordRequest, ChangePasswordRequest,
    OtpRequestIn, OtpVerifyIn, RegisterResponse, RegistrationOtpVerifyIn,
)
from modules.auth.service import AuthService
from modules.users.models import User

router = APIRouter(prefix="/api/v1/auth", tags=["Auth"])


async def get_auth_service(
    session: AsyncSession = Depends(get_db_session),
) -> AuthService:
    return AuthService(session)


@router.post(
    "/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED
)
async def register(data: UserCreate, service: AuthService = Depends(get_auth_service)):
    user = await service.register_user(data)
    # Welcome email (best-effort, delivered by the outbox worker)
    session = service.session
    session.add(OutboxEvent(
        tenant_id=None,
        type="auth.welcome",
        payload={
            "user_id": str(user.id),
            "email": user.email,
            "first_name": user.first_name,
        },
    ))
    await session.commit()
    resp = RegisterResponse.model_validate(user)
    resp.verification_required = (
        settings.email_verification_required and not user.is_email_verified
    )
    return resp


@router.get("/availability")
async def check_availability(
    email: str | None = None,
    phone: str | None = None,
    service: AuthService = Depends(get_auth_service),
):
    """Live duplicate check for the registration form (rate-limited)."""
    return await service.check_availability(email, phone)


@router.post("/login", response_model=TokenResponse)
async def login(data: UserLogin, service: AuthService = Depends(get_auth_service)):
    return await service.authenticate_user(data)

@router.post("/refresh", response_model=TokenResponse)
async def refresh(data: RefreshTokenRequest, service: AuthService = Depends(get_auth_service)):
    return await service.refresh_token(data.refresh_token)

@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(data: RefreshTokenRequest, service: AuthService = Depends(get_auth_service)):
    await service.logout(data.refresh_token)


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    data: ForgotPasswordRequest,
    service: AuthService = Depends(get_auth_service),
):
    """Always returns 202 — never reveals whether an account exists."""
    await service.forgot_password(data.email)
    return {"status": "accepted"}


@router.post("/reset-password", status_code=status.HTTP_200_OK)
async def reset_password(
    data: ResetPasswordRequest,
    service: AuthService = Depends(get_auth_service),
):
    await service.reset_password(data.token, data.new_password)
    return {"status": "password_updated"}


@router.post("/change-password", status_code=status.HTTP_200_OK)
async def change_password(
    data: ChangePasswordRequest,
    service: AuthService = Depends(get_auth_service),
    current_user: User = Depends(get_current_user),
):
    await service.change_password(current_user, data.current_password, data.new_password)
    return {"status": "password_updated"}


@router.post("/otp/request", status_code=status.HTTP_202_ACCEPTED)
async def otp_request(
    data: OtpRequestIn,
    service: AuthService = Depends(get_auth_service),
):
    """Send a one-time login or registration code. Login requests always 202 —
    never reveals whether an account exists. Resend is cooldown-limited.
    Registration requests send an activation OTP to the prospective account email."""
    sent = await service.request_otp(
        email=data.email,
        phone=data.phone,
        purpose=data.purpose or "login",
        first_name=data.first_name,
    )
    return {"status": "sent", **sent}


@router.post("/otp/verify-registration")
async def otp_verify_registration(
    data: RegistrationOtpVerifyIn,
    service: AuthService = Depends(get_auth_service),
):
    """Verify an email code sent during registration and issue a verification token."""
    return await service.verify_registration_otp(email=data.email, code=data.code)


@router.post("/otp/verify", response_model=TokenResponse)
async def otp_verify(
    data: OtpVerifyIn,
    service: AuthService = Depends(get_auth_service),
):
    """Exchange a valid one-time code for an access/refresh token pair.
    Codes are single-use and invalidate after 5 wrong attempts."""
    return await service.verify_otp(
        email=data.email,
        phone=data.phone,
        code=data.code,
        access_token=data.access_token,
        first_name=data.first_name,
        last_name=data.last_name,
        contact_email=data.contact_email,
        password=data.password,
    )
