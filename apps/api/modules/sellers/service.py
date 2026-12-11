import asyncio
import hashlib
import json
import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from passlib.hash import argon2
from jose import jwt
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from core.ai_gateway import AIGateway
from core.config import settings
from core.database import async_session_maker
from core.exceptions import DomainException
from core.redis import redis_manager
from core.store import get_store_business_id
from modules.sellers.models import Seller, CatalogDuplicateCandidate

logger = logging.getLogger(__name__)


def _rupees_to_paise(amount: float) -> int:
    """Convert a rupee price/MRP input from the seller portal into integer paise."""
    return int(round(float(amount) * 100))
from modules.sellers.schemas import (
    CategoryApprovalItem,
    CategorySuggestion,
    DuplicateCandidateItem,
    SellerAdminUpdate,
    SellerApplicationCreate,
    SellerApprovalRequest,
    SellerAttachOffer,
    SellerCreateAdmin,
    SellerOrderDetail,
    SellerOrderDetailLine,
    SellerOrderItem,
    SellerProductCreate,
    SellerProductItem,
    SellerProductUpdate,
    SellerProfileUpdate,
    SellerResponse,
    SellerStatusUpdate,
)


def _slugify(text: str) -> str:
    s = text.lower().strip()
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"[\s_-]+", "-", s)
    return re.sub(r"^-+|-+$", "", s)


def _title_case(name: str) -> str:
    words = name.strip().split()
    out = []
    for w in words:
        if w.upper() in ("PC", "PCS", "GPS", "TWS", "ANC", "5G", "4G", "AMOLED", "LED", "USB", "&"):
            out.append(w.upper())
        elif w.lower() in ("and", "or", "of", "in", "for"):
            out.append(w.lower())
        else:
            out.append(w.capitalize())
    res = " ".join(out)
    if res and res[0].islower():
        res = res[0].upper() + res[1:]
    return res


class SellerService:
    OTP_LENGTH = 6
    OTP_TTL_SECONDS = 10 * 60  # 10 minutes

    def __init__(self, session: AsyncSession):
        self.session = session
        self.redis = redis_manager.client

    # -------------------------------------------------------------------------
    # Authentication (Email OTP Only - No Public Registration)
    # -------------------------------------------------------------------------

    async def request_otp(self, email: str) -> Dict[str, Any]:
        norm_email = email.strip().lower()
        stmt = select(Seller).where(func.lower(Seller.email) == norm_email)
        res = await self.session.execute(stmt)
        seller = res.scalar_one_or_none()

        if not seller:
            raise DomainException(
                "No seller account found with this email. Seller registration is by admin invitation only.",
                code="SELLER_NOT_FOUND",
                status_code=403,
            )

        if seller.status != "ACTIVE":
            raise DomainException(
                f"Your seller account is currently {seller.status.lower()}. Please contact Elektrix administration.",
                code="SELLER_INACTIVE",
                status_code=403,
            )

        # Generate 6-digit OTP
        code = f"{secrets.randbelow(10 ** self.OTP_LENGTH):0{self.OTP_LENGTH}d}"
        ident_hash = hashlib.sha256(f"seller:{norm_email}".encode()).hexdigest()
        otp_key = f"auth:seller:otp:{ident_hash}"

        await self.redis.hset(
            otp_key,
            mapping={"code": code, "seller_id": str(seller.id), "n": "0"},
        )
        await self.redis.expire(otp_key, self.OTP_TTL_SECONDS)

        # Queue OTP email in outbox
        from core.models import OutboxEvent
        self.session.add(
            OutboxEvent(
                tenant_id=None,
                type="auth.otp_login",
                payload={
                    "seller_id": str(seller.id),
                    "email": seller.email,
                    "code": code,
                    "first_name": seller.name,
                    "business_name": seller.business_name,
                    "is_seller": True,
                },
            )
        )
        await self.session.commit()

        # Best-effort immediate delivery
        try:
            from modules.notifications.service import NotificationService
            row = await self.session.execute(text(
                "SELECT id FROM outbox_events WHERE type = 'auth.otp_login' AND status = 'pending' "
                "ORDER BY created_at DESC LIMIT 1"
            ))
            eid = row.scalar()
            if eid:
                await NotificationService(self.session).process_outbox_event(str(eid))
        except Exception:
            pass

        return {
            "status": "accepted",
            "message": f"Verification code sent to {seller.email}",
            # In local dev environment, provide code hint for testing
            "debug_code": code if not settings.is_prod else None,
        }

    async def verify_otp(self, email: str, code: str) -> Dict[str, Any]:
        norm_email = email.strip().lower()
        ident_hash = hashlib.sha256(f"seller:{norm_email}".encode()).hexdigest()
        otp_key = f"auth:seller:otp:{ident_hash}"

        data = await self.redis.hgetall(otp_key)
        if not data:
            raise DomainException(
                "OTP expired or not found. Please request a new code.",
                code="OTP_EXPIRED",
                status_code=400,
            )

        stored_code = data.get("code")
        if not stored_code or stored_code != code.strip():
            await self.redis.hincrby(otp_key, "n", 1)
            raise DomainException("Invalid verification code", code="OTP_INVALID", status_code=400)

        # OTP verified -> delete single use
        await self.redis.delete(otp_key)

        stmt = select(Seller).where(func.lower(Seller.email) == norm_email)
        seller = (await self.session.execute(stmt)).scalar_one_or_none()
        if not seller:
            raise DomainException("Seller not found", code="NOT_FOUND", status_code=404)

        # Generate JWT token
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expiration_minutes)
        to_encode = {
            "exp": expire,
            "sub": str(seller.id),
            "seller_id": str(seller.id),
            "business_id": str(seller.id),
            "roles": ["seller"],
            "business_name": seller.business_name,
            "email": seller.email,
            "jti": secrets.token_hex(16),
        }
        token = jwt.encode(
            to_encode, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm
        )

        return {
            "access_token": token,
            "token_type": "bearer",
            "seller": {
                "id": str(seller.id),
                "name": seller.name,
                "business_name": seller.business_name,
                "email": seller.email,
                "city": seller.city,
                "status": seller.status,
                "rating": float(seller.rating),
            },
        }

    async def login_with_password(self, email: str, password: str) -> Dict[str, Any]:
        norm_email = email.strip().lower()

        # 1. Look up seller
        stmt = select(Seller).where(func.lower(Seller.email) == norm_email)
        seller = (await self.session.execute(stmt)).scalar_one_or_none()
        if not seller:
            raise DomainException("Invalid email or password", code="INVALID_CREDENTIALS", status_code=401)

        # 2. Check seller password_hash
        pwd_hash = seller.password_hash
        if not pwd_hash:
            # Check if this email has a password_hash in users table (e.g. admin user)
            u_row = (await self.session.execute(
                text("SELECT password_hash FROM users WHERE lower(email) = :email"),
                {"email": norm_email},
            )).fetchone()
            if u_row and u_row[0]:
                pwd_hash = u_row[0]
                await self.session.execute(
                    text("UPDATE sellers SET password_hash = :hash WHERE id = :sid"),
                    {"hash": pwd_hash, "sid": seller.id},
                )
                await self.session.commit()

        if not pwd_hash or not argon2.verify(password, pwd_hash):
            raise DomainException("Invalid email or password", code="INVALID_CREDENTIALS", status_code=401)

        if seller.status == "SUSPENDED":
            raise DomainException("Seller account is suspended. Please contact admin.", code="SUSPENDED", status_code=403)

        # 3. Check if user is also platform_admin / owner on the canonical store business
        from core.store import get_store_business_id
        store_bid = await get_store_business_id(self.session)
        u_roles_row = (await self.session.execute(
            text("""
                SELECT array_agg(bm.role::text)
                FROM business_members bm
                JOIN users u ON u.id = bm.user_id
                WHERE lower(u.email) = :email
                  AND bm.business_id = :store_bid
            """),
            {"email": norm_email, "store_bid": store_bid},
        )).fetchone()
        u_roles = u_roles_row[0] if (u_roles_row and u_roles_row[0]) else []
        roles = ["seller"]
        if "platform_admin" in u_roles or "owner" in u_roles or norm_email == "admin@elektrix.in":
            roles.append("platform_admin")

        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expiration_minutes)
        to_encode = {
            "exp": expire,
            "sub": str(seller.id),
            "seller_id": str(seller.id),
            "business_id": str(seller.id),
            "roles": roles,
            "business_name": seller.business_name,
            "email": seller.email,
            "jti": secrets.token_hex(16),
        }
        token = jwt.encode(
            to_encode, settings.jwt_secret.get_secret_value(), algorithm=settings.jwt_algorithm
        )

        return {
            "access_token": token,
            "token_type": "bearer",
            "seller": {
                "id": str(seller.id),
                "name": seller.name,
                "business_name": seller.business_name,
                "email": seller.email,
                "city": seller.city,
                "status": seller.status,
                "rating": float(seller.rating),
            },
        }

    async def update_profile(self, seller_id: str, data: SellerProfileUpdate) -> Dict[str, Any]:
        stmt = select(Seller).where(Seller.id == seller_id)
        seller = (await self.session.execute(stmt)).scalar_one_or_none()
        if not seller:
            raise DomainException("Seller not found", code="NOT_FOUND", status_code=404)

        if data.name is not None: seller.name = data.name.strip()
        if data.business_name is not None: seller.business_name = data.business_name.strip()
        if data.contact_person is not None: seller.contact_person = data.contact_person.strip()
        if data.phone is not None: seller.phone = data.phone.strip()
        if data.address is not None: seller.address = data.address.strip()
        if data.address_line2 is not None: seller.address_line2 = data.address_line2.strip()
        if data.city is not None: seller.city = data.city.strip()
        if data.state is not None: seller.state = data.state.strip()
        if data.pincode is not None: seller.pincode = data.pincode.strip()
        if data.gstin is not None: seller.gstin = data.gstin.strip().upper()

        # Also sync business record
        await self.session.execute(text("""
            UPDATE businesses 
            SET name = coalesce(:bname, name),
                contact_phone = coalesce(:phone, contact_phone),
                settings = jsonb_set(
                    coalesce(settings, '{}'::jsonb), 
                    '{city}', 
                    to_jsonb(CAST(:city AS text))
                )
            WHERE id = :sid
        """), {
            "bname": data.business_name,
            "phone": data.phone,
            "city": data.city or "",
            "sid": seller_id,
        })

        await self.session.commit()
        return {
            "id": str(seller.id),
            "name": seller.name,
            "business_name": seller.business_name,
            "contact_person": seller.contact_person,
            "email": seller.email,
            "phone": seller.phone,
            "address": seller.address,
            "address_line2": seller.address_line2,
            "city": seller.city,
            "state": seller.state,
            "pincode": seller.pincode,
            "gstin": seller.gstin,
            "status": seller.status,
            "rating": float(seller.rating),
            "rating_count": seller.rating_count,
        }

    async def change_password(self, seller_id: str, current_password: str, new_password: str) -> Dict[str, Any]:
        stmt = select(Seller).where(Seller.id == seller_id)
        seller = (await self.session.execute(stmt)).scalar_one_or_none()
        if not seller:
            raise DomainException("Seller not found", code="NOT_FOUND", status_code=404)

        if not seller.password_hash or not argon2.verify(current_password, seller.password_hash):
            raise DomainException("Current password is incorrect", code="INVALID_PASSWORD", status_code=400)

        if len(new_password) < 6:
            raise DomainException("New password must be at least 6 characters", code="WEAK_PASSWORD", status_code=400)

        seller.password_hash = argon2.hash(new_password)
        await self.session.execute(text("""
            UPDATE users SET password_hash = :hash WHERE lower(email) = lower(:email)
        """), {"hash": seller.password_hash, "email": seller.email})

        await self.session.commit()
        return {"status": "success", "message": "Password changed successfully"}

    # -------------------------------------------------------------------------
    # Seller Products & Inventory
    # -------------------------------------------------------------------------

    async def list_seller_products(self, seller_id: str) -> List[SellerProductItem]:
        query = text("""
            SELECT 
                p.id, p.name, p.slug, p.sku, p.brand,
                coalesce(sl.price, p.price) as price,
                coalesce(sl.mrp, p.mrp) as mrp,
                p.sale_price,
                coalesce(sl.stock, 0) as stock,
                coalesce(sl.is_active, TRUE) as is_active,
                p.status, p.category_id, p.description, p.warranty_info, p.return_policy, p.specs,
                c.name as category_name,
                pcat.name as parent_category_name,
                p.created_at
            FROM seller_listings sl
            JOIN products p ON p.id = sl.product_id
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN categories pcat ON pcat.id = c.parent_id
            WHERE sl.seller_id = :sid
            ORDER BY p.created_at DESC;
        """)
        res = await self.session.execute(query, {"sid": seller_id})
        rows = res.mappings().all()

        # Load primary image for each product
        prod_ids = [r["id"] for r in rows]
        img_map = {}
        if prod_ids:
            img_res = await self.session.execute(
                text("SELECT product_id, media_url FROM product_media WHERE product_id = ANY(:pids) ORDER BY position ASC"),
                {"pids": prod_ids},
            )
            for pid, url in img_res:
                img_map.setdefault(pid, []).append(url)

        items = []
        for r in rows:
            raw_specs = r.get("specs")
            parsed_specs = []
            if isinstance(raw_specs, list):
                parsed_specs = raw_specs
            elif isinstance(raw_specs, str):
                try:
                    parsed_specs = json.loads(raw_specs)
                except Exception:
                    parsed_specs = []

            pid_str = str(r["id"])
            items.append(
                SellerProductItem(
                    id=pid_str,
                    name=r["name"],
                    slug=r.get("slug"),
                    sku=r.get("sku"),
                    brand=r.get("brand"),
                    price=int(r["price"]),
                    mrp=r.get("mrp"),
                    sale_price=r.get("sale_price"),
                    stock=int(r["stock"]),
                    status=str(r["status"]),
                    category_id=r.get("category_id"),
                    category_name=r.get("category_name"),
                    parent_category_name=r.get("parent_category_name"),
                    description=r.get("description"),
                    warranty_info=r.get("warranty_info"),
                    return_policy=r.get("return_policy"),
                    specs=parsed_specs,
                    images=img_map.get(pid_str, img_map.get(r["id"], [])),
                    created_at=r.get("created_at"),
                )
            )
        return items

    async def get_seller_product(self, seller_id: str, product_id: str) -> Dict[str, Any]:
        query = text("""
            SELECT 
                p.id, p.name, p.slug, p.sku, p.brand,
                coalesce(sl.price, p.price) as price,
                coalesce(sl.mrp, p.mrp) as mrp,
                p.sale_price,
                coalesce(sl.stock, i.on_hand, 0) as stock,
                p.status, p.category_id, p.description, p.warranty_info, p.return_policy, p.specs,
                c.name as category_name,
                c.parent_id as parent_category_id,
                pcat.name as parent_category_name,
                p.seller_id as created_by
            FROM products p
            LEFT JOIN seller_listings sl ON sl.product_id = p.id AND sl.seller_id = :sid
            -- inventory holds one row per (product, business, variant), so a
            -- plain LEFT JOIN multiplies rows and made one_or_none() raise
            -- MultipleResultsFound. Collapse it to a single fallback figure.
            LEFT JOIN LATERAL (
                SELECT sum(i.on_hand) AS on_hand
                FROM inventory i WHERE i.product_id = p.id
            ) i ON true
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN categories pcat ON pcat.id = c.parent_id
            WHERE p.id = :pid AND (p.seller_id = :sid OR sl.seller_id = :sid);
        """)
        res = await self.session.execute(query, {"pid": product_id, "sid": seller_id})
        row = res.mappings().one_or_none()
        if not row:
            raise DomainException("Product not found or access denied", code="NOT_FOUND", status_code=404)

        img_res = await self.session.execute(
            text("SELECT media_url FROM product_media WHERE product_id = :pid ORDER BY position ASC"),
            {"pid": product_id},
        )
        images = [img[0] for img in img_res]

        raw_specs = row.get("specs")
        parsed_specs = []
        if isinstance(raw_specs, list):
            parsed_specs = raw_specs
        elif isinstance(raw_specs, str):
            try:
                parsed_specs = json.loads(raw_specs)
            except Exception:
                parsed_specs = []

        # A seller who proposed catalog edits needs to see that they are waiting
        # on review, and what they asked for, when they reopen this product.
        pending_rows = (await self.session.execute(
            text("""
                SELECT id, changes, status, review_note, created_at
                FROM product_change_requests
                WHERE product_id = :pid AND requested_by_seller_id = :sid
                  AND status = 'PENDING'
                ORDER BY created_at DESC
                LIMIT 1
            """),
            {"pid": product_id, "sid": seller_id},
        )).mappings().first()
        pending_change = None
        if pending_rows:
            changes = pending_rows["changes"]
            if isinstance(changes, str):
                try:
                    changes = json.loads(changes)
                except Exception:
                    changes = {}
            pending_change = {
                "id": str(pending_rows["id"]),
                "changes": changes or {},
                "status": pending_rows["status"],
                "created_at": pending_rows["created_at"],
            }

        return {
            "id": str(row["id"]),
            "name": row["name"],
            "slug": row.get("slug"),
            "sku": row.get("sku"),
            "brand": row.get("brand"),
            "price": int(row["price"]),
            "mrp": row.get("mrp"),
            "sale_price": row.get("sale_price"),
            "stock": int(row["stock"]),
            "status": str(row["status"]),
            "category_id": row.get("category_id"),
            "parent_category_id": row.get("parent_category_id"),
            "category_name": row.get("category_name"),
            "parent_category_name": row.get("parent_category_name"),
            "description": row.get("description"),
            "warranty_info": row.get("warranty_info"),
            "return_policy": row.get("return_policy"),
            "specs": parsed_specs,
            "images": images,
            # Whether this seller entered the shared catalog entry. Only the
            # author (or staff) may edit master-catalog fields; everyone else
            # may only change their own price/stock. The seller portal uses
            # this to render those inputs read-only instead of letting the
            # form submit fields the API will reject with 403.
            "is_author": str(row.get("created_by") or "") == str(seller_id),
            # An open proposal on this product, if any, so the seller form can
            # show "waiting for admin approval" instead of silently reverting.
            "pending_change": pending_change,
        }

    async def search_catalog(self, query: str, brand: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = """
            SELECT 
                p.id, p.name, p.brand, p.category_id, p.price, p.mrp,
                c.name as category_name,
                (SELECT media_url FROM product_media WHERE product_id = p.id ORDER BY position ASC LIMIT 1) as primary_image,
                (SELECT min(price) FROM seller_listings WHERE product_id = p.id AND is_active = TRUE) as lowest_offer_price,
                (SELECT count(*) FROM seller_listings WHERE product_id = p.id AND is_active = TRUE) as seller_count
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE p.status = 'ACTIVE'
        """
        params: Dict[str, Any] = {}
        if brand and brand.strip():
            sql += " AND lower(p.brand) = lower(:brand)"
            params["brand"] = brand.strip()

        if query and query.strip():
            sql += " AND (lower(p.name) LIKE :q OR lower(p.brand) LIKE :q OR lower(c.name) LIKE :q)"
            params["q"] = f"%{query.strip().lower()}%"

        sql += " ORDER BY p.created_at DESC LIMIT 20;"

        res = await self.session.execute(text(sql), params)
        rows = res.mappings().all()
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "brand": r.get("brand"),
                "category_id": r.get("category_id"),
                "category_name": r.get("category_name"),
                "price": int(r["price"]),
                "mrp": r.get("mrp"),
                "image": r.get("primary_image"),
                "lowest_offer_price": r.get("lowest_offer_price") or int(r["price"]),
                "seller_count": int(r.get("seller_count") or 1),
            }
            for r in rows
        ]

    async def _ensure_seller_business(self, seller_id: str) -> None:
        """Ensure the seller has a backing `businesses` row required by `seller_listings` FK."""
        async with async_session_maker() as root_session:
            biz_exists = (await root_session.execute(
                text("SELECT id FROM businesses WHERE id = :sid"),
                {"sid": seller_id},
            )).scalar()
            if biz_exists:
                return
            row = (await root_session.execute(
                text("SELECT coalesce(business_name, name, 'Seller') AS sname, coalesce(email, 'admin@elektrix.in') AS semail FROM sellers WHERE id = :sid"),
                {"sid": seller_id},
            )).mappings().first()
            s_name = row["sname"] if row else "Seller"
            s_email = row["semail"] if row else "admin@elektrix.in"
            await root_session.execute(
                text("""
                    INSERT INTO businesses (id, name, slug, is_active, is_seller, settings, contact_email)
                    VALUES (:sid, :name, :slug, TRUE, TRUE, '{}'::json, :email)
                    ON CONFLICT (id) DO NOTHING;
                """),
                {
                    "sid": seller_id,
                    "name": s_name,
                    "slug": _slugify(s_name) + f"-{seller_id[:6]}",
                    "email": s_email,
                },
            )
            await root_session.commit()

    async def attach_seller_offer(self, seller_id: str, data: SellerAttachOffer, actor=None) -> Dict[str, Any]:
        import uuid
        from modules.audit.models import ActorType
        from modules.audit.service import Actor, AuditService

        prod = (await self.session.execute(
            text("SELECT id, name, price, mrp FROM products WHERE id = :pid AND status != 'ARCHIVED'"),
            {"pid": data.product_id},
        )).fetchone()
        if not prod:
            raise DomainException("Product not found in catalog", code="NOT_FOUND", status_code=404)

        if data.price <= 0:
            raise DomainException("Selling price must be greater than 0", code="INVALID_PRICE", status_code=400)
        if data.mrp is not None and data.mrp < data.price:
            raise DomainException("List Price / MRP cannot be lower than Selling Price", code="INVALID_MRP", status_code=400)
        if data.stock < 0:
            raise DomainException("Stock units cannot be negative", code="INVALID_STOCK", status_code=400)

        price_paise = _rupees_to_paise(data.price)
        mrp_paise = _rupees_to_paise(data.mrp) if data.mrp is not None else price_paise

        store_bid = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})

        await self._ensure_seller_business(seller_id)

        # Get seller's current real rating & count
        s_row = (await self.session.execute(
            text("SELECT coalesce(rating, 0.00), coalesce(rating_count, 0) FROM sellers WHERE id = :sid"),
            {"sid": seller_id},
        )).fetchone()
        cur_rating = float(s_row[0]) if s_row else 0.0
        cur_count = int(s_row[1]) if s_row else 0

        lid = str(uuid.uuid4())
        try:
            await self.session.execute(text("""
                INSERT INTO seller_listings (
                    id, product_id, seller_id, sku, price, mrp, stock, is_active,
                    condition, estimated_delivery_days, rating, rating_count
                )
                VALUES (:id, :pid, :sid, :sku, :price, :mrp, :stock, TRUE, :cond, :days, :rating, :rcount)
                ON CONFLICT (seller_id, product_id) DO UPDATE SET
                    price = EXCLUDED.price,
                    mrp = EXCLUDED.mrp,
                    stock = EXCLUDED.stock,
                    condition = EXCLUDED.condition,
                    estimated_delivery_days = EXCLUDED.estimated_delivery_days,
                    is_active = TRUE,
                    updated_at = NOW();
            """), {
                "id": lid,
                "pid": data.product_id,
                "sid": seller_id,
                "sku": data.sku or f"SKU-{data.product_id[:8].upper()}",
                "price": price_paise,
                "mrp": mrp_paise,
                "stock": data.stock,
                "cond": data.condition or "NEW",
                "days": data.estimated_delivery_days or 3,
                "rating": cur_rating,
                "rcount": cur_count,
            })
            await AuditService(self.session).record(
                actor=actor or Actor(
                    type=ActorType.SELLER.value, id=seller_id, role="seller",
                    business_id=store_bid,
                ),
                action="listing.attached", entity_type="product",
                entity_id=data.product_id, entity_label=prod[1],
                after={"price": price_paise, "mrp": mrp_paise, "stock": data.stock,
                       "condition": data.condition or "NEW",
                       "estimated_delivery_days": data.estimated_delivery_days or 3},
                metadata={"catalog": "shared", "source": "attach_offer"},
            )
            await self.session.commit()
            return {"status": "success", "message": f"Added offer for '{prod[1]}' to your inventory!"}
        except IntegrityError as ie:
            await self.session.rollback()
            err_str = str(ie.orig or ie)
            logger.error("Database integrity error in attach_seller_offer: %s", err_str)
            raise DomainException("Database error attaching offer: " + err_str, code="INTEGRITY_ERROR", status_code=400)
        except Exception as ex:
            await self.session.rollback()
            logger.exception("Unexpected error in attach_seller_offer: %s", ex)
            raise DomainException(f"Failed to attach offer: {str(ex)}", code="ATTACH_OFFER_FAILED", status_code=400)

    async def create_seller_product(self, seller_id: str, data: SellerProductCreate, actor=None) -> Dict[str, Any]:
        """Add a product to the shared ELEKTRIX catalog and open a seller offer.

        Catalog and stock are deliberately separate concerns:
          * the `products` row belongs to the ELEKTRIX store tenant and is
            visible to every seller and to the storefront — anyone may add a
            product and every seller may sell it;
          * the seller owns a `seller_listings` row (price + stock), and that is
            the only thing private to them.

        `products.seller_id` is written as provenance (who entered the product
        into the catalog), never as ownership.
        """
        import uuid
        from modules.products.models import Product, ProductMedia, ProductStatus
        from modules.inventory.models import Inventory

        # Validation: Product title
        prod_title = data.name.strip() if data.name else ""
        if len(prod_title) < 2:
            raise DomainException("Product title must be at least 2 characters long", code="INVALID_TITLE", status_code=400)

        # Validation: Price and MRP
        if data.price <= 0:
            raise DomainException("Selling price must be greater than 0", code="INVALID_PRICE", status_code=400)
        if data.mrp is not None and data.mrp < data.price:
            raise DomainException("List Price / MRP cannot be lower than Selling Price", code="INVALID_MRP", status_code=400)
        if data.stock < 0:
            raise DomainException("Stock units cannot be negative", code="INVALID_STOCK", status_code=400)

        price_paise = _rupees_to_paise(data.price)
        mrp_paise = _rupees_to_paise(data.mrp) if data.mrp is not None else price_paise

        # Every product lives in the shared store tenant, whoever adds it.
        store_bid = await get_store_business_id(self.session)

        # Set PostgreSQL RLS context variable so brand, product, and inventory queries pass RLS
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})

        # Category sanitization & validation
        clean_category_id = data.category_id.strip() if (data.category_id and data.category_id.strip()) else None
        if clean_category_id:
            cat_exists = (await self.session.execute(
                text("SELECT id FROM categories WHERE id = :cid"),
                {"cid": clean_category_id}
            )).scalar()
            if not cat_exists:
                raise DomainException(
                    f"Selected category does not exist in catalog. Please choose a valid category or suggest a new one.",
                    code="INVALID_CATEGORY",
                    status_code=400,
                )

        # Brand handling: case-insensitive check and conflict-safe insertion
        brand_name = "ELEKTRIX"
        if data.brand and data.brand.strip():
            b_name = data.brand.strip()
            existing_brand = (await self.session.execute(
                text("SELECT name FROM brands WHERE business_id = :bid AND LOWER(name) = LOWER(:name) LIMIT 1"),
                {"bid": store_bid, "name": b_name}
            )).scalar()
            if existing_brand:
                brand_name = existing_brand
            else:
                brand_name = b_name
                b_slug = _slugify(b_name)
                await self.session.execute(text("""
                    INSERT INTO brands (id, business_id, name, slug)
                    VALUES (:id, :bid, :name, :slug)
                    ON CONFLICT (business_id, name) DO NOTHING;
                """), {"id": str(uuid.uuid4()), "bid": store_bid, "name": brand_name, "slug": b_slug})

        await self._ensure_seller_business(seller_id)

        pid = str(uuid.uuid4())
        slug = _slugify(prod_title) + f"-{pid[:6]}"
        prod_sku = data.sku.strip() if (data.sku and data.sku.strip()) else f"SKU-{pid[:8].upper()}"

        # Check duplicate SKU within the store
        existing_sku = (await self.session.execute(
            text("SELECT id, name FROM products WHERE business_id = :bid AND sku = :sku LIMIT 1"),
            {"bid": store_bid, "sku": prod_sku}
        )).fetchone()
        if existing_sku:
            raise DomainException(
                f"SKU '{prod_sku}' is already assigned to '{existing_sku[1]}'. Please enter a unique SKU code.",
                code="DUPLICATE_SKU",
                status_code=400,
            )

        # Clean specs safely
        cleaned_specs = []
        if data.specs:
            for s in data.specs:
                if isinstance(s, dict):
                    k = str(s.get("name") or s.get("key") or "").strip()
                    v = str(s.get("value") or s.get("val") or "").strip()
                else:
                    k = str(getattr(s, "name", "")).strip()
                    v = str(getattr(s, "value", "")).strip()
                if k and v:
                    cleaned_specs.append({"name": k, "value": v})

        try:
            product = Product(
                id=pid,
                business_id=store_bid,
                seller_id=seller_id,
                name=prod_title,
                slug=slug,
                brand=brand_name,
                category_id=clean_category_id,
                price=price_paise,
                mrp=mrp_paise,
                sku=prod_sku,
                description=data.description.strip() if data.description else None,
                warranty_info=data.warranty_info.strip() if data.warranty_info else None,
                return_policy=data.return_policy.strip() if data.return_policy else None,
                specs=cleaned_specs,
                status=ProductStatus.ACTIVE,
            )
            self.session.add(product)

            # The global inventory row is the store's own stock pool. A seller
            # adding a product must not seed it with their units — those live
            # on their listing, otherwise one seller's stock-take would change
            # what every other seller appears to have.
            inv_exists = (await self.session.execute(
                text("SELECT 1 FROM inventory WHERE product_id = :pid"),
                {"pid": pid},
            )).first()
            if not inv_exists:
                inv = Inventory(
                    id=str(uuid.uuid4()),
                    product_id=pid,
                    business_id=store_bid,
                    on_hand=0,
                    reserved=0,
                )
                self.session.add(inv)

            # Flush pending ORM objects (Product, Inventory) so foreign keys in raw SQL pass
            await self.session.flush()

            # Seller listing
            s_row = (await self.session.execute(
                text("SELECT coalesce(rating, 0.00), coalesce(rating_count, 0) FROM sellers WHERE id = :sid"),
                {"sid": seller_id},
            )).fetchone()
            cur_rating = float(s_row[0]) if s_row else 0.0
            cur_count = int(s_row[1]) if s_row else 0

            await self.session.execute(text("""
                INSERT INTO seller_listings (
                    id, product_id, seller_id, sku, price, mrp, stock, is_active, 
                    condition, estimated_delivery_days, rating, rating_count
                )
                VALUES (:id, :pid, :sid, :sku, :price, :mrp, :stock, TRUE, 'NEW', 3, :rating, :rcount)
                ON CONFLICT (seller_id, product_id) DO UPDATE SET
                    price = EXCLUDED.price,
                    mrp = EXCLUDED.mrp,
                    stock = EXCLUDED.stock,
                    condition = 'NEW',
                    is_active = TRUE,
                    updated_at = NOW();
            """), {
                "id": str(uuid.uuid4()),
                "pid": pid,
                "sid": seller_id,
                "sku": prod_sku,
                "price": price_paise,
                "mrp": mrp_paise,
                "stock": data.stock,
                "rating": cur_rating,
                "rcount": cur_count,
            })

            # Media
            if data.images:
                for idx, img_url in enumerate(data.images):
                    if img_url and img_url.strip():
                        self.session.add(
                            ProductMedia(
                                id=str(uuid.uuid4()),
                                product_id=pid,
                                media_url=img_url.strip(),
                                position=idx,
                            )
                        )

            # Audit: the catalog entry and the opening stock are separate facts.
            # Written in the same transaction as the product itself.
            from modules.audit.models import ActorType
            from modules.audit.service import Actor, AuditService
            audit_actor = actor or Actor(
                type=ActorType.SELLER.value, id=seller_id, role="seller",
                business_id=store_bid,
            )
            await AuditService(self.session).record(
                actor=audit_actor,
                action="product.created",
                entity_type="product",
                entity_id=pid,
                entity_label=prod_title,
                after={
                    "name": prod_title,
                    "sku": prod_sku,
                    "brand": brand_name,
                    "category_id": clean_category_id,
                    "price": price_paise,
                    "mrp": mrp_paise,
                    "status": "ACTIVE",
                    "business_id": store_bid,
                    "seller_id": seller_id,
                },
                metadata={
                    "catalog": "shared",
                    "source": "seller_portal",
                    "listing": {
                        "seller_id": seller_id,
                        "price": price_paise,
                        "mrp": mrp_paise,
                        "stock": data.stock,
                    },
                },
            )
            await self.session.commit()

            return {"id": pid, "name": prod_title, "slug": slug, "status": "created"}

        except IntegrityError as ie:
            await self.session.rollback()
            err_str = str(ie.orig or ie)
            logger.error("Database integrity error creating product: %s", err_str)
            if "uq_brands_business_name" in err_str:
                raise DomainException("A brand with this name already exists in your catalog.", code="DUPLICATE_BRAND", status_code=400)
            elif "fk_products_category_id" in err_str:
                raise DomainException("The selected category is invalid or no longer exists. Please choose a valid category.", code="INVALID_CATEGORY", status_code=400)
            elif "uq_seller_product" in err_str:
                raise DomainException("You already have an active listing for this product in your inventory.", code="DUPLICATE_LISTING", status_code=400)
            elif "products_sku" in err_str or ("unique constraint" in err_str.lower() and "sku" in err_str.lower()):
                raise DomainException(f"SKU '{prod_sku}' is already in use. Please enter a different SKU.", code="DUPLICATE_SKU", status_code=400)
            else:
                msg = err_str.split("DETAIL:")[-1].strip() if "DETAIL:" in err_str else err_str
                raise DomainException(f"Database constraint violation: {msg}", code="INTEGRITY_ERROR", status_code=400)
        except DomainException:
            await self.session.rollback()
            raise
        except Exception as ex:
            await self.session.rollback()
            logger.exception("Unexpected error creating seller product: %s", ex)
            raise DomainException(f"Failed to create product: {str(ex)}", code="PRODUCT_CREATION_FAILED", status_code=400)

    async def update_seller_product(
        self, seller_id: str, product_id: str, data: SellerProductUpdate, actor=None
    ) -> Dict[str, Any]:
        """Update a seller's offer, and optionally the shared catalog entry.

        Separation of concerns (shared catalog):
          * price / stock / visibility belong to the seller's own listing and
            are always editable by that seller;
          * name / brand / category / description / specs / images are *master
            catalog* data shared by every seller, so they are writable only by
            whoever entered the product, or by staff.

        A seller who lists someone else's product may change their price and
        stock but must not rewrite the canonical product everyone else sells.
        """
        import uuid
        from modules.products.models import ProductMedia
        from modules.audit.models import ActorType
        from modules.audit.service import Actor, AuditService

        store_bid = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})

        before_row = (await self.session.execute(
            text("""
                SELECT p.id, p.name, p.sku, p.brand, p.price, p.mrp, p.status,
                       p.category_id, p.description, p.warranty_info, p.return_policy,
                       p.seller_id AS created_by,
                       sl.id AS listing_id, sl.price AS listing_price,
                       sl.mrp AS listing_mrp, sl.stock AS listing_stock
                FROM products p
                LEFT JOIN seller_listings sl
                       ON sl.product_id = p.id AND sl.seller_id = :sid
                WHERE p.id = :pid
            """),
            {"pid": product_id, "sid": seller_id},
        )).mappings().first()

        if not before_row:
            raise DomainException("Product not found", code="NOT_FOUND", status_code=404)

        is_author = str(before_row["created_by"] or "") == str(seller_id)
        is_staff = bool(getattr(actor, "type", None) in (
            ActorType.STAFF.value, ActorType.ADMIN.value
        )) if actor else False

        if not before_row["listing_id"] and not is_author and not is_staff:
            raise DomainException(
                "You do not have an offer on this product", code="NOT_FOUND", status_code=404
            )

        # ---- Master catalog fields: author or staff only -------------------
        catalog_fields = {
            "name": (lambda v: v.strip()),
            "brand": (lambda v: v.strip()),
            "category_id": (lambda v: v),
            "description": (lambda v: v),
            "warranty_info": (lambda v: v),
            "return_policy": (lambda v: v),
        }
        requested_catalog = [f for f in catalog_fields if getattr(data, f, None) is not None]
        if data.specs is not None:
            requested_catalog.append("specs")
        if data.images is not None:
            requested_catalog.append("images")

        # `status` is the shared product's state for the author, but for anyone
        # else it means "show or hide my own offer" — their listing, not the
        # catalog. It is therefore applied immediately below, never queued.
        if data.status is not None and (is_author or is_staff):
            requested_catalog.append("status")

        # A seller who did not author the catalog entry cannot rewrite shared
        # data directly — but they can submit their proposed values for admin
        # approval. Price and stock still apply immediately below.
        pending_request_id: Optional[str] = None
        if requested_catalog and not (is_author or is_staff):
            pending_request_id = await self._submit_change_request(
                seller_id=seller_id,
                product_id=product_id,
                data=data,
                fields=requested_catalog,
                actor=actor,
                store_bid=store_bid,
            )
            if pending_request_id:
                # Do not fall through to the catalog UPDATE below: the proposal
                # must not take effect before it is approved.
                requested_catalog = []

        updates = []
        params: Dict[str, Any] = {"pid": product_id, "sid": seller_id}

        if data.price is not None and data.price <= 0:
            raise DomainException("Selling price must be greater than 0", code="INVALID_PRICE", status_code=400)
        if data.stock is not None and data.stock < 0:
            raise DomainException("Stock units cannot be negative", code="INVALID_STOCK", status_code=400)

        p_paise = _rupees_to_paise(data.price) if data.price is not None else None
        m_paise = _rupees_to_paise(data.mrp) if data.mrp is not None else None

        eff_price = p_paise if p_paise is not None else (before_row["listing_price"] or before_row["price"])
        eff_mrp = m_paise if m_paise is not None else (before_row["listing_mrp"] or before_row["mrp"])
        if m_paise is not None and eff_price is not None and m_paise < eff_price:
            raise DomainException(
                "List Price / MRP cannot be lower than Selling Price",
                code="INVALID_MRP",
                status_code=400,
            )
        if p_paise is not None and eff_mrp is not None and eff_mrp < p_paise and m_paise is None:
            # Auto-bump MRP to match selling price when seller raises price without editing MRP
            m_paise = p_paise

        if p_paise is not None:
            updates.append("price = :price")
            params["price"] = p_paise
        if m_paise is not None:
            updates.append("mrp = :mrp")
            params["mrp"] = m_paise
        for field in ("status", "category_id", "description", "warranty_info", "return_policy"):
            if getattr(data, field, None) is not None:
                updates.append(f"{field} = :{field}")
                params[field] = getattr(data, field)
        if data.name is not None:
            updates.append("name = :name")
            params["name"] = data.name.strip()
        if data.brand is not None:
            updates.append("brand = :brand")
            params["brand"] = data.brand.strip()
        if data.specs is not None:
            cleaned_specs = []
            for s in data.specs:
                if isinstance(s, dict):
                    k = str(s.get("name") or s.get("key") or "").strip()
                    v = str(s.get("value") or s.get("val") or "").strip()
                else:
                    k = str(getattr(s, "name", "")).strip()
                    v = str(getattr(s, "value", "")).strip()
                if k and v:
                    cleaned_specs.append({"name": k, "value": v})
            updates.append("specs = CAST(:specs AS json)")
            params["specs"] = json.dumps(cleaned_specs)

        # Only author/staff reach here with catalog fields populated; guard the
        # write itself so a listing-only seller cannot slip through.
        if updates and (is_author or is_staff):
            sql = f"UPDATE products SET {', '.join(updates)}, updated_at = NOW() WHERE id = :pid"
            await self.session.execute(text(sql), params)

        # ---- The seller's own offer ---------------------------------------
        # Stock and price are per-seller. The global `inventory` row is the
        # store's pool and is never overwritten by a seller stock-take, or one
        # seller would silently change every other seller's availability.
        if data.stock is not None:
            await self.session.execute(
                text("""
                    UPDATE seller_listings SET stock = :stock, updated_at = NOW()
                    WHERE product_id = :pid AND seller_id = :sid
                """),
                {"stock": data.stock, "pid": product_id, "sid": seller_id},
            )

        if p_paise is not None or m_paise is not None:
            await self.session.execute(
                text("""
                    UPDATE seller_listings
                    SET price = COALESCE(:price, price),
                        mrp = COALESCE(:mrp, mrp),
                        updated_at = NOW()
                    WHERE product_id = :pid AND seller_id = :sid
                """),
                {"price": p_paise, "mrp": m_paise, "pid": product_id, "sid": seller_id},
            )

        # A listing-only seller's status choice toggles their own offer on the
        # storefront; it must not gate on catalog permissions.
        if data.status is not None and not (is_author or is_staff):
            await self.session.execute(
                text("""
                    UPDATE seller_listings
                    SET is_active = :active, updated_at = NOW()
                    WHERE product_id = :pid AND seller_id = :sid
                """),
                {
                    "active": str(data.status).upper() == "ACTIVE",
                    "pid": product_id,
                    "sid": seller_id,
                },
            )

        # Keep master `products.price` and `products.mrp` aligned with the winning
        # active seller offer so storefront listings, homepage catalogues, search,
        # related products, and price filters all reflect seller changes immediately.
        if p_paise is not None or m_paise is not None or data.stock is not None or data.status is not None:
            winning_offer = (await self.session.execute(
                text("""
                    SELECT price, mrp FROM seller_listings
                    WHERE product_id = :pid AND is_active = TRUE
                    ORDER BY (stock > 0) DESC, price ASC, rating DESC
                    LIMIT 1
                """),
                {"pid": product_id},
            )).mappings().first()
            if winning_offer:
                await self.session.execute(
                    text("""
                        UPDATE products
                        SET price = :wp,
                            mrp = COALESCE(:wm, mrp),
                            updated_at = NOW()
                        WHERE id = :pid
                    """),
                    {
                        "wp": int(winning_offer["price"]),
                        "wm": int(winning_offer["mrp"]) if winning_offer["mrp"] is not None else None,
                        "pid": product_id,
                    },
                )

        # Images are master-catalog media, gated above with the other fields.
        if data.images is not None and (is_author or is_staff):
            await self.session.execute(
                text("DELETE FROM product_media WHERE product_id = :pid"),
                {"pid": product_id},
            )
            for idx, img_url in enumerate(data.images):
                if img_url and img_url.strip():
                    self.session.add(
                        ProductMedia(
                            id=str(uuid.uuid4()),
                            product_id=product_id,
                            media_url=img_url.strip(),
                            position=idx,
                        )
                    )

        # ---- Audit ---------------------------------------------------------
        audit_actor = actor or Actor(
            type=ActorType.SELLER.value, id=seller_id, role="seller",
            business_id=store_bid,
        )
        after_row = (await self.session.execute(
            text("""
                SELECT p.name, p.sku, p.brand, p.price, p.mrp, p.status, p.category_id,
                       sl.price AS listing_price, sl.mrp AS listing_mrp, sl.stock AS listing_stock
                FROM products p
                LEFT JOIN seller_listings sl
                       ON sl.product_id = p.id AND sl.seller_id = :sid
                WHERE p.id = :pid
            """),
            {"pid": product_id, "sid": seller_id},
        )).mappings().first()

        before_state = {
            "name": before_row["name"], "brand": before_row["brand"],
            "price": before_row["price"], "mrp": before_row["mrp"],
            "status": before_row["status"], "category_id": before_row["category_id"],
            "listing_price": before_row["listing_price"],
            "listing_stock": before_row["listing_stock"],
        }
        after_state = {
            "name": after_row["name"], "brand": after_row["brand"],
            "price": after_row["price"], "mrp": after_row["mrp"],
            "status": after_row["status"], "category_id": after_row["category_id"],
            "listing_price": after_row["listing_price"],
            "listing_stock": after_row["listing_stock"],
        }
        await AuditService(self.session).record(
            actor=audit_actor,
            action="product.updated",
            entity_type="product",
            entity_id=product_id,
            entity_label=after_row["name"],
            before=before_state,
            after=after_state,
            metadata={
                "catalog_edit": bool(requested_catalog) and (is_author or is_staff),
                "offer_only": not (is_author or is_staff),
                "is_author": is_author,
                "change_request_id": pending_request_id,
            },
        )

        await self.session.commit()
        if pending_request_id:
            return {
                "status": "pending_approval",
                "product_id": product_id,
                "change_request_id": pending_request_id,
                "message": (
                    "Your price and stock were saved. The catalog details you edited "
                    "have been sent to ELEKTRIX for approval."
                ),
            }
        return {"status": "updated", "product_id": product_id}

    # -------------------------------------------------------------------------
    # Catalog change requests (seller proposes, admin approves)
    # -------------------------------------------------------------------------

    # Fields of `products` a seller may propose changing, mapped to their
    # column. Price/mrp/stock are absent on purpose: those are the seller's own
    # offer and are applied immediately.
    CATALOG_REQUEST_FIELDS = (
        "name", "brand", "category_id", "description",
        "warranty_info", "return_policy", "specs", "images", "status",
    )

    async def _submit_change_request(
        self,
        seller_id: str,
        product_id: str,
        data: "SellerProductUpdate",
        fields: List[str],
        actor,
        store_bid: str,
    ) -> Optional[str]:
        """Insert (or replace) this seller's pending proposal for a product.

        Returns the request id, or None when nothing actually differs from the
        catalog — in which case there is nothing to review.
        """
        import uuid
        from modules.audit.models import ActorType
        from modules.audit.service import Actor as AuditActor, AuditService

        current = (await self.session.execute(
            text("""
                SELECT name, brand, category_id, description,
                       warranty_info, return_policy, specs, status
                FROM products WHERE id = :pid
            """),
            {"pid": product_id},
        )).mappings().first()
        if not current:
            raise DomainException("Product not found", code="NOT_FOUND", status_code=404)

        # Images live in product_media, not on the products row. Without this
        # the comparison below would always see "no current images" and queue a
        # bogus request for every seller who only changed their price.
        current_images = [
            r[0] for r in (await self.session.execute(
                text("SELECT media_url FROM product_media WHERE product_id = :pid ORDER BY position ASC"),
                {"pid": product_id},
            )).all()
        ]
        current = {**dict(current), "images": current_images}

        changes: Dict[str, Any] = {}
        for field in fields:
            value = getattr(data, field, None)
            if value is None:
                continue
            if field == "name" or field == "brand":
                value = value.strip()
            if field == "specs":
                cleaned = []
                for s in value:
                    if isinstance(s, dict):
                        k = str(s.get("name") or s.get("key") or "").strip()
                        v = str(s.get("value") or s.get("val") or "").strip()
                    else:
                        k = str(getattr(s, "name", "")).strip()
                        v = str(getattr(s, "value", "")).strip()
                    if k and v:
                        cleaned.append({"name": k, "value": v})
                value = cleaned
            if field == "images":
                value = [u.strip() for u in value if u and str(u).strip()]

            old = current.get(field)
            # jsonb columns come back from asyncpg as JSON text, while the
            # incoming value is a Python list. Decode before comparing, or every
            # re-save of an unchanged spec sheet would queue a pointless request.
            if isinstance(old, str):
                try:
                    old = json.loads(old)
                except Exception:
                    pass
            if field == "category_id":
                old_cmp = str(old) if old is not None else None
                new_cmp = str(value) if value is not None else None
                if new_cmp == old_cmp:
                    continue
            else:
                # Compare on a normalised form so a JSON-decoded specs list and
                # a re-serialised one do not register as a change.
                if json.dumps(old, sort_keys=True, default=str) == json.dumps(
                    value, sort_keys=True, default=str
                ):
                    continue
            changes[field] = value

        if not changes:
            return None

        # Replace any open proposal from this seller for this product. The row
        # is amended in place rather than deleted: the table is a review trail,
        # and the application role has no DELETE grant on it.
        existing = (await self.session.execute(
            text("""
                SELECT id FROM product_change_requests
                WHERE product_id = :pid AND requested_by_seller_id = :sid
                  AND status = 'PENDING'
                ORDER BY created_at DESC
                LIMIT 1
            """),
            {"pid": product_id, "sid": seller_id},
        )).first()

        if existing:
            req_id = str(existing[0])
            await self.session.execute(
                text("""
                    UPDATE product_change_requests
                    SET changes = CAST(:changes AS jsonb),
                        review_note = NULL, reviewed_by = NULL,
                        reviewed_by_email = NULL, reviewed_at = NULL,
                        updated_at = NOW()
                    WHERE id = :id
                """),
                {"id": req_id, "changes": json.dumps(changes, default=str)},
            )
        else:
            req_id = str(uuid.uuid4())
            await self.session.execute(
                text("""
                    INSERT INTO product_change_requests
                        (id, product_id, requested_by_seller_id, business_id, changes, status)
                    VALUES
                        (:id, :pid, :sid, :bid, CAST(:changes AS jsonb), 'PENDING')
                """),
                {
                    "id": req_id,
                    "pid": product_id,
                    "sid": seller_id,
                    "bid": str(store_bid),
                    "changes": json.dumps(changes, default=str),
                },
            )

        audit_actor = actor or AuditActor(
            type=ActorType.SELLER.value, id=seller_id, role="seller",
            business_id=store_bid,
        )
        await AuditService(self.session).record(
            actor=audit_actor,
            action="product.change_requested",
            entity_type="product_change_request",
            entity_id=req_id,
            entity_label=current["name"],
            after={"product_id": product_id, "changes": changes},
            metadata={"fields": sorted(changes.keys())},
        )
        return req_id

    async def list_my_change_requests(self, seller_id: str) -> List[Dict[str, Any]]:
        rows = (await self.session.execute(
            text("""
                SELECT pcr.id, pcr.product_id, pcr.status, pcr.changes,
                       pcr.review_note, pcr.reviewed_at, pcr.created_at,
                       p.name AS product_name, p.sku AS product_sku
                FROM product_change_requests pcr
                JOIN products p ON p.id = pcr.product_id
                WHERE pcr.requested_by_seller_id = :sid
                ORDER BY pcr.created_at DESC
                LIMIT 100
            """),
            {"sid": seller_id},
        )).mappings().all()
        return [self._change_request_row(r) for r in rows]

    async def withdraw_change_request(self, seller_id: str, request_id: str) -> Dict[str, Any]:
        from modules.audit.models import ActorType
        from modules.audit.service import Actor as AuditActor, AuditService

        row = (await self.session.execute(
            text("""
                SELECT id, status FROM product_change_requests
                WHERE id = :id AND requested_by_seller_id = :sid
            """),
            {"id": request_id, "sid": seller_id},
        )).first()
        if not row:
            raise DomainException("Change request not found", code="NOT_FOUND", status_code=404)
        if str(row[1]) != "PENDING":
            raise DomainException(
                "Only a pending request can be withdrawn.",
                code="INVALID_STATE", status_code=400,
            )
        await self.session.execute(
            text("""
                UPDATE product_change_requests
                SET status = 'WITHDRAWN', updated_at = NOW()
                WHERE id = :id
            """),
            {"id": request_id},
        )
        store_bid = await get_store_business_id(self.session)
        await AuditService(self.session).record(
            actor=AuditActor(type=ActorType.SELLER.value, id=seller_id, role="seller",
                             business_id=store_bid),
            action="product.change_withdrawn",
            entity_type="product_change_request",
            entity_id=request_id,
            before={"status": "PENDING"},
            after={"status": "WITHDRAWN"},
        )
        await self.session.commit()
        return {"status": "WITHDRAWN", "request_id": request_id}

    async def list_pending_change_requests(self, status_filter: str = "PENDING") -> List[Dict[str, Any]]:
        """Admin review queue. `status_filter` may be PENDING/APPROVED/REJECTED/ALL."""
        where = "" if status_filter.upper() == "ALL" else "WHERE pcr.status = :status"
        params: Dict[str, Any] = {}
        if where:
            params["status"] = status_filter.upper()
        rows = (await self.session.execute(
            text(f"""
                SELECT pcr.id, pcr.product_id, pcr.requested_by_seller_id, pcr.status,
                       pcr.changes, pcr.review_note, pcr.reviewed_by,
                       pcr.reviewed_by_email, pcr.reviewed_at, pcr.created_at,
                       p.name AS product_name, p.sku AS product_sku,
                       p.name AS cur_name, p.brand AS cur_brand,
                       p.category_id AS cur_category_id, p.description AS cur_description,
                       p.warranty_info AS cur_warranty_info,
                       p.return_policy AS cur_return_policy,
                       p.specs AS cur_specs, p.status AS cur_status,
                       coalesce(s.business_name, s.name) AS seller_name
                FROM product_change_requests pcr
                JOIN products p ON p.id = pcr.product_id
                LEFT JOIN sellers s ON s.id = pcr.requested_by_seller_id
                {where}
                ORDER BY pcr.created_at DESC
                LIMIT 200
            """),
            params,
        )).mappings().all()

        out = []
        for r in rows:
            item = self._change_request_row(r)
            item["requested_by_seller_id"] = str(r["requested_by_seller_id"])
            item["seller_name"] = r.get("seller_name")
            item["current_values"] = {
                "name": r.get("cur_name"),
                "brand": r.get("cur_brand"),
                "category_id": str(r["cur_category_id"]) if r.get("cur_category_id") else None,
                "description": r.get("cur_description"),
                "warranty_info": r.get("cur_warranty_info"),
                "return_policy": r.get("cur_return_policy"),
                "specs": r.get("cur_specs"),
                "status": r.get("cur_status"),
            }
            out.append(item)
        return out

    @staticmethod
    def _change_request_row(r) -> Dict[str, Any]:
        changes = r.get("changes")
        if isinstance(changes, str):
            try:
                changes = json.loads(changes)
            except Exception:
                changes = {}
        return {
            "id": str(r["id"]),
            "product_id": str(r["product_id"]),
            "product_name": r.get("product_name"),
            "product_sku": r.get("product_sku"),
            "requested_by_seller_id": (
                str(r["requested_by_seller_id"]) if r.get("requested_by_seller_id") else ""
            ),
            "seller_name": r.get("seller_name"),
            "changes": changes or {},
            "status": r["status"],
            "review_note": r.get("review_note"),
            "reviewed_by": str(r["reviewed_by"]) if r.get("reviewed_by") else None,
            "reviewed_by_email": r.get("reviewed_by_email"),
            "reviewed_at": r.get("reviewed_at"),
            "created_at": r.get("created_at"),
        }

    async def approve_change_request(self, request_id: str, note: Optional[str], actor) -> Dict[str, Any]:
        """Apply an approved proposal to the catalog and close the request."""
        import uuid
        from modules.audit.models import ActorType
        from modules.audit.service import Actor as AuditActor, AuditService

        store_bid = await get_store_business_id(self.session)
        await self.session.execute(
            text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)}
        )

        row = (await self.session.execute(
            text("""
                SELECT id, product_id, status, changes FROM product_change_requests
                WHERE id = :id
            """),
            {"id": request_id},
        )).mappings().first()
        if not row:
            raise DomainException("Change request not found", code="NOT_FOUND", status_code=404)
        if str(row["status"]) != "PENDING":
            raise DomainException(
                f"This request was already {str(row['status']).lower()}.",
                code="INVALID_STATE", status_code=400,
            )

        changes = row["changes"]
        if isinstance(changes, str):
            changes = json.loads(changes)
        changes = changes or {}

        before = (await self.session.execute(
            text("""
                SELECT name, brand, category_id, description,
                       warranty_info, return_policy, specs, status
                FROM products WHERE id = :pid
            """),
            {"pid": str(row["product_id"])},
        )).mappings().first()

        updates: List[str] = []
        params: Dict[str, Any] = {"pid": str(row["product_id"])}
        for field, value in changes.items():
            if field not in self.CATALOG_REQUEST_FIELDS:
                continue  # price/stock are never part of an approved proposal
            if field == "specs":
                updates.append("specs = CAST(:specs AS json)")
                params["specs"] = json.dumps(value)
            elif field == "images":
                continue  # applied below, they live in product_media
            else:
                updates.append(f"{field} = :{field}")
                params[field] = value

        if updates:
            await self.session.execute(
                text(f"UPDATE products SET {', '.join(updates)}, updated_at = NOW() WHERE id = :pid"),
                params,
            )

        images = changes.get("images")
        if isinstance(images, list):
            from modules.products.models import ProductMedia
            await self.session.execute(
                text("DELETE FROM product_media WHERE product_id = :pid"),
                {"pid": str(row["product_id"])},
            )
            for idx, img_url in enumerate(images):
                if img_url and str(img_url).strip():
                    self.session.add(ProductMedia(
                        id=str(uuid.uuid4()),
                        product_id=str(row["product_id"]),
                        media_url=str(img_url).strip(),
                        position=idx,
                    ))

        reviewer_id = getattr(actor, "id", None)
        reviewer_email = getattr(actor, "email", None)
        await self.session.execute(
            text("""
                UPDATE product_change_requests
                SET status = 'APPROVED', review_note = :note,
                    reviewed_by = :rid, reviewed_by_email = :remail,
                    reviewed_at = NOW(), updated_at = NOW()
                WHERE id = :id
            """),
            {"id": request_id, "note": note, "rid": reviewer_id, "remail": reviewer_email},
        )

        after = (await self.session.execute(
            text("""
                SELECT name, brand, category_id, description,
                       warranty_info, return_policy, specs, status
                FROM products WHERE id = :pid
            """),
            {"pid": str(row["product_id"])},
        )).mappings().first()

        await AuditService(self.session).record(
            actor=actor or AuditActor(type=ActorType.STAFF.value, role="staff",
                                      business_id=store_bid),
            action="product.change_approved",
            entity_type="product_change_request",
            entity_id=request_id,
            entity_label=after["name"] if after else None,
            before=dict(before) if before else None,
            after=dict(after) if after else None,
            metadata={"product_id": str(row["product_id"]),
                      "fields": sorted(changes.keys()), "note": note},
        )
        await self.session.commit()
        return {"status": "APPROVED", "request_id": request_id,
                "product_id": str(row["product_id"])}

    async def reject_change_request(self, request_id: str, note: Optional[str], actor) -> Dict[str, Any]:
        from modules.audit.models import ActorType
        from modules.audit.service import Actor as AuditActor, AuditService

        store_bid = await get_store_business_id(self.session)
        row = (await self.session.execute(
            text("SELECT id, product_id, status, changes FROM product_change_requests WHERE id = :id"),
            {"id": request_id},
        )).mappings().first()
        if not row:
            raise DomainException("Change request not found", code="NOT_FOUND", status_code=404)
        if str(row["status"]) != "PENDING":
            raise DomainException(
                f"This request was already {str(row['status']).lower()}.",
                code="INVALID_STATE", status_code=400,
            )

        await self.session.execute(
            text("""
                UPDATE product_change_requests
                SET status = 'REJECTED', review_note = :note,
                    reviewed_by = :rid, reviewed_by_email = :remail,
                    reviewed_at = NOW(), updated_at = NOW()
                WHERE id = :id
            """),
            {
                "id": request_id,
                "note": note,
                "rid": getattr(actor, "id", None),
                "remail": getattr(actor, "email", None),
            },
        )
        await AuditService(self.session).record(
            actor=actor or AuditActor(type=ActorType.STAFF.value, role="staff",
                                      business_id=store_bid),
            action="product.change_rejected",
            entity_type="product_change_request",
            entity_id=request_id,
            before={"status": "PENDING"},
            after={"status": "REJECTED", "note": note},
            metadata={"product_id": str(row["product_id"])},
        )
        await self.session.commit()
        return {"status": "REJECTED", "request_id": request_id}

    async def delete_seller_product(self, seller_id: str, product_id: str, actor=None) -> Dict[str, Any]:
        from modules.audit.models import ActorType
        from modules.audit.service import Actor, AuditService

        store_bid = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})

        # Check if seller has listing or is product creator
        listing = (await self.session.execute(
            text("SELECT id FROM seller_listings WHERE product_id = :pid AND seller_id = :sid"),
            {"pid": product_id, "sid": seller_id}
        )).fetchone()

        prod = (await self.session.execute(
            text("SELECT id, seller_id, name FROM products WHERE id = :pid"),
            {"pid": product_id}
        )).fetchone()

        if not listing and not (prod and str(prod.seller_id) == str(seller_id)):
            raise DomainException("Product not found or access denied", code="NOT_FOUND", status_code=404)

        audit_actor = actor or Actor(
            type=ActorType.SELLER.value, id=seller_id, role="seller", business_id=store_bid,
        )
        product_label = prod.name if prod else None

        # Check if this seller has order history for this product
        order_count = (await self.session.execute(
            text("SELECT count(*) FROM order_items WHERE product_id = :pid AND (seller_id = :sid OR :sid IS NULL)"),
            {"pid": product_id, "sid": seller_id}
        )).scalar() or 0

        if order_count > 0:
            # Has order history -> archive safely (hide from marketplace, keep order records)
            await self.session.execute(
                text("UPDATE seller_listings SET is_active = FALSE WHERE product_id = :pid AND seller_id = :sid"),
                {"pid": product_id, "sid": seller_id}
            )
            if prod and str(prod.seller_id) == str(seller_id):
                other_listings = (await self.session.execute(
                    text("SELECT count(*) FROM seller_listings WHERE product_id = :pid AND seller_id != :sid"),
                    {"pid": product_id, "sid": seller_id}
                )).scalar() or 0
                if other_listings == 0:
                    await self.session.execute(
                        text("UPDATE products SET status = 'ARCHIVED', updated_at = NOW() WHERE id = :pid"),
                        {"pid": product_id}
                    )
            await AuditService(self.session).record(
                actor=audit_actor, action="product.archived", entity_type="product",
                entity_id=product_id, entity_label=product_label,
                metadata={"reason": "order_history", "order_items": int(order_count),
                          "listing_removed": bool(listing)},
            )
            await self.session.commit()
            return {
                "action": "archived",
                "message": "Product has existing order history; safely archived to preserve customer records."
            }
        else:
            # No orders -> delete seller listing
            await self.session.execute(
                text("DELETE FROM seller_listings WHERE product_id = :pid AND seller_id = :sid"),
                {"pid": product_id, "sid": seller_id}
            )
            deleted_master = False
            # If seller was sole creator and no other sellers list it:
            if prod and str(prod.seller_id) == str(seller_id):
                other_listings = (await self.session.execute(
                    text("SELECT count(*) FROM seller_listings WHERE product_id = :pid"),
                    {"pid": product_id}
                )).scalar() or 0
                if other_listings == 0:
                    await self.session.execute(
                        text("DELETE FROM inventory WHERE product_id = :pid"),
                        {"pid": product_id}
                    )
                    await self.session.execute(
                        text("DELETE FROM product_media WHERE product_id = :pid"),
                        {"pid": product_id}
                    )
                    await self.session.execute(
                        text("DELETE FROM product_variants WHERE product_id = :pid"),
                        {"pid": product_id}
                    )
                    await self.session.execute(
                        text("DELETE FROM products WHERE id = :pid"),
                        {"pid": product_id}
                    )
                    deleted_master = True
            await AuditService(self.session).record(
                actor=audit_actor,
                action="product.deleted" if deleted_master else "listing.deleted",
                entity_type="product", entity_id=product_id, entity_label=product_label,
                before={"listing_id": str(listing.id) if listing else None,
                        "master_deleted": deleted_master},
                severity="warning",
            )
            await self.session.commit()
            return {
                "action": "deleted",
                "message": "Product deleted successfully from your inventory."
            }

    async def toggle_hide_seller_product(self, seller_id: str, product_id: str, actor=None) -> Dict[str, Any]:
        from modules.audit.models import ActorType
        from modules.audit.service import Actor, AuditService

        store_bid = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})

        audit_actor = actor or Actor(
            type=ActorType.SELLER.value, id=seller_id, role="seller", business_id=store_bid,
        )

        listing = (await self.session.execute(
            text("SELECT id, is_active FROM seller_listings WHERE product_id = :pid AND seller_id = :sid"),
            {"pid": product_id, "sid": seller_id}
        )).fetchone()

        if not listing:
            prod = (await self.session.execute(
                text("SELECT id, name, price, mrp FROM products WHERE id = :pid AND seller_id = :sid"),
                {"pid": product_id, "sid": seller_id}
            )).fetchone()
            if not prod:
                raise DomainException("Product not found or access denied", code="NOT_FOUND", status_code=404)
            lid = str(uuid.uuid4())
            await self.session.execute(
                text("""
                    INSERT INTO seller_listings (id, seller_id, product_id, price, mrp, stock, is_active)
                    VALUES (:lid, :sid, :pid, :price, :mrp, 10, FALSE)
                """),
                {"lid": lid, "sid": seller_id, "pid": product_id, "price": prod.price, "mrp": prod.mrp}
            )
            await AuditService(self.session).record(
                actor=audit_actor, action="listing.created", entity_type="product",
                entity_id=product_id, entity_label=prod.name,
                after={"listing_id": lid, "is_active": False, "stock": 10},
                metadata={"source": "visibility_toggle"},
            )
            await self.session.commit()
            return {"action": "hidden", "is_active": False, "message": "Product hidden from storefront"}

        new_status = not bool(listing.is_active)
        await self.session.execute(
            text("UPDATE seller_listings SET is_active = :act, updated_at = NOW() WHERE id = :lid"),
            {"act": new_status, "lid": listing.id}
        )
        await AuditService(self.session).record(
            actor=audit_actor,
            action="listing.visibility_changed", entity_type="product",
            entity_id=product_id,
            before={"is_active": bool(listing.is_active)},
            after={"is_active": new_status},
        )
        await self.session.commit()
        return {
            "action": "visible" if new_status else "hidden",
            "is_active": new_status,
            "message": "Product is now visible on storefront" if new_status else "Product hidden from storefront"
        }

    async def archive_seller_product(self, seller_id: str, product_id: str, actor=None) -> Dict[str, Any]:
        from modules.audit.models import ActorType
        from modules.audit.service import Actor, AuditService

        store_bid = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})

        await self.session.execute(
            text("UPDATE seller_listings SET is_active = FALSE WHERE product_id = :pid AND seller_id = :sid"),
            {"pid": product_id, "sid": seller_id}
        )
        await AuditService(self.session).record(
            actor=actor or Actor(type=ActorType.SELLER.value, id=seller_id, role="seller",
                                 business_id=store_bid),
            action="listing.archived", entity_type="product", entity_id=product_id,
            after={"is_active": False},
        )
        await self.session.commit()
        return {"action": "archived", "is_active": False, "message": "Product archived from your inventory"}

    # -------------------------------------------------------------------------
    # Seller Orders & "Mark as Packed"
    # -------------------------------------------------------------------------

    # Orders a seller may act on. Everything else (cancelled, payment failed,
    # abandoned checkouts) belongs to admin only — showing them here made the
    # seller queue look like a dump of dead orders.
    SELLER_VISIBLE_ORDER_STATUSES = (
        "CONFIRMED",
        "PROCESSING",
        "PACKED",
        "SHIPPED",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    )

    async def get_seller_orders(self, seller_id: str) -> List[SellerOrderItem]:
        # An order is sellable when it has actually been paid for (or is a COD
        # order, which is legitimately unpaid but still needs packing). PENDING
        # online orders are abandoned/failed checkouts — admin-only.
        query = text("""
            SELECT 
                o.id as order_id,
                o.order_number,
                oi.id as item_id,
                oi.product_id,
                oi.product_name,
                oi.variant_name,
                oi.quantity,
                oi.unit_price,
                oi.total,
                coalesce(oi.seller_name, s.business_name, 'Apana Enterprises') as seller_name,
                o.status as order_status,
                o.fulfillment_type,
                o.invoice_number,
                o.manual_invoice_url,
                oi.serial_numbers,
                oi.imei_numbers,
                o.shipping_address->>'city' as customer_city,
                o.shipping_address->>'pincode' as customer_pincode,
                o.created_at
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            JOIN products p ON p.id = oi.product_id
            LEFT JOIN sellers s ON s.id = p.seller_id
            WHERE (p.seller_id = :sid OR oi.seller_id = :sid)
              AND (
                    o.status = ANY(:visible_statuses)
                 OR (
                        o.status = 'PENDING'
                    AND (
                            upper(coalesce(o.payment_method, '')) = 'COD'
                         OR EXISTS (
                                SELECT 1 FROM payments pay
                                WHERE pay.order_id = o.id
                                  -- payments.status is the `paymentstatus`
                                  -- enum, which has no upper() overload; cast to
                                  -- text before comparing.
                                  AND pay.status::text = 'SUCCESS'
                            )
                        )
                    )
              )
            ORDER BY o.created_at DESC;
        """)
        res = await self.session.execute(
            query,
            {
                "sid": seller_id,
                "visible_statuses": list(self.SELLER_VISIBLE_ORDER_STATUSES),
            },
        )
        rows = res.mappings().all()

        items = []
        for r in rows:
            # Map order fulfillment status
            status = str(r["order_status"]).upper()
            if status in ("DELIVERED", "COMPLETED"):
                fulfillment = "DELIVERED"
            elif status == "OUT_FOR_DELIVERY":
                fulfillment = "OUT_FOR_DELIVERY"
            elif status in ("PACKED", "SHIPPED"):
                fulfillment = "PACKED"
            else:
                fulfillment = "PENDING"

            items.append(
                SellerOrderItem(
                    order_id=str(r["order_id"]),
                    order_number=r.get("order_number"),
                    item_id=str(r["item_id"]),
                    product_id=str(r["product_id"]),
                    product_name=r["product_name"],
                    variant_name=r.get("variant_name"),
                    quantity=int(r["quantity"]),
                    unit_price=int(r["unit_price"]),
                    total=int(r["total"]),
                    fulfillment_status=fulfillment,
                    order_status=status,
                    fulfillment_type=r.get("fulfillment_type"),
                    invoice_number=r.get("invoice_number"),
                    manual_invoice_url=r.get("manual_invoice_url"),
                    serial_numbers=r.get("serial_numbers"),
                    imei_numbers=r.get("imei_numbers"),
                    customer_city=r.get("customer_city"),
                    customer_pincode=r.get("customer_pincode"),
                    created_at=r.get("created_at"),
                )
            )
        return items

    async def get_seller_order_detail(self, seller_id: str, order_id: str) -> SellerOrderDetail:
        """Full order view for a seller that owns at least one line of it.

        Returns only this seller's lines, but the whole order's payment,
        address and status — a seller packing a parcel needs the destination
        and whether the money is actually in. Anything not sellable (a
        cancelled or unpaid online order) is admin-only, matching the queue.
        """
        header = (await self.session.execute(
            text("""
                SELECT o.id, o.order_number, o.status, o.payment_method,
                       o.fulfillment_type, o.is_open_box, o.delivery_verified_at,
                       o.invoice_number, o.manual_invoice_url,
                       o.tracking_number, o.tracking_url,
                       o.shipped_at, o.delivered_at, o.created_at,
                       o.currency, o.subtotal, o.tax_total, o.shipping_total,
                       o.discount_total, o.total, o.shipping_address
                FROM orders o
                WHERE o.id = :oid
                  AND o.deleted_at IS NULL
                  AND EXISTS (
                        SELECT 1 FROM order_items oi
                        LEFT JOIN products p ON p.id = oi.product_id
                        WHERE oi.order_id = o.id
                          AND (
                                oi.seller_id = :sid
                             OR (oi.seller_id IS NULL AND p.seller_id = :sid)
                          )
                  )
            """),
            {"oid": order_id, "sid": seller_id},
        )).mappings().first()
        if not header:
            raise DomainException("Order not found for this seller", code="NOT_FOUND", status_code=404)

        status = str(header["status"] or "").upper()
        pay_row = (await self.session.execute(
            text("""
                SELECT status FROM payments
                WHERE order_id = :oid
                ORDER BY created_at DESC
                LIMIT 1
            """),
            {"oid": order_id},
        )).first()
        payment_status = str(pay_row[0]) if pay_row else None
        paid = payment_status is not None and payment_status.upper() in ("SUCCESS", "CAPTURED")
        is_cod = (header["payment_method"] or "").upper() == "COD"

        sellable = status in self.SELLER_VISIBLE_ORDER_STATUSES or (
            status == "PENDING" and (is_cod or paid)
        )
        if not sellable:
            raise DomainException(
                "This order is not actionable yet — it is still with admin.",
                code="ORDER_NOT_ACTIONABLE",
                status_code=403,
            )

        lines = (await self.session.execute(
            text("""
                SELECT oi.id AS item_id, oi.product_id, oi.product_name,
                       oi.variant_name, oi.quantity, oi.unit_price, oi.total,
                       coalesce(oi.seller_name, s.business_name) AS seller_name,
                       oi.serial_numbers, oi.imei_numbers
                FROM order_items oi
                LEFT JOIN products p ON p.id = oi.product_id
                LEFT JOIN sellers s ON s.id = coalesce(oi.seller_id, p.seller_id)
                WHERE oi.order_id = :oid
                  AND (
                        oi.seller_id = :sid
                     OR (oi.seller_id IS NULL AND p.seller_id = :sid)
                  )
                ORDER BY oi.created_at ASC, oi.id ASC
            """),
            {"oid": order_id, "sid": seller_id},
        )).mappings().all()

        addr = header["shipping_address"] or {}
        if isinstance(addr, str):
            import json
            try:
                addr = json.loads(addr)
            except Exception:
                addr = {}

        items_out: List[SellerOrderDetailLine] = []
        items_subtotal = 0
        for row in lines:
            serials = row["serial_numbers"]
            imeis = row["imei_numbers"]
            if isinstance(serials, str):
                import json
                try:
                    serials = json.loads(serials)
                except Exception:
                    serials = [serials]
            if isinstance(imeis, str):
                import json
                try:
                    imeis = json.loads(imeis)
                except Exception:
                    imeis = [imeis]
            total = int(row["total"] or 0)
            items_subtotal += total
            items_out.append(SellerOrderDetailLine(
                item_id=str(row["item_id"]),
                product_id=str(row["product_id"]),
                product_name=row["product_name"],
                variant_name=row["variant_name"],
                quantity=int(row["quantity"] or 0),
                unit_price=int(row["unit_price"] or 0),
                total=total,
                seller_name=row["seller_name"],
                serial_numbers=serials if isinstance(serials, list) else None,
                imei_numbers=imeis if isinstance(imeis, list) else None,
            ))

        return SellerOrderDetail(
            order_id=str(header["id"]),
            order_number=header["order_number"],
            status=status,
            payment_method=header["payment_method"],
            payment_status=payment_status,
            fulfillment_type=header["fulfillment_type"],
            is_open_box=bool(header["is_open_box"]),
            delivery_verified_at=header["delivery_verified_at"],
            invoice_number=header["invoice_number"],
            manual_invoice_url=header["manual_invoice_url"],
            tracking_number=header["tracking_number"],
            tracking_url=header["tracking_url"],
            shipped_at=header["shipped_at"],
            delivered_at=header["delivered_at"],
            created_at=header["created_at"],
            currency=header["currency"] or "INR",
            order_subtotal=int(header["subtotal"] or 0),
            order_tax_total=int(header["tax_total"] or 0),
            order_shipping_total=int(header["shipping_total"] or 0),
            order_discount_total=int(header["discount_total"] or 0),
            order_total=int(header["total"] or 0),
            items_subtotal=items_subtotal,
            shipping_address=addr if isinstance(addr, dict) else None,
            customer_name=(addr.get("full_name") or addr.get("name")) if isinstance(addr, dict) else None,
            customer_phone=addr.get("phone") if isinstance(addr, dict) else None,
            items=items_out,
        )

    async def mark_order_item_packed(self, seller_id: str, order_id: str, item_id: str) -> Dict[str, Any]:
        # Verify item belongs to this seller
        row = (await self.session.execute(
            text("""
                SELECT oi.id, o.id as order_id, o.status 
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                JOIN products p ON p.id = oi.product_id
                WHERE oi.id = :item_id AND (p.seller_id = :sid OR oi.seller_id = :sid)
            """),
            {"item_id": item_id, "sid": seller_id},
        )).fetchone()
        if not row:
            raise DomainException("Order item not found for this seller", code="NOT_FOUND", status_code=404)

        # Update order status to PACKED if not already shipped
        await self.session.execute(
            text("""
                UPDATE orders 
                SET status = 'PACKED', updated_at = NOW() 
                WHERE id = :oid AND status IN ('PENDING', 'CONFIRMED', 'PROCESSING')
            """),
            {"oid": row[1]},
        )
        await self.session.commit()
        return {"status": "PACKED", "item_id": item_id, "order_id": str(row[1])}

    async def direct_delivery_order(self, seller_id: str, order_id: str) -> Dict[str, Any]:
        """Transition order to OUT_FOR_DELIVERY for direct counter pickup / seller delivery handover."""
        row = (await self.session.execute(
            text("""
                SELECT oi.id, o.id, o.status
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                JOIN products p ON p.id = oi.product_id
                WHERE o.id = :oid AND (p.seller_id = :sid OR oi.seller_id = :sid)
            """),
            {"oid": order_id, "sid": seller_id},
        )).fetchone()
        if not row:
            raise DomainException("Order not found for this seller", code="NOT_FOUND", status_code=404)

        current_status = str(row[2] or "").upper()
        if current_status in ("CANCELLED", "REFUNDED", "PAYMENT_FAILED"):
            raise DomainException(
                f"Cannot start store pickup on a {current_status.lower()} order.",
                code="INVALID_STATE_TRANSITION",
                status_code=400,
            )

        from modules.orders.service import OrderService
        from modules.orders.schemas import OrderStatusUpdate
        from modules.orders.models import OrderStatus

        order_svc = OrderService(self.session)
        # OrderService has update_order_status(); there is no transition()
        # (calling it raised AttributeError → 500).
        await order_svc.update_order_status(
            order_id,
            OrderStatusUpdate(
                status=OrderStatus.OUT_FOR_DELIVERY,
                reason="Walk-in Store Pickup / Direct Seller Delivery Handover",
            ),
        )
        await self.session.execute(
            text("UPDATE orders SET fulfillment_type = 'STORE_PICKUP' WHERE id = :oid"),
            {"oid": order_id},
        )
        await self.session.commit()
        return {
            "status": "OUT_FOR_DELIVERY",
            "order_id": order_id,
            "message": "Order is out for delivery. Customer has been sent their delivery verification OTP.",
        }

    async def verify_seller_delivery_otp(self, seller_id: str, order_id: str, otp: str) -> Dict[str, Any]:
        """Verify delivery OTP submitted by seller for customer counter handover."""
        row = (await self.session.execute(
            text("""
                SELECT oi.id, o.id
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                JOIN products p ON p.id = oi.product_id
                WHERE o.id = :oid AND (p.seller_id = :sid OR oi.seller_id = :sid)
            """),
            {"oid": order_id, "sid": seller_id},
        )).fetchone()
        if not row:
            raise DomainException("Order not found for this seller", code="NOT_FOUND", status_code=404)

        from modules.orders.service import OrderService
        order_svc = OrderService(self.session)
        delivered_order = await order_svc.verify_delivery_otp(order_id, otp)
        return {
            "status": "DELIVERED",
            "order_id": order_id,
            "invoice_number": getattr(delivered_order, "invoice_number", None),
        }

    async def update_seller_fulfillment(
        self,
        seller_id: str,
        order_id: str,
        manual_invoice_url: Optional[str] = None,
        item_serials: Optional[Dict[str, List[str]]] = None,
        item_imeis: Optional[Dict[str, List[str]]] = None,
    ) -> Dict[str, Any]:
        """Save product serials/IMEIs and manual store receipt."""
        row = (await self.session.execute(
            text("""
                SELECT oi.id, o.id
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                JOIN products p ON p.id = oi.product_id
                WHERE o.id = :oid AND (p.seller_id = :sid OR oi.seller_id = :sid)
            """),
            {"oid": order_id, "sid": seller_id},
        )).fetchone()
        if not row:
            raise DomainException("Order not found for this seller", code="NOT_FOUND", status_code=404)

        from modules.orders.service import OrderService
        order_svc = OrderService(self.session)
        updated = await order_svc.update_fulfillment_details(
            order_id=order_id,
            manual_invoice_url=manual_invoice_url,
            item_serials=item_serials,
            item_imeis=item_imeis,
        )
        return {
            "status": "OK",
            "order_id": order_id,
            "manual_invoice_url": getattr(updated, "manual_invoice_url", None),
        }

    # -------------------------------------------------------------------------
    # Category Hierarchy & Suggestions Workflow
    # -------------------------------------------------------------------------

    async def get_categories_tree(self) -> List[Dict[str, Any]]:
        """Return all approved categories structured as a parent-child tree."""
        query = text("""
            SELECT c.id, c.name, c.slug, c.parent_id, c.image_url, c.icon,
                   (SELECT count(*) FROM products p WHERE p.category_id = c.id AND p.status = 'ACTIVE') AS product_count
            FROM categories c
            WHERE (c.status = 'APPROVED' OR c.status IS NULL)
            ORDER BY c.position ASC, c.name ASC;
        """)
        res = await self.session.execute(query)
        rows = res.mappings().all()

        nodes: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            cid = str(r["id"])
            nodes[cid] = {
                "id": cid,
                "name": r["name"],
                "slug": r["slug"],
                "parent_id": str(r["parent_id"]) if r["parent_id"] else None,
                "image_url": r.get("image_url"),
                "icon": r.get("icon"),
                "product_count": r.get("product_count", 0),
                "children": [],
            }

        roots: List[Dict[str, Any]] = []
        for node in nodes.values():
            pid = node["parent_id"]
            if pid and pid in nodes:
                nodes[pid]["children"].append(node)
            else:
                roots.append(node)
        return roots

    async def suggest_category(self, seller_id: str, data: CategorySuggestion) -> Dict[str, Any]:
        import uuid
        raw_name = (data.name or "").strip()
        if not raw_name:
            raise DomainException("Category name is required", code="BAD_REQUEST", status_code=400)

        formatted_name = _title_case(raw_name)
        base_slug = _slugify(formatted_name)
        store_bid = await get_store_business_id(self.session)
        await self.session.execute(
            text("SELECT set_config('app.business_id', :bid, true)"),
            {"bid": str(store_bid)},
        )

        # Verify seller is active (or master seller)
        seller_row = (await self.session.execute(
            text("SELECT email, business_name, status FROM sellers WHERE id = :sid"),
            {"sid": seller_id},
        )).mappings().first()
        if not seller_row:
            raise DomainException("Seller account not found", code="NOT_FOUND", status_code=404)
        is_master = (
            seller_row["email"] == "admin@elektrix.in"
            or "Apana" in (seller_row["business_name"] or "")
        )
        if seller_row["status"] != "ACTIVE" and not is_master:
            raise DomainException("Only active sellers can add categories", code="FORBIDDEN", status_code=403)

        parent_row = None
        parent_id = (data.parent_id or "").strip() or None
        if parent_id:
            parent_row = (await self.session.execute(
                text("SELECT id, name, slug, parent_id, status FROM categories WHERE id = :pid AND business_id = :bid"),
                {"pid": parent_id, "bid": store_bid},
            )).mappings().first()
            if not parent_row:
                raise DomainException("Parent category not found", code="NOT_FOUND", status_code=404)
            if parent_row["parent_id"] is not None:
                raise DomainException(
                    "Subcategories can only be added under top-level categories (e.g. Fashion)",
                    code="INVALID_PARENT",
                    status_code=400,
                )

        # Check existing under same parent (or root)
        if parent_id:
            existing = (await self.session.execute(
                text(
                    "SELECT id, slug, status FROM categories "
                    "WHERE business_id = :bid AND lower(trim(name)) = lower(:name) AND parent_id = :pid"
                ),
                {"bid": store_bid, "name": formatted_name, "pid": parent_id},
            )).mappings().first()
        else:
            existing = (await self.session.execute(
                text(
                    "SELECT id, slug, status FROM categories "
                    "WHERE business_id = :bid AND lower(trim(name)) = lower(:name) AND parent_id IS NULL"
                ),
                {"bid": store_bid, "name": formatted_name},
            )).mappings().first()

        if existing:
            return {
                "id": str(existing["id"]),
                "name": formatted_name,
                "slug": existing["slug"],
                "parent_id": parent_id,
                "status": existing["status"],
                "message": "Category already exists",
            }

        cid = str(uuid.uuid4())
        slug = base_slug
        slug_taken = (await self.session.execute(
            text("SELECT 1 FROM categories WHERE business_id = :bid AND slug = :slug LIMIT 1"),
            {"bid": store_bid, "slug": slug},
        )).scalar()
        if slug_taken:
            suffix = _slugify(parent_row["name"]) if parent_row else cid[:4]
            slug = f"{base_slug}-{suffix}"[:260]
            slug_taken2 = (await self.session.execute(
                text("SELECT 1 FROM categories WHERE business_id = :bid AND slug = :slug LIMIT 1"),
                {"bid": store_bid, "slug": slug},
            )).scalar()
            if slug_taken2:
                slug = f"{slug}-{cid[:4]}"[:260]

        # Active sellers can add subcategories under any existing APPROVED main category
        # (such as Fashion) for immediate use; new top-level categories go to admin review
        # unless created by the Master Seller.
        parent_approved = bool(parent_row and (parent_row["status"] in (None, "APPROVED")))
        auto_approve = is_master or (parent_id is not None and parent_approved)
        init_status = "APPROVED" if auto_approve else "PENDING_APPROVAL"

        await self.session.execute(text("""
            INSERT INTO categories (id, business_id, name, slug, parent_id, status, requested_by_seller_id)
            VALUES (:id, :bid, :name, :slug, :pid, :st, :sid);
        """), {
            "id": cid,
            "bid": store_bid,
            "name": formatted_name,
            "slug": slug,
            "pid": parent_id,
            "st": init_status,
            "sid": seller_id,
        })
        await self.session.commit()
        return {
            "id": cid,
            "name": formatted_name,
            "slug": slug,
            "parent_id": parent_id,
            "status": init_status,
            "message": (
                f"Subcategory '{formatted_name}' added under {parent_row['name']}"
                if (parent_row and init_status == "APPROVED")
                else ("Category created and ready to use" if init_status == "APPROVED" else "Category submitted for Admin review")
            ),
        }

    async def list_pending_categories(self) -> List[CategoryApprovalItem]:
        store_bid = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})
        query = text("""
            SELECT 
                c.id, c.name, c.slug, c.parent_id, 
                pcat.name as parent_name,
                c.requested_by_seller_id,
                s.business_name as seller_name,
                c.status
            FROM categories c
            LEFT JOIN categories pcat ON pcat.id = c.parent_id
            LEFT JOIN sellers s ON s.id = c.requested_by_seller_id
            WHERE c.status = 'PENDING_APPROVAL'
            ORDER BY c.position ASC, c.name ASC;
        """)
        res = await self.session.execute(query)
        rows = res.mappings().all()

        return [
            CategoryApprovalItem(
                id=str(r["id"]),
                name=r["name"],
                slug=r["slug"],
                parent_id=r.get("parent_id"),
                parent_name=r.get("parent_name"),
                requested_by_seller_id=r.get("requested_by_seller_id"),
                seller_name=r.get("seller_name") or "Marketplace Seller",
                status=r["status"],
                created_at=None,
            )
            for r in rows
        ]

    async def approve_category(self, category_id: str) -> Dict[str, Any]:
        store_bid = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})
        await self.session.execute(
            text("UPDATE categories SET status = 'APPROVED' WHERE id = :cid"),
            {"cid": category_id},
        )
        await self.session.commit()
        return {"status": "APPROVED", "category_id": category_id}

    async def reject_category(self, category_id: str) -> Dict[str, Any]:
        store_bid = await get_store_business_id(self.session)
        await self.session.execute(text("SELECT set_config('app.business_id', :bid, true)"), {"bid": str(store_bid)})
        await self.session.execute(
            text("UPDATE categories SET status = 'REJECTED' WHERE id = :cid"),
            {"cid": category_id},
        )
        await self.session.commit()
        return {"status": "REJECTED", "category_id": category_id}

    # -------------------------------------------------------------------------
    # Admin Seller Management
    # -------------------------------------------------------------------------

    async def list_sellers_for_admin(self) -> List[Dict[str, Any]]:
        query = text("""
            SELECT 
                s.id, s.name, s.business_name, s.contact_person, s.email, s.phone,
                s.city, s.state, s.pincode, s.address, s.address_line2, s.gstin,
                s.status, s.rating, s.rating_count, s.commission_rate, s.created_at,
                count(DISTINCT p.id) as product_count,
                count(DISTINCT oi.id) as order_item_count
            FROM sellers s
            LEFT JOIN products p ON p.seller_id = s.id AND p.status != 'ARCHIVED'
            LEFT JOIN order_items oi ON oi.seller_id = s.id OR oi.product_id = p.id
            GROUP BY s.id
            ORDER BY s.created_at DESC;
        """)
        res = await self.session.execute(query)
        rows = res.mappings().all()
        return [
            {
                "id": str(r["id"]),
                "name": r["name"],
                "business_name": r["business_name"],
                "contact_person": r.get("contact_person") or r["name"],
                "email": r["email"],
                "phone": r.get("phone"),
                "city": r.get("city"),
                "state": r.get("state"),
                "pincode": r.get("pincode"),
                "address": r.get("address"),
                "address_line2": r.get("address_line2"),
                "gstin": r.get("gstin"),
                "status": r["status"],
                "rating": float(r["rating"] or 0.0),
                "rating_count": int(r["rating_count"] or 0),
                "commission_rate": float(r["commission_rate"] or 0.0),
                "product_count": int(r["product_count"] or 0),
                "order_item_count": int(r["order_item_count"] or 0),
                "created_at": r.get("created_at"),
            }
            for r in rows
        ]

    async def _provision_seller_identity_and_business(
        self,
        *,
        seller_id: str,
        email: str,
        phone: Optional[str],
        hashed_pwd: str,
        contact_name: str,
        business_name: str,
        city: Optional[str],
        must_change_password: bool,
    ) -> str:
        """Create/sync backing `users`, `businesses`, and `business_members` rows
        for an admin-created or approved seller without breaking table RLS."""
        import uuid

        user_row = (await self.session.execute(
            text("SELECT id FROM users WHERE lower(email) = :e LIMIT 1"),
            {"e": email},
        )).fetchone()

        uid = str(user_row[0]) if user_row else str(uuid.uuid4())
        if not user_row:
            await self.session.execute(text("""
                INSERT INTO users (
                    id, email, phone, password_hash, first_name, last_name,
                    is_active, is_email_verified, mfa_enabled
                )
                VALUES (:uid, :email, :phone, :pwd, :fn, :ln, TRUE, TRUE, FALSE)
            """), {
                "uid": uid,
                "email": email,
                "phone": phone,
                "pwd": hashed_pwd,
                "fn": (contact_name or business_name).strip()[:100] or "Seller",
                "ln": "Seller",
            })
        else:
            # users_update_policy requires app.user_id = target row id
            prev_uid = (await self.session.execute(text("SELECT current_setting('app.user_id', true)"))).scalar()
            await self.session.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": uid})
            await self.session.execute(text("""
                UPDATE users
                SET password_hash = :pwd,
                    is_active = TRUE,
                    phone = COALESCE(:phone, phone),
                    updated_at = now()
                WHERE id = :uid
            """), {"pwd": hashed_pwd, "phone": phone, "uid": uid})
            await self.session.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": prev_uid or ""})

        slug = _slugify(business_name) + f"-{seller_id[:4]}"
        biz_exists = (await self.session.execute(
            text("SELECT id FROM businesses WHERE id = :id"),
            {"id": seller_id},
        )).scalar()
        biz_settings = json.dumps({"city": city or "", "must_change_password": bool(must_change_password)})
        if not biz_exists:
            await self.session.execute(text("""
                INSERT INTO businesses (id, name, slug, is_active, is_seller, contact_email, contact_phone, settings)
                VALUES (:id, :name, :slug, TRUE, TRUE, :email, :phone, CAST(:settings AS json))
            """), {
                "id": seller_id,
                "name": business_name.strip(),
                "slug": slug,
                "email": email,
                "phone": phone,
                "settings": biz_settings,
            })
        else:
            await self.session.execute(text("""
                UPDATE businesses
                SET name = :name,
                    is_active = TRUE,
                    is_seller = TRUE,
                    contact_email = :email,
                    contact_phone = COALESCE(:phone, contact_phone),
                    settings = CAST(:settings AS json),
                    updated_at = now()
                WHERE id = :id
            """), {
                "id": seller_id,
                "name": business_name.strip(),
                "email": email,
                "phone": phone,
                "settings": biz_settings,
            })

        bm_row = (await self.session.execute(
            text("SELECT id, role FROM business_members WHERE business_id = :bid AND user_id = :uid LIMIT 1"),
            {"bid": seller_id, "uid": uid},
        )).fetchone()
        if not bm_row:
            await self.session.execute(text("""
                INSERT INTO business_members (id, business_id, user_id, role)
                VALUES (:id, :bid, :uid, 'seller')
            """), {"id": str(uuid.uuid4()), "bid": seller_id, "uid": uid})
        elif bm_row[1] == "owner":
            # Keep seller business memberships distinct from platform admin roles.
            await self.session.execute(
                text("UPDATE business_members SET role = 'seller', updated_at = now() WHERE id = :id"),
                {"id": bm_row[0]},
            )
        return uid

    async def create_seller_by_admin(self, data: SellerCreateAdmin) -> Dict[str, Any]:
        import uuid
        norm_email = data.email.strip().lower()

        # Check existing
        existing = (await self.session.execute(
            select(Seller).where(func.lower(Seller.email) == norm_email)
        )).scalar_one_or_none()
        if existing:
            raise DomainException("A seller with this email already exists", code="EMAIL_TAKEN", status_code=409)

        # Generate or use custom password
        raw_password = (data.password or "").strip()
        if not raw_password:
            raw_password = f"Elektrix@{secrets.token_hex(4).upper()}"

        hashed_pwd = argon2.hash(raw_password)

        sid = str(uuid.uuid4())
        seller = Seller(
            id=sid,
            name=data.name.strip(),
            business_name=data.business_name.strip(),
            contact_person=data.name.strip(),
            email=norm_email,
            password_hash=hashed_pwd,
            phone=data.phone,
            city=data.city,
            pincode=data.pincode,
            address=data.address,
            gstin=data.gstin,
            commission_rate=data.commission_rate or 0.0,
            status="ACTIVE",
            rating=0.00,
            rating_count=0,
        )
        self.session.add(seller)
        await self.session.flush()

        await self._provision_seller_identity_and_business(
            seller_id=sid,
            email=norm_email,
            phone=data.phone,
            hashed_pwd=hashed_pwd,
            contact_name=data.name.strip(),
            business_name=data.business_name.strip(),
            city=data.city,
            must_change_password=bool(data.must_change_password),
        )

        # Queue welcome email to outbox
        from core.models import OutboxEvent
        self.session.add(
            OutboxEvent(
                tenant_id=None,
                type="seller.welcome",
                payload={
                    "seller_id": sid,
                    "email": norm_email,
                    "business_name": seller.business_name,
                    "contact_person": seller.name,
                    "temporary_password": raw_password,
                    "must_change_password": bool(data.must_change_password),
                    "login_url": "https://sell.elektrix.in/login",
                },
            )
        )

        await self.session.commit()

        # The seller.welcome outbox event queued above is delivered by the
        # notification worker through TEMPLATES["seller.welcome"] (with
        # retries). This used to send inline via a get_notification_provider()
        # helper that never existed — the ImportError was swallowed by the
        # except below and no seller ever received their credentials mail.

        return {
            "id": sid,
            "business_name": seller.business_name,
            "email": seller.email,
            "status": seller.status,
            "generated_password": raw_password,
            "must_change_password": bool(data.must_change_password),
            "login_url": "https://sell.elektrix.in/login",
            "message": "Seller profile provisioned successfully. Seller can now sign in using password or Email OTP.",
        }

    async def apply_seller(self, data: SellerApplicationCreate) -> Dict[str, Any]:
        """Public registration of seller interest from storefront footer or seller portal."""
        import uuid
        norm_email = data.email.strip().lower()

        # Check existing seller
        existing = (await self.session.execute(
            select(Seller).where(func.lower(Seller.email) == norm_email)
        )).scalar_one_or_none()

        if existing:
            if existing.status == "ACTIVE":
                raise DomainException(
                    "An active seller account with this email already exists. Please log in at https://sell.elektrix.in/login",
                    code="SELLER_EXISTS",
                    status_code=409,
                )
            elif existing.status == "PENDING_APPROVAL":
                return {
                    "id": str(existing.id),
                    "status": "PENDING_APPROVAL",
                    "message": "Your seller registration has already been received and is currently under review by our administration.",
                }

        sid = str(uuid.uuid4())
        seller = Seller(
            id=sid,
            name=data.name.strip(),
            business_name=data.business_name.strip(),
            contact_person=data.name.strip(),
            email=norm_email,
            phone=data.phone.strip(),
            address=data.address.strip() if data.address else None,
            city=data.city.strip(),
            state=data.state.strip() if data.state else None,
            pincode=data.pincode.strip(),
            gstin=data.gstin.strip().upper() if data.gstin else None,
            status="PENDING_APPROVAL",
            commission_rate=0.0,
            rating=0.0,
            rating_count=0,
        )
        self.session.add(seller)

        # Notify Admin via in-app notification center (isolated savepoint so optional
        # notification lookup failures can never abort the outer seller application tx).
        try:
            from modules.notifications.models import Notification
            async with self.session.begin_nested():
                admin_rows = (await self.session.execute(
                    text("""
                        SELECT DISTINCT u.id
                        FROM users u
                        LEFT JOIN business_members bm ON bm.user_id = u.id
                        LEFT JOIN businesses b ON b.id = bm.business_id
                        WHERE lower(u.email) = 'admin@elektrix.in'
                           OR (COALESCE(b.is_seller, false) = false AND bm.role IN ('owner', 'platform_admin', 'staff'))
                    """)
                )).fetchall()
                for row in admin_rows:
                    admin_uid = str(row[0])
                    self.session.add(
                        Notification(
                            id=str(uuid.uuid4()),
                            user_id=admin_uid,
                            type="SELLER_APPLICATION",
                            title=f"New Seller Application: {data.business_name}",
                            body=f"{data.name} applied to sell on ELEKTRIX ({data.city}, {data.phone}). Review and approve in Admin Portal.",
                            link="/sellers",
                            data={
                                "seller_id": sid,
                                "business_name": data.business_name,
                                "email": norm_email,
                                "phone": data.phone,
                                "category": data.category,
                            },
                        )
                    )
        except Exception as notif_err:
            logger.warning("Could not create in-app admin notification: %s", notif_err)

        # Queue outbox event — delivered by the notification worker through
        # TEMPLATES["seller.application"] (staff alert, with retries).
        from core.models import OutboxEvent
        self.session.add(
            OutboxEvent(
                tenant_id=None,
                type="seller.application",
                payload={
                    "seller_id": sid,
                    "email": norm_email,
                    "business_name": data.business_name,
                    "name": data.name,
                    "phone": data.phone,
                    "city": data.city,
                    "state": data.state,
                    "pincode": data.pincode,
                    "gstin": data.gstin,
                    "category": data.category,
                },
            )
        )

        await self.session.commit()

        return {
            "id": sid,
            "status": "PENDING_APPROVAL",
            "message": "Thank you for applying to sell on ELEKTRIX. Our merchant onboarding team will review your details and send your Seller Central login credentials via email once approved.",
        }

    async def approve_seller(self, seller_id: str, data: Optional[SellerApprovalRequest] = None) -> Dict[str, Any]:
        """Admin approves a pending seller, creates login credentials, and sends a welcome email."""
        import uuid
        stmt = select(Seller).where(Seller.id == seller_id)
        seller = (await self.session.execute(stmt)).scalar_one_or_none()
        if not seller:
            raise DomainException("Seller not found", code="NOT_FOUND", status_code=404)

        raw_password = (data.custom_password if data and data.custom_password else "").strip()
        if not raw_password:
            raw_password = f"Elektrix@{secrets.token_hex(4).upper()}"

        hashed_pwd = argon2.hash(raw_password)
        seller.status = "ACTIVE"
        seller.password_hash = hashed_pwd
        if data and data.commission_rate is not None:
            seller.commission_rate = data.commission_rate

        norm_email = seller.email.strip().lower()
        await self._provision_seller_identity_and_business(
            seller_id=seller.id,
            email=norm_email,
            phone=seller.phone,
            hashed_pwd=hashed_pwd,
            contact_name=(seller.name or seller.business_name).strip(),
            business_name=seller.business_name.strip(),
            city=seller.city,
            must_change_password=True,
        )

        # Queue welcome outbox event
        from core.models import OutboxEvent
        self.session.add(
            OutboxEvent(
                tenant_id=None,
                type="seller.welcome",
                payload={
                    "seller_id": seller.id,
                    "email": norm_email,
                    "business_name": seller.business_name,
                    "contact_person": seller.name,
                    "temporary_password": raw_password,
                    "must_change_password": True,
                    "login_url": "https://sell.elektrix.in/login",
                },
            )
        )

        await self.session.commit()

        # The seller.welcome outbox event queued above is delivered by the
        # notification worker through TEMPLATES["seller.welcome"] — same as the
        # provision path, with retries.

        return {
            "id": seller.id,
            "business_name": seller.business_name,
            "email": seller.email,
            "status": "ACTIVE",
            "generated_password": raw_password,
            "login_url": "https://sell.elektrix.in/login",
            "message": f"Seller '{seller.business_name}' approved successfully. Welcome email with credentials dispatched to {seller.email}.",
        }

    async def update_seller_status(self, seller_id: str, status: str) -> Dict[str, Any]:
        stmt = select(Seller).where(Seller.id == seller_id)
        seller = (await self.session.execute(stmt)).scalar_one_or_none()
        if not seller:
            raise DomainException("Seller not found", code="NOT_FOUND", status_code=404)

        new_status = status.upper()
        if new_status not in ("ACTIVE", "SUSPENDED", "ARCHIVED"):
            raise DomainException(f"Invalid status: {status}. Must be ACTIVE, SUSPENDED, or ARCHIVED.", code="BAD_REQUEST", status_code=400)

        seller.status = new_status
        is_active = (new_status == "ACTIVE")
        await self.session.execute(
            text("UPDATE businesses SET is_active = :act WHERE id = :sid"),
            {"act": is_active, "sid": seller_id},
        )
        if new_status in ("SUSPENDED", "ARCHIVED"):
            await self.session.execute(
                text("UPDATE seller_listings SET is_active = FALSE, stock = 0 WHERE seller_id = :sid"),
                {"sid": seller_id},
            )
        await self.session.commit()
        return {"id": seller_id, "status": seller.status}

    async def admin_update_seller(self, seller_id: str, data: SellerAdminUpdate) -> Dict[str, Any]:
        stmt = select(Seller).where(Seller.id == seller_id)
        seller = (await self.session.execute(stmt)).scalar_one_or_none()
        if not seller:
            raise DomainException("Seller not found", code="NOT_FOUND", status_code=404)

        if data.name is not None:
            seller.name = data.name.strip()
        if data.contact_person is not None:
            seller.contact_person = data.contact_person.strip()
        elif data.name is not None:
            seller.contact_person = data.name.strip()
        if data.business_name is not None:
            seller.business_name = data.business_name.strip()
        if data.phone is not None:
            seller.phone = data.phone.strip() or None
        if data.city is not None:
            seller.city = data.city.strip() or None
        if data.state is not None:
            seller.state = data.state.strip() or None
        if data.pincode is not None:
            seller.pincode = data.pincode.strip() or None
        if data.address is not None:
            seller.address = data.address.strip() or None
        if data.address_line2 is not None:
            seller.address_line2 = data.address_line2.strip() or None
        if data.gstin is not None:
            seller.gstin = data.gstin.strip() or None
        if data.commission_rate is not None:
            seller.commission_rate = data.commission_rate
        if data.status is not None:
            new_st = data.status.upper()
            if new_st in ("ACTIVE", "SUSPENDED", "ARCHIVED"):
                seller.status = new_st

        await self.session.execute(text("""
            UPDATE businesses 
            SET name = coalesce(:name, name),
                contact_phone = coalesce(:phone, contact_phone),
                is_active = :act
            WHERE id = :sid
        """), {
            "name": seller.business_name,
            "phone": seller.phone,
            "act": seller.status == "ACTIVE",
            "sid": seller_id,
        })

        await self.session.commit()
        return {
            "id": seller_id,
            "name": seller.name,
            "business_name": seller.business_name,
            "contact_person": seller.contact_person,
            "phone": seller.phone,
            "city": seller.city,
            "state": seller.state,
            "pincode": seller.pincode,
            "address": seller.address,
            "address_line2": seller.address_line2,
            "gstin": seller.gstin,
            "commission_rate": float(seller.commission_rate),
            "status": seller.status,
            "rating": float(seller.rating),
            "rating_count": seller.rating_count,
        }

    async def admin_delete_seller(self, seller_id: str) -> Dict[str, Any]:
        stmt = select(Seller).where(Seller.id == seller_id)
        seller = (await self.session.execute(stmt)).scalar_one_or_none()
        if not seller:
            raise DomainException("Seller not found", code="NOT_FOUND", status_code=404)

        if seller.email == "admin@elektrix.in" or "Apana" in seller.business_name:
            raise DomainException("Cannot delete primary store owner (Apana Enterprises)", code="FORBIDDEN", status_code=403)

        # 1. Zero out inventory & unlink products of this seller so they remain in catalog
        await self.session.execute(text("""
            UPDATE inventory 
            SET on_hand = 0, reserved = 0 
            WHERE product_id IN (SELECT id FROM products WHERE seller_id = :sid)
        """), {"sid": seller_id})
        await self.session.execute(text("""
            UPDATE products 
            SET seller_id = NULL 
            WHERE seller_id = :sid
        """), {"sid": seller_id})
        await self.session.execute(text("""
            UPDATE categories 
            SET requested_by_seller_id = NULL 
            WHERE requested_by_seller_id = :sid
        """), {"sid": seller_id})

        # 2. Delete seller listings
        await self.session.execute(text("DELETE FROM seller_listings WHERE seller_id = :sid"), {"sid": seller_id})

        # 3. Delete business members
        await self.session.execute(text("DELETE FROM business_members WHERE business_id = :sid"), {"sid": seller_id})

        # 4. Delete seller record
        await self.session.execute(text("DELETE FROM sellers WHERE id = :sid"), {"sid": seller_id})

        # 5. Delete business record
        await self.session.execute(text("DELETE FROM businesses WHERE id = :sid"), {"sid": seller_id})

        await self.session.commit()
        return {
            "id": seller_id,
            "deleted": True,
            "message": f"Seller '{seller.business_name}' permanently deleted. Catalog products remain with stocks cleared to 0."
        }

    # -------------------------------------------------------------------------
    # Catalog Deduplication & Admin Governance (12:00 AM Cron & Review)
    # -------------------------------------------------------------------------

    async def list_duplicate_candidates(self) -> List[DuplicateCandidateItem]:
        query = text("""
            SELECT 
                c.id, c.product_a_id, c.product_b_id, c.suggested_master_id,
                c.similarity_score, c.confidence_score, c.ai_reason, c.suggested_clean_title,
                c.status, c.detected_at,
                pa.name as pa_name, pa.brand as pa_brand, pa.price as pa_price,
                coalesce(sa.business_name, 'Apana Enterprises') as pa_seller_name,
                (SELECT media_url FROM product_media WHERE product_id = pa.id ORDER BY position ASC LIMIT 1) as pa_image,
                pb.name as pb_name, pb.brand as pb_brand, pb.price as pb_price,
                coalesce(sb.business_name, 'Apana Enterprises') as pb_seller_name,
                (SELECT media_url FROM product_media WHERE product_id = pb.id ORDER BY position ASC LIMIT 1) as pb_image
            FROM catalog_duplicate_candidates c
            JOIN products pa ON pa.id = c.product_a_id
            JOIN products pb ON pb.id = c.product_b_id
            LEFT JOIN sellers sa ON sa.id = pa.seller_id
            LEFT JOIN sellers sb ON sb.id = pb.seller_id
            WHERE c.status = 'PENDING_REVIEW'
            ORDER BY c.confidence_score DESC, c.detected_at DESC;
        """)
        res = await self.session.execute(query)
        rows = res.mappings().all()
        return [
            DuplicateCandidateItem(
                id=str(r["id"]),
                product_a_id=str(r["product_a_id"]),
                product_a_name=r["pa_name"],
                product_a_brand=r.get("pa_brand"),
                product_a_price=int(r["pa_price"]),
                product_a_seller_name=r.get("pa_seller_name"),
                product_a_image=r.get("pa_image"),
                product_b_id=str(r["product_b_id"]),
                product_b_name=r["pb_name"],
                product_b_brand=r.get("pb_brand"),
                product_b_price=int(r["pb_price"]),
                product_b_seller_name=r.get("pb_seller_name"),
                product_b_image=r.get("pb_image"),
                suggested_master_id=r.get("suggested_master_id"),
                similarity_score=int(r["similarity_score"]),
                confidence_score=int(r["confidence_score"]),
                ai_reason=r.get("ai_reason"),
                suggested_clean_title=r.get("suggested_clean_title"),
                status=r["status"],
                detected_at=r.get("detected_at"),
            )
            for r in rows
        ]

    async def merge_duplicate_products(self, candidate_id: str, master_product_id: str, clean_title: Optional[str] = None) -> Dict[str, Any]:
        cand = (await self.session.execute(
            text("SELECT product_a_id, product_b_id FROM catalog_duplicate_candidates WHERE id = :id"),
            {"id": candidate_id},
        )).fetchone()
        if not cand:
            raise DomainException("Duplicate candidate not found", code="NOT_FOUND", status_code=404)

        p_a, p_b = str(cand[0]), str(cand[1])
        if master_product_id == p_a:
            dup_id = p_b
        else:
            master_product_id = p_b
            dup_id = p_a

        # 1. Transfer seller_listings from dup_id to master_product_id
        await self.session.execute(text("""
            INSERT INTO seller_listings (
                id, product_id, seller_id, sku, price, mrp, stock, is_active,
                condition, estimated_delivery_days, rating, rating_count
            )
            SELECT 
                gen_random_uuid()::text, :master_id, seller_id, sku, price, mrp, stock, is_active,
                condition, estimated_delivery_days, rating, rating_count
            FROM seller_listings
            WHERE product_id = :dup_id
            ON CONFLICT (seller_id, product_id) DO UPDATE SET
                stock = seller_listings.stock + EXCLUDED.stock,
                price = LEAST(seller_listings.price, EXCLUDED.price),
                updated_at = NOW();
        """), {"master_id": master_product_id, "dup_id": dup_id})

        # 2. Update order_items to point to master_product_id while keeping historical record
        await self.session.execute(text("""
            UPDATE order_items SET product_id = :master_id WHERE product_id = :dup_id
        """), {"master_id": master_product_id, "dup_id": dup_id})

        # 3. Mark duplicate product as ARCHIVED
        await self.session.execute(text("""
            UPDATE products SET status = 'ARCHIVED', updated_at = NOW() WHERE id = :dup_id
        """), {"dup_id": dup_id})

        # 4. If clean_title provided, update master product title
        if clean_title and clean_title.strip():
            await self.session.execute(text("""
                UPDATE products SET name = :title, updated_at = NOW() WHERE id = :master_id
            """), {"title": clean_title.strip(), "master_id": master_product_id})

        # 5. Mark candidate record as MERGED
        await self.session.execute(text("""
            UPDATE catalog_duplicate_candidates 
            SET status = 'MERGED', reviewed_at = NOW(), reviewed_by = 'admin'
            WHERE id = :cid
        """), {"cid": candidate_id})

        await self.session.commit()
        return {"status": "MERGED", "master_product_id": master_product_id, "merged_product_id": dup_id}

    async def dismiss_duplicate(self, candidate_id: str) -> Dict[str, Any]:
        await self.session.execute(text("""
            UPDATE catalog_duplicate_candidates 
            SET status = 'DISMISSED', reviewed_at = NOW(), reviewed_by = 'admin'
            WHERE id = :cid
        """), {"cid": candidate_id})
        await self.session.commit()
        return {"status": "DISMISSED", "candidate_id": candidate_id}

    async def run_ai_catalog_deduplication(self) -> Dict[str, Any]:
        """Scans catalog products, finds candidate duplicate pairs, evaluates
        with Gemini/100MillionSeek AI, and saves to catalog_duplicate_candidates."""
        import asyncio
        import uuid

        candidates_found = 0
        try:
            query = text("""
                SELECT 
                    p.id, p.name, p.brand, p.category_id, p.price, p.created_at,
                    c.name as category_name,
                    count(oi.id) as order_count
                FROM products p
                LEFT JOIN categories c ON c.id = p.category_id
                LEFT JOIN order_items oi ON oi.product_id = p.id
                WHERE p.status = 'ACTIVE'
                GROUP BY p.id, p.name, p.brand, p.category_id, p.price, p.created_at, c.name
                ORDER BY p.created_at DESC
                LIMIT 100;
            """)
            res = await self.session.execute(query)
            prods = [dict(r) for r in res.mappings().all()]

            # Pairwise comparison with strict heuristics & bounded AI evaluation
            ai_calls = 0
            for i in range(len(prods)):
                for j in range(i + 1, len(prods)):
                    if ai_calls >= 3:
                        break

                    p1 = prods[i]
                    p2 = prods[j]

                    try:
                        # Check if pair is already in candidates table
                        exists = (await self.session.execute(
                            text("""
                                SELECT id FROM catalog_duplicate_candidates
                                WHERE (product_a_id = :p1 AND product_b_id = :p2)
                                   OR (product_a_id = :p2 AND product_b_id = :p1)
                            """),
                            {"p1": str(p1["id"]), "p2": str(p2["id"])},
                        )).fetchone()
                        if exists:
                            continue

                        # High-confidence heuristic filter: token overlap >= 60% or (same brand and >= 50%)
                        name1_words = set(re.findall(r"\w+", p1["name"].lower()))
                        name2_words = set(re.findall(r"\w+", p2["name"].lower()))
                        overlap = len(name1_words & name2_words) / max(len(name1_words | name2_words), 1)

                        same_brand = bool(p1.get("brand") and p2.get("brand") and p1["brand"].lower() == p2["brand"].lower())

                        if overlap >= 0.60 or (same_brand and overlap >= 0.50):
                            ai_calls += 1
                            # Invoke AI Gateway to analyze with 4s timeout
                            try:
                                eval_res = await asyncio.wait_for(
                                    AIGateway.detect_duplicate_pair(
                                        {
                                            "id": str(p1["id"]),
                                            "name": p1["name"],
                                            "brand": p1.get("brand"),
                                            "category_name": p1.get("category_name"),
                                            "price_rupees": p1["price"] // 100 if p1["price"] > 10000 else p1["price"],
                                            "order_count": p1.get("order_count") or 0,
                                        },
                                        {
                                            "id": str(p2["id"]),
                                            "name": p2["name"],
                                            "brand": p2.get("brand"),
                                            "category_name": p2.get("category_name"),
                                            "price_rupees": p2["price"] // 100 if p2["price"] > 10000 else p2["price"],
                                            "order_count": p2.get("order_count") or 0,
                                        },
                                    ),
                                    timeout=4.0,
                                )
                            except Exception as ai_timeout_or_err:
                                logger.warning("AI deduplication call timed out or failed: %s, using heuristic", ai_timeout_or_err)
                                eval_res = {
                                    "is_duplicate": overlap >= 0.75,
                                    "confidence_score": int(overlap * 100),
                                    "suggested_master_id": str(p1["id"]) if (p1.get("order_count") or 0) >= (p2.get("order_count") or 0) else str(p2["id"]),
                                    "reason": f"High lexical title overlap ({int(overlap*100)}%) with identical brand.",
                                    "suggested_clean_title": p1["name"],
                                }

                            if eval_res.get("is_duplicate") and eval_res.get("confidence_score", 0) >= 70:
                                cid = str(uuid.uuid4())
                                await self.session.execute(text("""
                                    INSERT INTO catalog_duplicate_candidates (
                                        id, product_a_id, product_b_id, suggested_master_id,
                                        similarity_score, confidence_score, ai_reason, suggested_clean_title,
                                        status, detected_at
                                    )
                                    VALUES (
                                        :id, :pa, :pb, :master, :sim, :conf, :reason, :title, 'PENDING_REVIEW', NOW()
                                    );
                                """), {
                                    "id": cid,
                                    "pa": str(p1["id"]),
                                    "pb": str(p2["id"]),
                                    "master": eval_res.get("suggested_master_id") or str(p1["id"]),
                                    "sim": int(overlap * 100),
                                    "conf": eval_res.get("confidence_score", 85),
                                    "reason": eval_res.get("reason"),
                                    "title": eval_res.get("suggested_clean_title") or p1["name"],
                                })
                                candidates_found += 1
                    except Exception as pair_err:
                        logger.warning("Error evaluating duplicate pair (%s, %s): %s", p1.get("id"), p2.get("id"), pair_err)

            await self.session.commit()
        except Exception as scan_err:
            logger.exception("AI catalog deduplication scan failed: %s", scan_err)
            await self.session.rollback()

        return {"status": "success", "new_duplicates_detected": candidates_found}
