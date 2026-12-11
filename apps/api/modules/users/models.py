import uuid

import sqlalchemy as sa
from sqlalchemy import Boolean, ForeignKey, String, JSON
from sqlalchemy.orm import Mapped, mapped_column

from core.models import Base, SoftDeleteMixin, TimestampMixin


class User(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    email: Mapped[str] = mapped_column(
        String(255), unique=True, index=True, nullable=False
    )
    # Stored via argon2id
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_email_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    # Admin moderation: suspended accounts cannot sign in until unsuspended;
    # the reason is shown to the user at login time.
    suspended: Mapped[bool] = mapped_column(Boolean, default=False)
    suspension_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)

    # Optional MFA
    mfa_secret: Mapped[str | None] = mapped_column(String(100), nullable=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)

    # Saved addresses and wishlist stored as JSON arrays
    addresses: Mapped[list | None] = mapped_column(sa.JSON, nullable=True, default=list)
    wishlist: Mapped[list | None] = mapped_column(sa.JSON, nullable=True, default=list)



class RoleType:
    PLATFORM_ADMIN = "platform_admin"
    OWNER = "owner"
    STAFF = "staff"
    SELLER = "seller"
    CUSTOMER = "customer"


class BusinessMember(Base, TimestampMixin):
    __tablename__ = "business_members"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    business_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("businesses.id"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(
        String(50), nullable=False, default=RoleType.CUSTOMER
    )
