"""Admin service: real dashboard analytics, user directory, and runtime store
settings (COD, shipping, banners) persisted in business_settings."""
import json
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import DomainException
from core.store import get_store_business_id, get_store_settings
from modules.admin.schemas import DashboardStats, StoreSettingsUpdate, AdminInviteRequest


class AdminService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def activity(self, limit: int = 15) -> list[dict]:
        """Recent store activity for the admin notification bell: order and
        payment status changes from the last 3 days, newest first."""
        bid = await get_store_business_id(self.session)
        # Cast status to text: orders.status (orderstatus) and payments.status
        # (paymentstatus) are distinct enum types and UNION cannot mix them.
        res = await self.session.execute(text("""
            SELECT 'order' AS kind, o.id AS order_id, o.order_number AS ref,
                   o.status::text AS status, o.total AS total, o.updated_at AS at
            FROM orders o
            WHERE o.business_id = :bid AND o.deleted_at IS NULL
              AND o.updated_at > now() - interval '3 days'
            UNION ALL
            SELECT 'payment' AS kind, o.id AS order_id, o.order_number AS ref,
                   p.status::text AS status, p.amount AS total, p.updated_at AS at
            FROM payments p
            JOIN orders o ON o.id = p.order_id
            WHERE o.business_id = :bid
              AND p.updated_at > now() - interval '3 days'
            ORDER BY at DESC
            LIMIT :limit
        """), {"bid": bid, "limit": limit})
        return [
            {
                "kind": r["kind"],
                "order_id": str(r["order_id"]),
                "ref": r["ref"],
                "status": r["status"],
                "total": r["total"],
                "at": r["at"].isoformat(),
            }
            for r in res.mappings()
        ]

    async def dashboard(self) -> DashboardStats:
        bid = await get_store_business_id(self.session)

        today = (await self.session.execute(text("""
            SELECT count(*)::int,
                   COALESCE(sum(total) FILTER (WHERE status NOT IN ('CANCELLED','REFUNDED')), 0)::int
            FROM orders
            WHERE business_id = :bid AND deleted_at IS NULL
              AND created_at >= date_trunc('day', now())
        """), {"bid": bid})).one()

        status_counts = (await self.session.execute(text("""
            SELECT status, count(*)::int FROM orders
            WHERE business_id = :bid AND deleted_at IS NULL
              AND status IN ('PENDING','CONFIRMED','PROCESSING')
            GROUP BY status
        """), {"bid": bid})).fetchall()
        by_status = {s: c for s, c in status_counts}

        stock = (await self.session.execute(text("""
            SELECT
              count(*) FILTER (WHERE i.on_hand - i.reserved <= 0)::int AS out_of_stock,
              count(*) FILTER (WHERE i.on_hand - i.reserved > 0 AND i.on_hand - i.reserved <= i.low_stock_threshold)::int AS low
            FROM inventory i WHERE i.business_id = :bid
        """), {"bid": bid})).one()

        pending_payments = (await self.session.execute(text("""
            SELECT count(*)::int FROM payments p
            JOIN orders o ON o.id = p.order_id
            WHERE o.business_id = :bid AND p.status = 'PENDING'
        """), {"bid": bid})).scalar()

        customers = (await self.session.execute(text("""
            SELECT count(DISTINCT user_id)::int FROM orders
            WHERE business_id = :bid AND user_id IS NOT NULL
        """), {"bid": bid})).scalar()

        offers = (await self.session.execute(text("""
            SELECT count(*)::int FROM products
            WHERE business_id = :bid AND status = 'ACTIVE'
              AND sale_price IS NOT NULL AND sale_price > 0
              AND offer_starts_at IS NOT NULL AND offer_starts_at <= now()
              AND (offer_ends_at IS NULL OR offer_ends_at >= now())
        """), {"bid": bid})).scalar()

        revenue_14d = (await self.session.execute(text("""
            SELECT to_char(d.day, 'YYYY-MM-DD') AS date,
                   COALESCE(sum(o.total), 0)::int AS revenue_paise,
                   count(o.id)::int AS orders
            FROM generate_series(date_trunc('day', now()) - interval '13 days',
                                 date_trunc('day', now()), interval '1 day') AS d(day)
            LEFT JOIN orders o
              ON date_trunc('day', o.created_at) = d.day
             AND o.business_id = :bid AND o.deleted_at IS NULL
             AND o.status NOT IN ('CANCELLED', 'REFUNDED')
            GROUP BY d.day ORDER BY d.day
        """), {"bid": bid})).mappings().all()

        recent_orders = (await self.session.execute(text("""
            SELECT id, order_number, status, total, payment_method,
                   created_at, shipping_address->>'full_name' AS customer_name
            FROM orders
            WHERE business_id = :bid AND deleted_at IS NULL
            ORDER BY created_at DESC LIMIT 10
        """), {"bid": bid})).mappings().all()

        top_products = (await self.session.execute(text("""
            SELECT oi.product_id, oi.product_name,
                   sum(oi.quantity)::int AS qty,
                   sum(oi.subtotal)::int AS revenue_paise
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            WHERE o.business_id = :bid AND o.deleted_at IS NULL
              AND o.created_at >= now() - interval '30 days'
              AND o.status NOT IN ('CANCELLED', 'REFUNDED')
            GROUP BY oi.product_id, oi.product_name
            ORDER BY revenue_paise DESC LIMIT 8
        """), {"bid": bid})).mappings().all()

        return DashboardStats(
            today_orders=today[0],
            today_revenue_paise=today[1],
            pending_orders=by_status.get("PENDING", 0),
            processing_orders=by_status.get("PROCESSING", 0) + by_status.get("CONFIRMED", 0),
            low_stock_count=stock.low,
            out_of_stock_count=stock.out_of_stock,
            pending_payments=pending_payments,
            total_customers=customers,
            active_offers=offers,
            revenue_14d=[dict(r) for r in revenue_14d],
            recent_orders=[
                {
                    "id": str(r["id"]), "order_number": r["order_number"],
                    "status": str(r["status"]), "total": r["total"],
                    "payment_method": r["payment_method"],
                    "customer_name": r["customer_name"],
                    "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                }
                for r in recent_orders
            ],
            top_products_30d=[dict(r) for r in top_products],
        )

    # ------------------------------------------------------------------ #
    # Users directory                                                       #
    # ------------------------------------------------------------------ #

    async def suspend_user(self, user_id: str, reason: str) -> None:
        """Suspend a customer account with a user-visible reason."""
        # users RLS: UPDATE only matches rows whose id == app.user_id, so set
        # the context to the TARGET user for this statement.
        await self.session.execute(
            text("SELECT set_config('app.user_id', :u, true)"), {"u": user_id},
        )
        res = await self.session.execute(
            text("UPDATE users SET suspended = true, suspension_reason = :r WHERE id = :u"),
            {"r": reason.strip() or "Policy violation", "u": user_id},
        )
        if res.rowcount == 0:
            raise DomainException("User not found", code="NOT_FOUND", status_code=404)
        await self._revoke_user_sessions(user_id)
        await self.session.commit()

    async def unsuspend_user(self, user_id: str) -> None:
        await self.session.execute(
            text("SELECT set_config('app.user_id', :u, true)"), {"u": user_id},
        )
        res = await self.session.execute(
            text("UPDATE users SET suspended = false, suspension_reason = NULL WHERE id = :u"),
            {"u": user_id},
        )
        if res.rowcount == 0:
            raise DomainException("User not found", code="NOT_FOUND", status_code=404)
        await self.session.commit()

    async def delete_user(self, user_id: str) -> None:
        """Admin hard-remove of an account, preserving order/payment history.

        The row stays (orders reference user_id) but every personal field is
        anonymized and sign-in is impossible. Order history remains intact
        for the business record, as required.
        """
        if str(user_id).lower() == "adarsh2001gop@gmail.com":
            raise DomainException(
                "Master Administrator account cannot be deleted",
                code="FORBIDDEN",
                status_code=403,
            )

        row = (await self.session.execute(
            text("SELECT id, email, first_name, last_name, phone FROM users WHERE id = :u OR email = :u"),
            {"u": user_id},
        )).mappings().first()
        if not row:
            raise DomainException("User not found", code="NOT_FOUND", status_code=404)

        user_email = (row.get("email") or "").lower()
        if user_email == "adarsh2001gop@gmail.com":
            raise DomainException(
                "Master Administrator account cannot be deleted",
                code="FORBIDDEN",
                status_code=403,
            )

        bid = await get_store_business_id(self.session)
        role = (await self.session.execute(text(
            "SELECT role FROM business_members WHERE business_id = :bid AND user_id = :uid LIMIT 1"
        ), {"bid": bid, "uid": user_id})).scalar()
        if role in ("owner", "platform_admin"):
            raise DomainException(
                "Staff accounts cannot be deleted here", code="FORBIDDEN", status_code=403,
            )

        # users RLS: the anonymize UPDATE only matches when app.user_id is
        # the target user — switch the context for the remainder of the tx.
        await self.session.execute(
            text("SELECT set_config('app.user_id', :u, true)"), {"u": user_id},
        )

        anon_email = f"deleted-{user_id[:8]}@deleted.elektrix.invalid"
        await self.session.execute(text("""
            UPDATE users SET
                email = :e, first_name = 'Deleted', last_name = 'User',
                phone = NULL, is_active = false, deleted_at = now(),
                suspended = false, suspension_reason = NULL,
                password_hash = 'deleted:account', mfa_enabled = false,
                addresses = '[]'::json, wishlist = '[]'::json
            WHERE id = :u
        """), {"e": anon_email, "u": user_id})
        await self.session.commit()
        await self._revoke_user_sessions(user_id)
        await self.session.commit()

    async def _revoke_user_sessions(self, user_id: str) -> None:
        """Kill every active session family for the user (best-effort)."""
        try:
            from core.redis import redis_manager
            redis = redis_manager.client
            fams = await redis.smembers(f"auth:user:{user_id}:families") or []
            for fam in fams:
                fam = fam.decode() if isinstance(fam, bytes) else fam
                await redis.delete(f"auth:family:{fam}")
            await redis.delete(f"auth:user:{user_id}:families")
        except Exception:
            pass

    async def customer_overview(self, user_id: str) -> dict:
        """Everything the admin needs about one customer: profile, orders,
        payments and saved addresses — from live data."""
        profile = (await self.session.execute(text("""
            SELECT id, email, first_name, last_name, phone, is_active, suspended,
                   suspension_reason, is_email_verified, created_at,
                   COALESCE(addresses, '[]'::json) AS addresses
            FROM users WHERE id = :u
        """), {"u": user_id})).mappings().first()
        if not profile:
            # The admin customers list may pass a legacy customers-record id;
            # resolve the account via that record's email.
            cust_email = (await self.session.execute(text(
                "SELECT email FROM customers WHERE id = :u"
            ), {"u": user_id})).scalar()
            if cust_email:
                profile = (await self.session.execute(text("""
                    SELECT id, email, first_name, last_name, phone, is_active, suspended,
                           suspension_reason, is_email_verified, created_at,
                           COALESCE(addresses, '[]'::json) AS addresses
                    FROM users WHERE lower(email) = lower(:e)
                """), {"e": cust_email})).mappings().first()
        if not profile:
            raise DomainException("User not found", code="NOT_FOUND", status_code=404)

        target_uid = str(profile["id"])

        orders = (await self.session.execute(text("""
            SELECT o.id, o.order_number, o.status::text AS status, o.total, o.created_at,
                   (SELECT count(*) FROM order_items oi WHERE oi.order_id = o.id)::int AS items
            FROM orders o
            WHERE o.user_id = :u
            ORDER BY o.created_at DESC
            LIMIT 100
        """), {"u": target_uid})).mappings().all()

        payments = (await self.session.execute(text("""
            SELECT p.id, p.order_id, o.order_number, p.status::text AS status,
                   p.amount, p.currency, p.provider::text AS provider, p.created_at
            FROM payments p
            LEFT JOIN orders o ON o.id = p.order_id
            WHERE p.user_id = :u
            ORDER BY p.created_at DESC
            LIMIT 100
        """), {"u": target_uid})).mappings().all()

        addresses = (await self.session.execute(text("""
            SELECT id, COALESCE(label, 'Address') AS label, full_name, phone,
                   line1, line2, city, state, pincode, is_default
            FROM addresses WHERE user_id = :u
            ORDER BY is_default DESC, created_at DESC
        """), {"u": target_uid})).mappings().all()

        addrs_list = [dict(a) for a in addresses]
        seen_pins = {f"{a.get('line1', '')}_{a.get('pincode', '')}" for a in addrs_list}

        # Check profile json addresses if present
        raw_u_addrs = profile.get("addresses") or []
        if isinstance(raw_u_addrs, list):
            for idx, a in enumerate(raw_u_addrs):
                if isinstance(a, dict) and a.get("line1"):
                    key = f"{a.get('line1')}_{a.get('pincode')}"
                    if key not in seen_pins:
                        seen_pins.add(key)
                        addrs_list.append({
                            "id": f"u-addr-{idx}",
                            "label": a.get("label") or "Saved Address",
                            "full_name": a.get("full_name") or f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip() or "Customer",
                            "phone": a.get("phone") or profile.get("phone", ""),
                            "line1": a.get("line1", ""),
                            "line2": a.get("line2"),
                            "city": a.get("city", ""),
                            "state": a.get("state", ""),
                            "pincode": a.get("pincode", ""),
                            "is_default": idx == 0 and len(addrs_list) == 0,
                        })

        # Also fallback to order shipping addresses if needed
        order_addrs = (await self.session.execute(text("""
            SELECT o.shipping_address
            FROM orders o
            WHERE o.user_id = :u AND o.shipping_address IS NOT NULL
            ORDER BY o.created_at DESC
            LIMIT 10
        """), {"u": target_uid})).scalars().all()
        for idx, sa in enumerate(order_addrs or []):
            if isinstance(sa, dict) and sa.get("line1"):
                key = f"{sa.get('line1')}_{sa.get('pincode')}"
                if key not in seen_pins:
                    seen_pins.add(key)
                    addrs_list.append({
                        "id": f"order-addr-{idx}",
                        "label": sa.get("label") or "Order Delivery Address",
                        "full_name": sa.get("full_name") or sa.get("name") or profile.get("first_name", "Customer"),
                        "phone": sa.get("phone") or profile.get("phone", ""),
                        "line1": sa.get("line1") or "",
                        "line2": sa.get("line2"),
                        "city": sa.get("city") or "",
                        "state": sa.get("state") or "",
                        "pincode": sa.get("pincode") or "",
                        "is_default": len(addrs_list) == 0,
                    })

        profile_dict = dict(profile)
        crm_row = (await self.session.execute(text(
            "SELECT id, name, address, notes FROM customers WHERE lower(email) = lower(:e) LIMIT 1"
        ), {"e": profile_dict.get("email", "")})).mappings().first()

        # Resolve display name if users.first_name is still the OTP placeholder ("Customer")
        from modules.users.profile_sync import is_placeholder_name, split_full_name
        if is_placeholder_name(profile_dict.get("first_name"), profile_dict.get("last_name")):
            candidate = ""
            if crm_row and not is_placeholder_name(crm_row.get("name")):
                candidate = str(crm_row.get("name") or "").strip()
            if not candidate and addrs_list:
                for addr_item in addrs_list:
                    fn_cand = str(addr_item.get("full_name") or "").strip()
                    if fn_cand and not is_placeholder_name(fn_cand):
                        candidate = fn_cand
                        break
            if candidate:
                fn, ln = split_full_name(candidate)
                profile_dict["first_name"] = fn
                profile_dict["last_name"] = ln

        if crm_row:
            profile_dict["crm"] = {
                "customer_id": str(crm_row["id"]),
                "name": crm_row["name"],
                "address": crm_row["address"],
                "notes": crm_row["notes"],
            }

        return {
            "profile": profile_dict,
            "orders": [dict(o) for o in orders],
            "payments": [dict(x) for x in payments],
            "addresses": addrs_list,
        }

    async def update_customer_account(
        self,
        user_id: str,
        payload: "AdminCustomerUpdate",
        *,
        actor_user_id: Optional[str] = None,
    ) -> dict:
        """Full admin edit for any customer account (`users` + synced CRM `customers`)."""
        from modules.users.models import User as _User
        from modules.users.profile_sync import sync_customer_profile_from_contact
        from modules.auth.service import AuthService

        target = await self.session.get(_User, str(user_id))
        if not target or target.deleted_at is not None:
            raise DomainException("Customer account not found", code="NOT_FOUND", status_code=404)

        full_name = payload.name
        if full_name is None and (payload.first_name is not None or payload.last_name is not None):
            fn = payload.first_name if payload.first_name is not None else (target.first_name or "")
            ln = payload.last_name if payload.last_name is not None else (target.last_name or "")
            full_name = f"{fn} {ln}".strip()

        await sync_customer_profile_from_contact(
            self.session,
            target,
            full_name=full_name,
            email=str(payload.email) if payload.email is not None else None,
            phone=payload.phone,
            force=True,
            restore_user_id=None,
        )

        # Apply direct password / is_active changes under target's RLS user context
        await self.session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(target.id)},
        )
        if payload.password:
            pwd_hash = AuthService(self.session).get_password_hash(payload.password)
            await self.session.execute(
                text("UPDATE users SET password_hash = :ph, updated_at = now() WHERE id = :uid"),
                {"ph": pwd_hash, "uid": str(target.id)},
            )
        if payload.is_active is not None:
            await self.session.execute(
                text("UPDATE users SET is_active = :ia, updated_at = now() WHERE id = :uid"),
                {"ia": payload.is_active, "uid": str(target.id)},
            )

        if payload.address is not None or payload.notes is not None:
            await self.session.execute(
                text(
                    "UPDATE customers SET "
                    "address = COALESCE(:addr, address), "
                    "notes = COALESCE(:notes, notes), "
                    "updated_at = now() "
                    "WHERE lower(email) = lower(:em)"
                ),
                {
                    "addr": payload.address,
                    "notes": payload.notes,
                    "em": (target.email or "").strip().lower(),
                },
            )

        if actor_user_id:
            await self.session.execute(
                text("SELECT set_config('app.user_id', :uid, true)"),
                {"uid": str(actor_user_id)},
            )
        await self.session.commit()
        return await self.customer_overview(str(target.id))

    async def list_users(
        self,
        q: Optional[str],
        page: int,
        page_size: int,
        team_only: bool = False,
    ):
        store_bid = await get_store_business_id(self.session)
        clauses = []
        params: dict = {"lim": page_size, "off": (page - 1) * page_size, "store_bid": store_bid}
        if q:
            clauses.append("(u.email ILIKE :q OR u.first_name ILIKE :q OR u.last_name ILIKE :q)")
            params["q"] = f"%{q}%"
        if team_only:
            clauses.append("""
                EXISTS (
                    SELECT 1 FROM business_members bm2
                    WHERE bm2.user_id = u.id
                      AND bm2.business_id = :store_bid
                      AND bm2.role IN ('owner', 'platform_admin', 'staff')
                )
            """)
        filters = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        # Aggregate roles ONLY from the canonical ELEKTRIX platform business
        # so marketplace seller memberships never grant/display admin roles.
        rows = (await self.session.execute(text(f"""
            SELECT u.id, u.email, u.first_name, u.last_name, u.is_active, u.suspended,
                   u.suspension_reason, u.created_at,
                   COALESCE(
                       array_agg(DISTINCT bm.role)
                       FILTER (WHERE bm.role IS NOT NULL AND bm.business_id = :store_bid),
                       ARRAY[]::text[]
                   ) AS roles
            FROM users u
            LEFT JOIN business_members bm
                   ON bm.user_id = u.id
                  AND bm.business_id = :store_bid
            {filters}
            GROUP BY u.id
            ORDER BY u.created_at DESC
            LIMIT :lim OFFSET :off
        """), params)).mappings().all()
        count_params: dict = {}
        if q:
            count_params["q"] = params["q"]
        if team_only:
            count_params["store_bid"] = store_bid
        total = (await self.session.execute(text(f"""
            SELECT count(*) FROM users u {filters}
        """), count_params)).scalar()
        return [dict(r) for r in rows], total

    # ------------------------------------------------------------------ #
    # Store settings (COD / shipping / banner)                              #
    # ------------------------------------------------------------------ #

    async def get_settings(self) -> dict:
        return await get_store_settings(self.session)

    async def update_settings(self, update: StoreSettingsUpdate) -> dict:
        bid = await get_store_business_id(self.session)
        current = await self.get_settings()

        banner = dict(current.get("banner") or {})
        changed = False
        fields = update.model_dump(exclude_unset=True)

        banner_field_map = {
            "banner_title": "title", "banner_subtitle": "subtitle",
            "banner_image_url": "image_url", "banner_link": "link",
            "banner_active": "active",
            "banner_starts_at": "starts_at", "banner_ends_at": "ends_at",
        }
        for key, value in fields.items():
            if key in banner_field_map:
                banner[banner_field_map[key]] = value
                changed = True

        store_cfg = {
            "cod_enabled": fields.get("cod_enabled", current["cod_enabled"]),
            "cod_fee_paise": fields.get("cod_fee_paise", current["cod_fee_paise"]),
            "cod_max_order_paise": fields.get("cod_max_order_paise", current["cod_max_order_paise"]),
            "free_shipping_threshold_paise": fields.get(
                "free_shipping_threshold_paise", current["free_shipping_threshold_paise"]
            ),
            "flat_shipping_paise": fields.get("flat_shipping_paise", current["flat_shipping_paise"]),
            "min_order_paise": fields.get("min_order_paise", current.get("min_order_paise", 0)),
            "banner": banner,
            "announcement": fields.get("announcement", current.get("announcement")),
            "hero_slides": fields.get("hero_slides", current.get("hero_slides", [])),
            "promo_tiles": fields.get("promo_tiles", current.get("promo_tiles", [])),
            "category_pages": fields.get("category_pages", current.get("category_pages", {})),
            "default_gateway": fields.get("default_gateway", current.get("default_gateway")),
            "category_gateways": (
                fields["category_gateways"]
                if "category_gateways" in fields and fields["category_gateways"] is not None
                else current.get("category_gateways", {})
            ),
            "pickup_location": fields.get("pickup_location", current.get("pickup_location")),
        }

        await self.session.execute(text("""
            INSERT INTO business_settings (id, business_id, config)
            VALUES (gen_random_uuid()::text, :bid, jsonb_build_object('store', CAST(:cfg AS jsonb)))
            ON CONFLICT (business_id)
            DO UPDATE SET config = business_settings.config || jsonb_build_object('store', CAST(:cfg AS jsonb)),
                          updated_at = now()
        """), {"bid": bid, "cfg": json.dumps(store_cfg)})
        await self.session.commit()
        return await self.get_settings()

    async def invite_admin(self, data: AdminInviteRequest) -> None:
        from passlib.hash import argon2
        from modules.users.models import User
        import uuid
        
        bid = await get_store_business_id(self.session)
        
        # Check if user exists
        user_id = (await self.session.execute(text("SELECT id FROM users WHERE email = :email"), {"email": data.email})).scalar()
        
        if not user_id:
            user_id = str(uuid.uuid4())
            await self.session.execute(text("""
                INSERT INTO users (id, email, password_hash, first_name, last_name, is_active, is_email_verified)
                VALUES (:id, :email, :pw, :fn, :ln, true, true)
            """), {
                "id": user_id, "email": data.email, "pw": argon2.hash(data.password),
                "fn": data.first_name, "ln": data.last_name
            })
            
        # Insert into business_members
        existing = (await self.session.execute(text("""
            SELECT id FROM business_members WHERE business_id = :bid AND user_id = :uid LIMIT 1
        """), {"bid": bid, "uid": user_id})).scalar()
        
        if not existing:
            # Use a valid RoleType value. 'admin' is not a known role and is
            # absent from the RLS staff check, so invited users would have
            # been silently non-functional. Invites grant the LEAST privilege
            # that still works: staff (owners can promote afterwards).
            await self.session.execute(text("""
                INSERT INTO business_members (id, business_id, user_id, role)
                VALUES (:id, :bid, :uid, 'staff')
            """), {"id": str(uuid.uuid4()), "bid": bid, "uid": user_id})

        await self.session.commit()

    async def revoke_admin(self, user_id: str) -> None:
        if str(user_id).lower() == "adarsh2001gop@gmail.com":
            raise DomainException(
                "Master Administrator access cannot be revoked", code="FORBIDDEN", status_code=403
            )
        user_row = (await self.session.execute(text("SELECT email FROM users WHERE id = :uid OR email = :uid"), {"uid": user_id})).fetchone()
        email = (user_row[0] or "").lower() if user_row else ""
        if email == "adarsh2001gop@gmail.com":
            raise DomainException(
                "Master Administrator access cannot be revoked", code="FORBIDDEN", status_code=403
            )
        bid = await get_store_business_id(self.session)
        # Guard: never allow revoking the last owner or an owner record
        # outright — ownership transfers must be deliberate.
        role = (await self.session.execute(text("""
            SELECT role FROM business_members WHERE business_id = :bid AND user_id = :uid LIMIT 1
        """), {"bid": bid, "uid": user_id})).scalar()
        if role in ("owner", "platform_admin"):
            raise DomainException(
                "Owners and platform admins cannot be revoked via this endpoint", code="FORBIDDEN", status_code=403
            )
        await self.session.execute(text("""
            DELETE FROM business_members WHERE business_id = :bid AND user_id = :uid
        """), {"bid": bid, "uid": user_id})
        await self.session.commit()
