"""Shared helper to backfill/sync user and CRM customer identity fields.

Phone-OTP accounts start with placeholder identity values
(`first_name='Customer'`, `email='<10digits>@users.elektrix.in'`).
Whenever a user completes OTP details, saves an address, checks out with a real
name/email, or is updated by staff, this helper keeps `users` and `customers`
consistent without violating RLS or creating conflicting duplicate rows.
"""
from __future__ import annotations

import re
import uuid
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import DomainException
from core.store import get_store_business_id
from modules.users.models import User

_PLACEHOLDER_FIRST_NAMES = {"", "customer", "guest"}
_SYNTHETIC_DOMAIN = "@users.elektrix.in"


def split_full_name(full_name: str) -> tuple[str, str]:
    parts = [p for p in (full_name or "").strip().split() if p]
    if not parts:
        return "Customer", ""
    if len(parts) == 1:
        return parts[0][:100], ""
    return parts[0][:100], " ".join(parts[1:])[:100]


def is_placeholder_name(first_name: Optional[str], last_name: Optional[str] = None) -> bool:
    if (last_name or "").strip():
        return False
    return (first_name or "").strip().lower() in _PLACEHOLDER_FIRST_NAMES


def is_synthetic_email(email: Optional[str]) -> bool:
    return (email or "").strip().lower().endswith(_SYNTHETIC_DOMAIN)


def _normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 10:
        return f"+91{digits}"
    if len(digits) == 12 and digits.startswith("91"):
        return f"+{digits}"
    if digits:
        return f"+{digits}"
    return ""


async def sync_customer_profile_from_contact(
    session: AsyncSession,
    user: User,
    *,
    full_name: Optional[str] = None,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    force: bool = False,
    restore_user_id: Optional[str] = None,
) -> None:
    """Update placeholder (or all, if force=True) identity fields on `users`
    and synchronize the matching `customers` CRM record."""
    uid = str(user.id)
    old_email = (user.email or "").strip().lower()
    new_first = user.first_name
    new_last = user.last_name
    new_email = user.email
    new_phone = user.phone
    new_verified = user.is_email_verified
    changed_user = False

    await session.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": uid})
    business_id = await get_store_business_id(session)
    await session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(business_id)})

    cleaned_name = " ".join((full_name or "").strip().split())
    if cleaned_name and not is_placeholder_name(cleaned_name):
        if force or is_placeholder_name(user.first_name, user.last_name):
            new_first, new_last = split_full_name(cleaned_name)
            changed_user = True

    cleaned_email = (email or "").strip().lower()
    if cleaned_email and not is_synthetic_email(cleaned_email) and cleaned_email != old_email:
        if force or is_synthetic_email(old_email):
            taken = (
                await session.execute(
                    text("SELECT id FROM users WHERE lower(email) = lower(:e) AND id != :uid LIMIT 1"),
                    {"e": cleaned_email, "uid": uid},
                )
            ).scalar()
            if taken:
                if force:
                    raise DomainException(
                        "An account with this email already exists",
                        code="EMAIL_TAKEN",
                        status_code=409,
                    )
            else:
                new_email = cleaned_email
                new_verified = False
                changed_user = True

    cleaned_phone = _normalize_phone(phone or "")
    if cleaned_phone and cleaned_phone != (user.phone or ""):
        if force or not (user.phone or "").strip():
            taken_p = (
                await session.execute(
                    text("SELECT id FROM users WHERE phone = :p AND id != :uid AND deleted_at IS NULL LIMIT 1"),
                    {"p": cleaned_phone, "uid": uid},
                )
            ).scalar()
            if taken_p:
                if force:
                    raise DomainException(
                        "This mobile number is already registered on another account",
                        code="PHONE_IN_USE",
                        status_code=409,
                    )
            else:
                new_phone = cleaned_phone
                changed_user = True

    if changed_user:
        await session.execute(
            text("""
                UPDATE users
                SET first_name = :fn,
                    last_name = :ln,
                    email = :em,
                    phone = :ph,
                    is_email_verified = :ev,
                    updated_at = now()
                WHERE id = :uid
            """),
            {
                "fn": new_first,
                "ln": new_last,
                "em": new_email,
                "ph": new_phone,
                "ev": new_verified,
                "uid": uid,
            },
        )
        if user in session:
            await session.refresh(user)
        else:
            user.first_name = new_first
            user.last_name = new_last
            user.email = new_email
            user.phone = new_phone
            user.is_email_verified = new_verified

    effective_name = f"{new_first or ''} {new_last or ''}".strip() or "Customer"
    effective_email = (new_email or "").strip().lower()
    effective_phone = new_phone

    # Keep the CRM `customers` row synchronized with the user's real identity.
    crm_row = (
        await session.execute(
            text(
                "SELECT id, email, name FROM customers "
                "WHERE business_id = :bid AND (lower(email) = lower(:old_e) OR lower(email) = lower(:new_e)) "
                "ORDER BY CASE WHEN lower(email) = lower(:new_e) THEN 0 ELSE 1 END LIMIT 1"
            ),
            {"bid": business_id, "old_e": old_email, "new_e": effective_email},
        )
    ).mappings().first()

    if crm_row:
        new_crm_email = effective_email
        if crm_row["email"].lower() != effective_email:
            collision = (
                await session.execute(
                    text(
                        "SELECT id FROM customers WHERE business_id = :bid AND lower(email) = lower(:e) AND id != :cid LIMIT 1"
                    ),
                    {"bid": business_id, "e": effective_email, "cid": str(crm_row["id"])},
                )
            ).scalar()
            if collision:
                new_crm_email = crm_row["email"]
        await session.execute(
            text(
                "UPDATE customers SET name = :n, email = :e, phone = COALESCE(:p, phone), updated_at = now() "
                "WHERE id = :cid"
            ),
            {"n": effective_name, "e": new_crm_email, "p": effective_phone, "cid": str(crm_row["id"])},
        )
    else:
        await session.execute(
            text("""
                INSERT INTO customers (id, business_id, name, email, phone)
                VALUES (:id, :bid, :n, :e, :p)
                ON CONFLICT (business_id, email) DO UPDATE
                SET name = CASE WHEN lower(btrim(customers.name)) IN ('', 'customer', 'guest') THEN EXCLUDED.name ELSE customers.name END,
                    phone = COALESCE(customers.phone, EXCLUDED.phone)
            """),
            {"id": str(uuid.uuid4()), "bid": business_id, "n": effective_name, "e": effective_email, "p": effective_phone},
        )

    if restore_user_id is not None:
        await session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(restore_user_id)},
        )
    if effective_email and not is_synthetic_email(effective_email):
        await resolve_email_setup_notification(session, uid, effective_email)


async def ensure_email_setup_notification(
    session: AsyncSession,
    user_id: str,
    email: Optional[str],
) -> None:
    """Create one unread in-app notification prompting the user to add a real email
    if they only have a synthetic @users.elektrix.in (or empty) address."""
    if email and email.strip() and not is_synthetic_email(email):
        return
    await session.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})
    exists = (
        await session.execute(
            text(
                "SELECT 1 FROM notifications "
                "WHERE user_id = :uid AND type = 'account.email_required' AND read_at IS NULL "
                "LIMIT 1"
            ),
            {"uid": str(user_id)},
        )
    ).scalar()
    if exists:
        return
    await session.execute(
        text("""
            INSERT INTO notifications (id, user_id, type, title, body, link, data, created_at)
            VALUES (
                :id,
                :uid,
                'account.email_required',
                'Add your email address',
                'Add your email address to receive order confirmations, GST invoices, and back-in-stock alerts.',
                '/account/profile?setup=email',
                '{"action": "setup_email"}'::jsonb,
                now()
            )
        """),
        {"id": str(uuid.uuid4()), "uid": str(user_id)},
    )


async def resolve_email_setup_notification(
    session: AsyncSession,
    user_id: str,
    email: Optional[str],
) -> None:
    """Mark any unread email-setup reminder as read once a real email is saved."""
    if not email or not email.strip() or is_synthetic_email(email):
        return
    await session.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(user_id)})
    await session.execute(
        text(
            "UPDATE notifications SET read_at = now() "
            "WHERE user_id = :uid AND type = 'account.email_required' AND read_at IS NULL"
        ),
        {"uid": str(user_id)},
    )
