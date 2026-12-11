import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core.exceptions import DomainException
from core.models import OutboxEvent
from core.store import get_store_settings
from modules.carts.repository import CartRepository
from modules.customers.repository import CustomerRepository
from modules.inventory.service import InventoryService
from modules.orders.models import Order, OrderItem, OrderStatus
from modules.orders.pricing import effective_price
from modules.orders.repository import OrderRepository
from modules.orders.schemas import (
    CheckoutRequest,
    OrderCreate,
    OrderResponse,
    OrderResponseV2,
    OrderStatusUpdate,
    PaginatedOrdersResponse,
    PaginatedOrdersResponseV2,
    RefundStatusInfo,
)
from modules.products.models import ProductStatus
from modules.products.repository import ProductRepository
from modules.users.models import User


# Allowed Order Status Transitions
VALID_TRANSITIONS = {
    OrderStatus.PENDING: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED, OrderStatus.PAYMENT_FAILED},
    OrderStatus.PAYMENT_PENDING: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED, OrderStatus.PAYMENT_FAILED},
    OrderStatus.PAYMENT_FAILED: {OrderStatus.CANCELLED},
    OrderStatus.CONFIRMED: {OrderStatus.PROCESSING, OrderStatus.PACKED, OrderStatus.SHIPPED, OrderStatus.OUT_FOR_DELIVERY, OrderStatus.CANCELLED},
    OrderStatus.PROCESSING: {OrderStatus.PACKED, OrderStatus.SHIPPED, OrderStatus.OUT_FOR_DELIVERY, OrderStatus.CANCELLED},
    OrderStatus.PACKED: {OrderStatus.SHIPPED, OrderStatus.OUT_FOR_DELIVERY, OrderStatus.CANCELLED},
    OrderStatus.SHIPPED: {OrderStatus.OUT_FOR_DELIVERY, OrderStatus.DELIVERED, OrderStatus.CANCELLED},
    OrderStatus.OUT_FOR_DELIVERY: {OrderStatus.DELIVERED, OrderStatus.CANCELLED},
    OrderStatus.DELIVERED: {OrderStatus.REFUNDED, OrderStatus.RETURNED},
    OrderStatus.RETURNED: {OrderStatus.REFUNDED},
    OrderStatus.CANCELLED: set(),
    OrderStatus.REFUNDED: set(),
}


class OrderService:
    def __init__(self, session: AsyncSession):
        self.session = session
        self.repository = OrderRepository(session)
        self.product_repo = ProductRepository(session)
        self.customer_repo = CustomerRepository(session)
        self.inventory = InventoryService(session)
        self.cart_repo = CartRepository(session)

    # ------------------------------------------------------------------ #
    # Payment-retry window (failed ONLINE payments)                        #
    #   0-30 min: stock stays reserved for this buyer; retry always works  #
    #   30 min-2 h: stock returns to the pool; retry re-reserves if the    #
    #               items are still available, otherwise "sold out"        #
    #   > 2 h: order is cancelled; the buyer can reorder from the page     #
    # ------------------------------------------------------------------ #

    async def _reconcile_before_expiry(self, order: Order) -> str:
        """Ask the payment gateway whether this order was actually paid before
        expiring it. Returns 'captured', 'unpaid', or 'error'."""
        try:
            from modules.payments.service import PaymentService

            res = await PaymentService(self.session).reconcile_order_payments(
                str(order.id), include_failed=True
            )
            if res.get("reconciled") == "captured" or res.get("order_status") == OrderStatus.CONFIRMED.value:
                await self.session.refresh(order)
                return "captured"
            return "unpaid"
        except Exception as exc:
            logger.warning(
                "apply_payment_window: gateway check failed for order=%s (%s) — deferring expiry",
                order.id, exc,
            )
            return "error"

    async def apply_payment_window(self, order: Order) -> None:
        """Lazily advance a failed-payment order through its retry window.
        Called on order reads and payment initiation — it mutates only when
        a threshold has been crossed, so it is safe to call repeatedly."""
        from datetime import timedelta

        # Stale unpaid ONLINE orders: 2 hours after placement, verify with the
        # gateway FIRST, and only cancel + release if genuinely unpaid.
        if order.status == OrderStatus.PENDING:
            if (order.payment_method or "").upper() != "ONLINE":
                return
            created = order.created_at
            if created is not None:
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - created >= timedelta(hours=2):
                    if await self._reconcile_before_expiry(order) != "unpaid":
                        return
                    if order.stock_released_at is None:
                        await self.inventory.release_for_order(order)
                        order.stock_released_at = datetime.now(timezone.utc)
                    order.status = OrderStatus.CANCELLED
                    order.notes = (order.notes or "").strip() + "\n[unpaid order expired after 2 hours]"
                    await self.repository.update(order)
                    await self.session.commit()
                    await self.session.refresh(order)
            return

        if order.status != OrderStatus.PAYMENT_FAILED or (order.payment_method or "").upper() == "COD":
            return
        failed_at = order.updated_at
        if failed_at is None:
            return
        if failed_at.tzinfo is None:
            failed_at = failed_at.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        age = now - failed_at

        changed = False
        if age >= timedelta(hours=2):
            if await self._reconcile_before_expiry(order) != "unpaid":
                return
            if order.stock_released_at is None:
                await self.inventory.release_for_order(order)
                order.stock_released_at = now
            order.status = OrderStatus.CANCELLED
            order.notes = (order.notes or "").strip() + "\n[payment retry window expired]"
            changed = True
        elif age >= timedelta(minutes=30) and order.stock_released_at is None:
            await self.inventory.release_for_order(order)
            order.stock_released_at = now
            changed = True

        if changed:
            await self.repository.update(order)
            await self.session.commit()
            # Reload server-side fields (updated_at onupdate) so the caller
            # can serialize the object without triggering a lazy refresh
            # outside the async context (MissingGreenlet).
            await self.session.refresh(order)

    async def _get_current_business_id(self) -> str:
        res = await self.session.execute(
            text("SELECT NULLIF(current_setting('app.business_id', true), '')")
        )
        current_b_id = res.scalar()
        if not current_b_id:
            raise DomainException(
                "Tenant context missing or invalid",
                code="UNAUTHORIZED",
                status_code=401
            )
        return str(current_b_id)

    # ------------------------------------------------------------------ #
    # Checkout — the ONLY customer path for creating orders              #
    # ------------------------------------------------------------------ #

    async def _resolve_line_attribution(
        self, line_items: Sequence[Tuple[str, Optional[str], int, Optional[str]]]
    ) -> Dict[str, Dict[str, Optional[str]]]:
        """Map each product in the basket to the seller/offer that fulfils it.

        The catalog is shared: `products.seller_id` records who entered the
        product, not who sells it. Fulfilment therefore comes from
        `seller_listings`:

          1. an explicitly chosen listing (buyer picked an offer) wins;
          2. otherwise the cheapest active listing with stock at or above the
             requested quantity;
          3. otherwise the cheapest active listing at all;
          4. only if the product has no listing does it fall back to the
             author, so catalog-only legacy products still attribute.

        Returns `{product_id: {"seller_id": ..., "listing_id": ...}}`.
        """
        if not line_items:
            return {}

        wanted_listing = {
            pid: lid for pid, _vid, _qty, lid in line_items if lid
        }
        product_ids = sorted({pid for pid, _vid, _qty, _lid in line_items})
        quantities = {pid: qty for pid, _vid, qty, _lid in line_items}

        rows = (await self.session.execute(
            text("""
                SELECT sl.id, p.id AS product_id, sl.seller_id, sl.stock, sl.price,
                       sl.is_active, p.seller_id AS author_id
                FROM products p
                LEFT JOIN seller_listings sl ON sl.product_id = p.id
                WHERE p.id = ANY(:pids)
                ORDER BY sl.price ASC NULLS LAST
            """),
            {"pids": product_ids},
        )).mappings().all()

        by_product: Dict[str, Dict[str, Any]] = {}
        author_by_product: Dict[str, Optional[str]] = {}
        for r in rows:
            pid = str(r["product_id"])
            author_by_product.setdefault(
                pid, str(r["author_id"]) if r["author_id"] else None
            )
            if r["id"] and r["is_active"]:
                by_product.setdefault(pid, {}).setdefault("listings", []).append(r)

        attribution: Dict[str, Dict[str, Optional[str]]] = {}
        for pid in product_ids:
            candidates = by_product.get(pid, {}).get("listings", [])

            chosen = None
            explicit_id = wanted_listing.get(pid)
            if explicit_id:
                chosen = next((c for c in candidates if str(c["id"]) == explicit_id), None)
                if chosen is None:
                    raise DomainException(
                        "The selected offer is no longer available — please "
                        "refresh the product page and try again.",
                        code="OFFER_UNAVAILABLE", status_code=409,
                    )

            if chosen is None:
                need = int(quantities.get(pid) or 1)
                in_stock = [c for c in candidates if int(c["stock"] or 0) >= need]
                chosen = (in_stock or candidates or [None])[0]

            if chosen is not None:
                attribution[pid] = {
                    "seller_id": str(chosen["seller_id"]) if chosen["seller_id"] else None,
                    "listing_id": str(chosen["id"]),
                }
            else:
                attribution[pid] = {
                    "seller_id": author_by_product.get(pid),
                    "listing_id": None,
                }
        return attribution

    async def _generate_order_number(self) -> str:
        stamp = datetime.now(timezone.utc).strftime("%y%m%d")
        for _ in range(6):
            candidate = f"ELK-{stamp}-{secrets.token_hex(3).upper()}"
            res = await self.session.execute(
                text("SELECT 1 FROM orders WHERE order_number = :n"), {"n": candidate}
            )
            if res.scalar() is None:
                return candidate
        raise DomainException(
            "Could not allocate order number", code="ORDER_NUMBER_EXHAUSTED", status_code=500
        )

    async def _resolve_checkout_address(
        self, data: CheckoutRequest, user: User
    ) -> dict:
        if data.address_id:
            from sqlalchemy import select
            from modules.addresses.models import Address

            res = await self.session.execute(
                select(Address).where(
                    Address.id == data.address_id, Address.user_id == str(user.id)
                )
            )
            addr = res.scalar_one_or_none()
            if not addr:
                raise DomainException(
                    "Address not found", code="NOT_FOUND", status_code=404
                )
            return {
                "full_name": addr.full_name, "phone": addr.phone,
                "line1": addr.line1, "line2": addr.line2, "city": addr.city,
                "state": addr.state, "pincode": addr.pincode, "country": addr.country,
            }
        if data.shipping_address:
            return data.shipping_address.model_dump()
        raise DomainException(
            "A shipping address is required (address_id or shipping_address)",
            code="BAD_REQUEST", status_code=400,
        )

    async def checkout(self, data: CheckoutRequest, current_user: User) -> Tuple[Order, bool]:
        """Transactionally convert a cart (or explicit items) into an order.

        Guarantees (all inside ONE database transaction):
          - items/prices resolved from the DB at effective price (never client input)
          - stock reserved atomically; oversell impossible (guard inside UPDATE)
          - coupon validated + redeemed atomically (row lock + guarded increment)
          - server-computed totals with shipping rules and COD fees
          - order number allocated, address snapshotted, outbox event written
          - cart cleared on success

        Returns (order, payment_required). ONLINE payments are initiated by the
        router AFTER this commit (provider HTTP calls stay out of the tx).
        """
        business_id = await self._get_current_business_id()

        # Idempotent replay: same key returns the existing order
        if data.idempotency_key:
            existing = await self.repository.get_by_idempotency_key(data.idempotency_key)
            if existing:
                return existing, existing.payment_method == "ONLINE" and existing.status == OrderStatus.PENDING

        store_cfg = await get_store_settings(self.session)

        # ---- Resolve line items -------------------------------------------
        # Each line carries an optional chosen listing id so a shared-catalog
        # product is attributed to the seller who actually fulfils it.
        line_items: List[Tuple[str, Optional[str], int, Optional[str]]] = []
        used_cart_id: Optional[str] = None

        if data.items:
            for it in data.items:
                line_items.append(
                    (it.product_id, it.variant_id, it.quantity, it.seller_listing_id)
                )
        else:
            cart = await self.cart_repo.get_by_user(str(current_user.id))
            if not cart or not cart.items:
                raise DomainException(
                    "Your cart is empty", code="CART_EMPTY", status_code=400
                )
            used_cart_id = str(cart.id)
            for item in cart.items:
                line_items.append((item.product_id, item.variant_id, item.quantity, None))

        # ---- Price resolution from DB -------------------------------------
        subtotal = 0
        order_items: List[OrderItem] = []
        products_by_id = {}

        for product_id, variant_id, quantity, _listing_id in line_items:
            product = await self.product_repo.get_by_id(product_id)
            if not product or product.business_id != business_id:
                raise DomainException(
                    f"Product {product_id} is not available", code="NOT_FOUND", status_code=404
                )
            if product.status != ProductStatus.ACTIVE:
                raise DomainException(
                    f"'{product.name}' is no longer available", code="PRODUCT_UNAVAILABLE", status_code=409
                )
            products_by_id[product_id] = product

        # Resolve seller attribution per line.
        #
        # This used to read `products.seller_id`, which is now *provenance only*
        # (who entered the product into the shared catalog). With a shared
        # catalog the fulfilling seller is whoever owns the listing the buyer
        # chose, or — when the client sends no offer — the cheapest active offer
        # that has stock. Only when a product has no listing at all do we fall
        # back to the author, so legacy catalog-only products still attribute.
        attribution = await self._resolve_line_attribution(line_items)

        seller_ids = {a["seller_id"] for a in attribution.values() if a["seller_id"]}
        seller_name_map: Dict[str, str] = {}
        if seller_ids:
            s_rows = (await self.session.execute(
                text("SELECT id, business_name FROM sellers WHERE id = ANY(:sids)"),
                {"sids": list(seller_ids)},
            )).fetchall()
            for sid, bname in s_rows:
                if bname:
                    seller_name_map[str(sid)] = bname

        for product_id, variant_id, quantity, _listing_id in line_items:
            product = products_by_id[product_id]
            unit_price = effective_price(product)
            variant_name = None
            if variant_id:
                variant = next((v for v in product.variants if v.id == variant_id), None)
                if not variant:
                    raise DomainException(
                        f"Variant {variant_id} not found for product {product.id}",
                        code="NOT_FOUND", status_code=404,
                    )
                unit_price = variant.price
                variant_name = variant.name

            s_id = attribution.get(product_id, {}).get("seller_id")
            s_name = seller_name_map.get(s_id, "Apana Enterprises") if s_id else "Apana Enterprises"
            listing_id = attribution.get(product_id, {}).get("listing_id")

            line_subtotal = unit_price * quantity
            subtotal += line_subtotal
            order_items.append(OrderItem(
                product_id=product.id,
                variant_id=variant_id,
                seller_id=s_id,
                seller_name=s_name,
                seller_listing_id=listing_id,
                quantity=quantity,
                unit_price=unit_price,
                subtotal=line_subtotal,
                tax=0,  # GST-inclusive pricing
                total=line_subtotal,
                product_name=product.name,
                variant_name=variant_name,
            ))

        # ---- Minimum order value for delivery -------------------------------
        min_order = int(store_cfg.get("min_order_paise") or 0)
        if min_order and subtotal < min_order:
            raise DomainException(
                f"Minimum order value for delivery is ₹{min_order / 100:.0f} — add "
                f"₹{(min_order - subtotal) / 100:.0f} more to check out.",
                code="MIN_ORDER_NOT_MET", status_code=409,
            )

        # ---- Shipping / COD rules ------------------------------------------
        free_threshold = store_cfg["free_shipping_threshold_paise"]
        flat_shipping = store_cfg["flat_shipping_paise"]
        shipping_total = 0 if (free_threshold and subtotal >= free_threshold) else (flat_shipping or 0)

        cod_fee = 0
        if data.payment_method == "COD":
            if not store_cfg["cod_enabled"]:
                raise DomainException(
                    "Cash on Delivery is currently unavailable",
                    code="COD_DISABLED", status_code=400,
                )
            cod_max = store_cfg["cod_max_order_paise"]
            if cod_max and subtotal > cod_max:
                raise DomainException(
                    f"Cash on Delivery is unavailable for orders above ₹{cod_max / 100:,.0f}",
                    code="COD_LIMIT", status_code=400,
                )
            cod_fee = store_cfg["cod_fee_paise"] or 0

        # ---- Create the order (flush allocates id + order number) -----------
        total = subtotal + shipping_total + cod_fee
        idempotency_key = data.idempotency_key or f"checkout_{uuid.uuid4().hex}"
        order_number = await self._generate_order_number()
        shipping_address = await self._resolve_checkout_address(data, current_user)

        checkout_email = (
            data.customer_email
            or (data.shipping_address.email if data.shipping_address else None)
            or None
        )
        from modules.users.profile_sync import sync_customer_profile_from_contact, is_synthetic_email
        await sync_customer_profile_from_contact(
            self.session,
            current_user,
            full_name=shipping_address.get("full_name"),
            email=str(checkout_email) if checkout_email else None,
            phone=shipping_address.get("phone"),
        )
        # Re-bind business_id in case tenant setting needs restoring, and record
        # the buyer's real email on the order shipping snapshot too.
        await self.session.execute(
            text("SELECT set_config('app.business_id', :bid, true)"),
            {"bid": str(business_id)},
        )
        effective_order_email = (
            str(checkout_email).strip().lower()
            if checkout_email
            else (current_user.email if not is_synthetic_email(current_user.email) else None)
        )
        if effective_order_email:
            shipping_address["email"] = effective_order_email

        order = Order(
            user_id=str(current_user.id),
            customer_id=None,
            business_id=business_id,
            # ONLINE orders await payment in PENDING; COD orders are accepted
            # immediately (stock reserved, committed at DELIVERED).
            status=OrderStatus.CONFIRMED if data.payment_method == "COD" else OrderStatus.PENDING,
            idempotency_key=idempotency_key,
            order_number=order_number,
            payment_method=data.payment_method,
            coupon_code=None,
            tracking_number=order_number,
            subtotal=subtotal,
            tax_total=0,  # GST-inclusive pricing
            shipping_total=shipping_total + cod_fee,
            discount_total=0,
            total=total,
            currency="INR",
            shipping_address=shipping_address,
            billing_address=None,
            notes=data.notes,
            items=order_items,
        )
        await self.repository.create(order)  # flush → order.id + items persisted in-tx

        # ---- Coupon redemption (atomic, inside this transaction) -------------
        discount_total = 0
        coupon_code = None
        if data.coupon_code:
            from modules.coupons.service import CouponService

            coupon_service = CouponService(self.session)
            coupon, discount_total = await coupon_service.redeem_for_order(
                code=data.coupon_code,
                user_id=str(current_user.id),
                cart_subtotal=subtotal,
                order_id=str(order.id),
            )
            coupon_code = coupon["code"]
            total = max(subtotal - discount_total + shipping_total + cod_fee, 0)
            order.coupon_code = coupon_code
            order.discount_total = discount_total
            order.total = total
            await self.repository.update(order)

        # ---- Reserve stock (atomic; raises OUT_OF_STOCK → full rollback) ----
        await self.inventory.reserve_for_order(order, order_items)

        # ---- Domain event for notifications ----------------------------------
        # For COD orders: notify immediately (order is confirmed at placement).
        # For ONLINE orders: do NOT notify here — the email fires only after
        # payment is captured in payments/service.py:_capture(). This prevents
        # sending "Order Confirmed" emails before the user has actually paid.
        if data.payment_method == "COD":
            self.session.add(OutboxEvent(
                tenant_id=business_id,
                type="order.created",
                payload={
                    "order_id": str(order.id),
                    "order_number": order_number,
                    "user_id": str(current_user.id),
                    "email": current_user.email,
                    "first_name": current_user.first_name,
                    "total": total,
                    "payment_method": data.payment_method,
                    "items": [
                        {"name": i.product_name, "qty": i.quantity, "unit_price": i.unit_price}
                        for i in order_items
                    ],
                    "shipping_address": shipping_address,
                },
            ))

        await self.session.commit()

        # ---- Clear the consumed cart ------------------------------------------
        if used_cart_id:
            try:
                await self.cart_repo.clear(used_cart_id)
                await self.session.commit()
            except Exception:  # cart cleanup must never fail checkout
                pass

        payment_required = data.payment_method == "ONLINE"
        fetched = await self.repository.get_by_id(order.id)
        return fetched or order, payment_required

    async def create_order(self, data: OrderCreate, current_user: User) -> Order:
        business_id = await self._get_current_business_id()

        # Check idempotency key if provided
        if data.idempotency_key:
            existing = await self.repository.get_by_idempotency_key(data.idempotency_key)
            if existing:
                return existing

        # Validate customer if provided
        if data.customer_id:
            customer = await self.customer_repo.get_by_id(data.customer_id)
            if not customer:
                raise DomainException(
                    f"Customer {data.customer_id} not found",
                    code="NOT_FOUND",
                    status_code=404
                )

        customer_id = data.customer_id
        if not customer_id and current_user:
            stmt = text("SELECT id FROM customers WHERE email = :email AND business_id = :bid")
            existing_cust = (await self.session.execute(stmt, {"email": current_user.email, "bid": business_id})).scalar()
            if existing_cust:
                customer_id = str(existing_cust)
            else:
                import uuid
                customer_id = str(uuid.uuid4())
                await self.session.execute(text("""
                    INSERT INTO customers (id, business_id, name, email, phone)
                    VALUES (:id, :bid, :name, :email, :phone)
                    ON CONFLICT (business_id, email) DO NOTHING
                """), {
                    "id": customer_id,
                    "bid": business_id,
                    "name": f"{current_user.first_name} {current_user.last_name}".strip(),
                    "email": current_user.email,
                    "phone": getattr(current_user, "phone", None) or getattr(data.address, "phone", None)
                })
        
        # Validate items and calculate totals
        total_amount = 0
        order_items = []

        # Resolve all fulfilments in one query before the item loop.
        attribution_map = await self._resolve_line_attribution([
            (it.product_id, it.variant_id, it.quantity, None) for it in data.items
        ])
        seller_names: Dict[str, str] = {}
        _sids = {v["seller_id"] for v in attribution_map.values() if v["seller_id"]}
        if _sids:
            for sid, bname in (await self.session.execute(
                text("SELECT id, business_name FROM sellers WHERE id = ANY(:sids)"),
                {"sids": list(_sids)},
            )).fetchall():
                if bname:
                    seller_names[str(sid)] = bname

        for item_req in data.items:
            product = await self.product_repo.get_by_id(item_req.product_id)
            if not product:
                raise DomainException(
                    f"Product {item_req.product_id} not found",
                    code="NOT_FOUND",
                    status_code=404
                )

            unit_price = product.price
            variant_name = None

            if item_req.variant_id:
                variant = next(
                    (v for v in product.variants if v.id == item_req.variant_id),
                    None
                )
                if not variant:
                    raise DomainException(
                        f"Variant {item_req.variant_id} not found for product {product.id}",
                        code="NOT_FOUND",
                        status_code=404
                    )
                unit_price = variant.price
                variant_name = variant.name

            subtotal = unit_price * item_req.quantity
            total_amount += subtotal

            # Attribute to the offer that fulfils this line, not the author.
            resolved = attribution_map.get(product.id, {})
            s_id = resolved.get("seller_id")
            listing_id = resolved.get("listing_id")
            s_name = seller_names.get(s_id, "Apana Enterprises") if s_id else "Apana Enterprises"

            order_item = OrderItem(
                product_id=product.id,
                variant_id=item_req.variant_id,
                seller_id=s_id,
                seller_name=s_name,
                seller_listing_id=listing_id,
                quantity=item_req.quantity,
                unit_price=unit_price,
                subtotal=subtotal,
                tax=0,
                total=subtotal,
                product_name=product.name,
                variant_name=variant_name
            )
            order_items.append(order_item)

        idempotency_key = data.idempotency_key or f"ord_{uuid.uuid4().hex}"
        order_number = await self._generate_order_number()

        order = Order(
            user_id=current_user.id,
            customer_id=customer_id,
            business_id=business_id,
            status=OrderStatus.PENDING,
            idempotency_key=idempotency_key,
            order_number=order_number,
            tracking_number=order_number,
            subtotal=total_amount,
            tax_total=0,
            shipping_total=0,
            discount_total=0,
            total=total_amount,
            currency="INR",
            shipping_address=data.shipping_address.model_dump() if data.shipping_address else {},
            billing_address=data.billing_address.model_dump() if data.billing_address else None,
            notes=data.notes,
            metadata_info=data.metadata_info,
            items=order_items
        )

        await self.repository.create(order)
        await self.session.commit()
        
        # Re-fetch order with items eager-loaded
        fetched = await self.repository.get_by_id(order.id)
        return fetched or order

    async def list_orders(
        self,
        status: Optional[OrderStatus] = None,
        customer_id: Optional[str] = None,
        user_id: Optional[str] = None,
        page: int = 1,
        page_size: int = 20
    ) -> PaginatedOrdersResponseV2:
        orders, total = await self.repository.list_orders(
            status=status,
            customer_id=customer_id,
            user_id=user_id,
            page=page,
            page_size=page_size
        )

        items_resp = await self.enrich_order_responses(orders)

        has_next = (page * page_size) < total
        has_prev = page > 1

        return PaginatedOrdersResponseV2(
            items=items_resp,
            total=total,
            page=page,
            page_size=page_size,
            has_next=has_next,
            has_prev=has_prev
        )

    async def enrich_order_responses(self, orders: Sequence[Order]) -> list[OrderResponseV2]:
        """Populate payment metadata and live refund tracking snapshot onto OrderResponseV2."""
        if not orders:
            return []

        order_ids = [str(o.id) for o in orders]
        pmt_res = await self.session.execute(
            text(
                "SELECT id, order_id, status, metadata_info->>'txnid' AS txnid, "
                "provider_payment_id, provider, metadata_info->'refund' AS refund_meta "
                "FROM payments WHERE order_id = ANY(:ids) "
                "ORDER BY CASE WHEN status = 'REFUNDED' THEN 0 WHEN status = 'SUCCESS' THEN 1 ELSE 2 END, "
                "created_at DESC"
            ),
            {"ids": order_ids},
        )
        payment_map: dict[str, dict[str, Any]] = {}
        missing_refund_pids: list[str] = []
        for row in pmt_res.mappings():
            oid = str(row["order_id"])
            if oid not in payment_map:
                refund_meta = row["refund_meta"] if isinstance(row["refund_meta"], dict) else None
                payment_map[oid] = {
                    "payment_id": str(row["id"]),
                    "status": row["status"],
                    "txnid": row["txnid"],
                    "provider_id": row["provider_payment_id"],
                    "provider": row["provider"],
                    "refund_meta": refund_meta,
                }
                if refund_meta is None and str(row["status"] or "").upper() == "REFUNDED":
                    missing_refund_pids.append(str(row["id"]))

        fallback_events: dict[str, dict[str, Any]] = {}
        if missing_refund_pids:
            ev_res = await self.session.execute(
                text(
                    "SELECT payment_id, payload, created_at FROM payment_events "
                    "WHERE payment_id = ANY(:pids) AND event_type = 'payment_refunded' "
                    "ORDER BY created_at DESC"
                ),
                {"pids": missing_refund_pids},
            )
            for ev in ev_res.mappings():
                pid = str(ev["payment_id"])
                if pid not in fallback_events and isinstance(ev["payload"], dict):
                    fallback_events[pid] = {
                        "payload": ev["payload"],
                        "created_at": ev["created_at"].isoformat() if ev["created_at"] else None,
                    }

        items_resp: list[OrderResponseV2] = []
        for o in orders:
            resp = OrderResponseV2.model_validate(o)
            pinfo = payment_map.get(str(o.id))
            if pinfo:
                resp.payment_txnid = pinfo["txnid"]
                resp.payment_provider_id = pinfo["provider_id"]
                resp.payment_provider = (pinfo["provider"] or "").lower() or None
                refund_meta = pinfo["refund_meta"]
                if not refund_meta and pinfo["payment_id"] in fallback_events:
                    ev = fallback_events[pinfo["payment_id"]]
                    pl = ev["payload"]
                    refund_meta = {
                        "refund_id": pl.get("provider_refund_id"),
                        "refund_status": "PENDING",
                        "status_description": "In Progress",
                        "refund_note": pl.get("reason"),
                        "refund_amount": pl.get("refund_amount"),
                        "created_at": ev["created_at"],
                        "provider": resp.payment_provider,
                    }
                if isinstance(refund_meta, dict) and refund_meta.get("refund_status"):
                    try:
                        resp.refund_details = RefundStatusInfo.model_validate(refund_meta)
                    except Exception:
                        pass
            items_resp.append(resp)
        return items_resp

    async def _maybe_sync_refund_status(self, order: Order) -> None:
        """Refresh live Cashfree refund details (throttled via Redis) on refunded orders."""
        if order.status != OrderStatus.REFUNDED:
            return
        try:
            from modules.payments.service import PaymentService
            await PaymentService(self.session).sync_order_refund_status(
                str(order.id), throttled=True, emit_notification=True
            )
        except Exception:
            pass

    async def get_order(self, order_id: str) -> Order:
        order = await self.repository.get_by_id(order_id)
        if not order:
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)
        return order

    async def update_order_status(
        self,
        order_id: str,
        status_update: OrderStatusUpdate,
        actor=None,
    ) -> Order:
        """Staff order-state machine with commerce side effects:
        SHIPPED → timestamp + tracking + email; DELIVERED → COD stock commit +
        email; CANCELLED → reservation release / restock + email."""
        order = await self.get_order(order_id)
        target_status = status_update.status
        status_before = order.status.value if hasattr(order.status, "value") else str(order.status)

        # Guard: never confirm an ONLINE order that has no captured payment —
        # otherwise staff can ship goods for an unpaid/failed checkout.
        if target_status == OrderStatus.CONFIRMED and (order.payment_method or "").upper() == "ONLINE":
            pay = (await self.session.execute(text(
                "SELECT status FROM payments WHERE order_id = :oid "
                "AND status = 'SUCCESS' LIMIT 1"
            ), {"oid": order.id})).first()
            if not pay:
                raise DomainException(
                    "Cannot confirm: no successful payment for this online order.",
                    code="PAYMENT_NOT_CAPTURED", status_code=409,
                )

        if target_status != order.status:
            allowed = VALID_TRANSITIONS.get(order.status, set())
            if target_status not in allowed:
                raise DomainException(
                    f"Cannot transition order from {order.status.value} to {target_status.value}",
                    code="INVALID_STATE_TRANSITION",
                    status_code=400
                )
            order.status = target_status

        if status_update.reason:
            meta = dict(order.metadata_info or {})
            meta["status_reason"] = status_update.reason
            meta["status_updated_at"] = datetime.now(timezone.utc).isoformat()
            order.metadata_info = meta

        event_type = None
        if target_status == OrderStatus.PACKED:
            event_type = "order.packed"
        elif target_status == OrderStatus.SHIPPED:
            order.shipped_at = order.shipped_at or datetime.now(timezone.utc)
            if status_update.tracking_number:
                order.tracking_number = status_update.tracking_number
            if status_update.tracking_url:
                order.tracking_url = status_update.tracking_url
            event_type = "order.shipped"
        elif target_status == OrderStatus.OUT_FOR_DELIVERY:
            # Generate Open-Box Delivery verification OTP if not already present
            if not getattr(order, "delivery_otp", None):
                import secrets
                order.delivery_otp = f"{secrets.randbelow(900000) + 100000}"
                meta = dict(order.metadata_info or {})
                meta["delivery_otp"] = order.delivery_otp
                meta["is_open_box"] = True
                order.metadata_info = meta
            event_type = "order.out_for_delivery"
        elif target_status == OrderStatus.DELIVERED:
            order.delivered_at = order.delivered_at or datetime.now(timezone.utc)
            if not getattr(order, "invoice_number", None):
                from modules.orders.invoice import generate_invoice_number
                order.invoice_number = generate_invoice_number(order.order_number or str(order.id)[:8])
                order.invoice_generated_at = datetime.now(timezone.utc)
            # COD orders commit stock on delivery
            if order.payment_method == "COD" and not order.stock_committed:
                await self.inventory.commit_for_order(order)
            event_type = "order.delivered"
        elif target_status == OrderStatus.CANCELLED:
            if order.stock_committed:
                await self.inventory.restock_for_order(order)
            else:
                await self.inventory.release_for_order(order)
            event_type = "order.cancelled"
        elif target_status == OrderStatus.REFUNDED and order.stock_committed:
            await self.inventory.restock_for_order(order)

        if event_type:
            self.session.add(OutboxEvent(
                tenant_id=order.business_id,
                type=event_type,
                payload={
                    "order_id": str(order.id),
                    "order_number": order.order_number,
                    "user_id": str(order.user_id),
                    "tracking_number": order.tracking_number,
                    "tracking_url": order.tracking_url,
                    "delivery_otp": getattr(order, "delivery_otp", None),
                    "is_open_box": getattr(order, "is_open_box", True),
                },
            ))

        await self.repository.update(order)
        try:
            from modules.audit.models import ActorType
            from modules.audit.service import Actor, AuditService

            await AuditService(self.session).record(
                actor=actor or Actor(
                    type=ActorType.STAFF.value, name="order-admin",
                    business_id=order.business_id,
                ),
                action="order.status_changed",
                entity_type="order",
                entity_id=str(order.id),
                entity_label=order.order_number,
                before={"status": status_before},
                after={
                    "status": order.status.value if hasattr(order.status, "value") else str(order.status),
                    "tracking_number": order.tracking_number,
                    "invoice_number": getattr(order, "invoice_number", None),
                },
                metadata={
                    "reason": status_update.reason,
                    "payment_method": order.payment_method,
                    "total": str(order.total) if order.total is not None else None,
                    "delivery_otp_issued": bool(getattr(order, "delivery_otp", None)),
                },
            )
        except Exception:
            logger.exception("audit write failed for order status change %s", order_id)
        await self.session.commit()
        return await self.get_order(order_id)

    async def update_order_notes(self, order_id: str, notes: Optional[str]) -> Order:
        order = await self.get_order(order_id)
        order.notes = notes
        await self.repository.update(order)
        await self.session.commit()
        return order

    async def get_order_for_user(self, order_id: str, user: User, is_staff: bool) -> Order:
        """Ownership-checked fetch: customers see only their own orders."""
        order = await self.repository.get_by_id(order_id)
        if not order:
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)
        if not is_staff and str(order.user_id) != str(user.id):
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)
        await self.apply_payment_window(order)
        await self._maybe_sync_refund_status(order)
        return order

    async def get_order_by_number(self, order_number: str, user: Optional[User] = None, is_staff: bool = False) -> Order:
        res = await self.session.execute(
            select(Order).where(
                Order.order_number == order_number, Order.deleted_at.is_(None)
            )
        )
        order = res.scalar_one_or_none()
        if not order:
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)
        if user and not is_staff and str(order.user_id) != str(user.id):
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)
        fetched = await self.repository.get_by_id(order.id)
        order = fetched or order
        await self.apply_payment_window(order)
        await self._maybe_sync_refund_status(order)
        return order

    async def get_order_carrier_tracking(self, order_id: str, user: Optional[User] = None, is_staff: bool = False) -> dict:
        """Fetch live courier scans and tracking milestones from Delhivery."""
        order = await self.get_order(order_id)
        if user and not is_staff and str(order.user_id) != str(user.id):
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)

        awb = order.tracking_number
        if not awb:
            return {
                "order_id": str(order.id),
                "order_number": order.order_number,
                "status": order.status.value,
                "tracking_number": None,
                "tracking_url": None,
                "carrier": "Delhivery Express",
                "carrier_status": "Awaiting shipment manifestation",
                "scans": [],
            }

        from modules.orders.delhivery import track_delhivery_package
        tracking_info = await track_delhivery_package(awb)
        return {
            "order_id": str(order.id),
            "order_number": order.order_number,
            "status": order.status.value,
            "tracking_number": awb,
            "tracking_url": order.tracking_url or f"https://www.delhivery.com/track/package/{awb}",
            "carrier": "Delhivery Express",
            **tracking_info,
        }

    async def cancel_order_by_number(self, order_number: str, user: User, reason: str = "") -> Order:
        """Customer-initiated cancellation via the support assistant:
        ownership-checked, same state machine as the UI cancel endpoint."""
        from modules.orders.schemas import OrderStatusUpdate
        order = await self.get_order_by_number(order_number, user, is_staff=False)
        if order.status in (OrderStatus.OUT_FOR_DELIVERY, OrderStatus.DELIVERED,
                            OrderStatus.CANCELLED, OrderStatus.REFUNDED):
            raise DomainException(
                f"Cannot cancel order in {order.status.value} state",
                code="INVALID_TRANSITION", status_code=400,
            )
        return await self.update_order_status(
            order.id, OrderStatusUpdate(status=OrderStatus.CANCELLED, reason=reason or None)
        )

    async def delete_order(self, order_id: str) -> None:
        order = await self.get_order(order_id)
        order.deleted_at = datetime.now(timezone.utc)
        if order.status not in (OrderStatus.CANCELLED, OrderStatus.REFUNDED):
            order.status = OrderStatus.CANCELLED
            if order.stock_committed:
                await self.inventory.restock_for_order(order)
            else:
                await self.inventory.release_for_order(order)
        await self.repository.update(order)
        await self.session.commit()

    async def create_delhivery_shipment(
        self,
        order_id: str,
        pickup_location: Optional[dict] = None,
        seller_name: Optional[str] = None,
    ) -> Order:
        """Manifest shipment via Delhivery B2C Express API and advance order status to SHIPPED.

        Uses the order's JSON shipping address, store or seller pickup warehouse,
        updates tracking AWB, writes outbox event for notifications, and sends
        a confirmation email with live tracking link.
        """
        from core.exceptions import DomainException
        from core.store import get_store_settings
        from modules.orders.delhivery import create_delhivery_order
        from modules.orders.models import OrderStatus
        from modules.orders.schemas import OrderStatusUpdate

        order = await self.get_order(order_id)
        if not order:
            raise DomainException("Order not found", code="NOT_FOUND", status_code=404)

        allowed_ship_statuses = {OrderStatus.CONFIRMED, OrderStatus.PROCESSING, OrderStatus.PACKED}
        if order.status not in allowed_ship_statuses:
            raise DomainException(
                f"Order must be CONFIRMED, PROCESSING, or PACKED to ship via Delhivery, currently {order.status.value}",
                code="INVALID_STATUS",
                status_code=400,
            )

        # Shipping address from Order JSON
        addr = order.shipping_address
        if not addr or not isinstance(addr, dict):
            raise DomainException("Order is missing shipping address details", code="NO_ADDRESS", status_code=400)

        pincode = addr.get("pincode") or addr.get("postal_code") or addr.get("pin")
        if not pincode:
            raise DomainException("Shipping address is missing pincode", code="NO_PINCODE", status_code=400)

        # Resolve store default pickup location
        store_settings = await get_store_settings(self.session)
        default_pickup = store_settings.get("pickup_location") or {}
        effective_pickup = {**default_pickup, **(pickup_location or {})}

        # Call Delhivery Manifestation API
        try:
            awb = await create_delhivery_order(
                order=order,
                address=addr,
                pickup_location=effective_pickup,
                seller_name=seller_name,
            )
        except Exception as e:
            raise DomainException(
                f"Delhivery shipment manifestation failed: {str(e)}",
                code="SHIPPING_FAILED",
                status_code=500,
            )

        # Update order status to SHIPPED via the standard state machine
        tracking_url = f"https://www.delhivery.com/track/package/{awb}"
        status_update = OrderStatusUpdate(
            status=OrderStatus.SHIPPED,
            tracking_number=awb,
            tracking_url=tracking_url,
            reason=f"Shipped via Delhivery Express (AWB: {awb})",
        )
        updated_order = await self.update_order_status(order_id, status_update)

        # Transactional email notification (best-effort)
        try:
            from modules.users.models import User
            user_res = await self.session.execute(select(User).where(User.id == order.user_id))
            user = user_res.scalar_one_or_none()
            if user and user.email:
                from modules.notifications.providers import get_email_provider
                from modules.notifications.aliases import ALIAS_TRANSACTIONAL, REPLY_TO_SUPPORT
                from modules.notifications.templates import order_shipped
                from core.config import settings as core_settings
                provider = get_email_provider()
                order_num = order.order_number or str(order.id)[:8]
                subject, html = order_shipped(
                    {
                        "order_number": order_num,
                        "tracking_number": awb,
                        "tracking_url": tracking_url,
                    },
                    str(core_settings.storefront_url),
                )
                await provider.send_email(
                    to_email=user.email,
                    subject=subject,
                    html=html,
                    from_address=ALIAS_TRANSACTIONAL,
                    reply_to=REPLY_TO_SUPPORT,
                )
        except Exception as ex:
            import logging
            logging.getLogger(__name__).warning("Failed to send shipment notification for order %s: %s", order.id, ex)

        return updated_order

    async def verify_delivery_otp(self, order_id: str, otp: str) -> Order:
        """Verify 6-digit customer OTP during physical walk-in store pickup or doorstep handover."""
        order = await self.get_order(order_id)
        if order.status == OrderStatus.DELIVERED:
            return order

        clean_otp = str(otp).strip()
        expected_otp = (getattr(order, "delivery_otp", None) or "").strip()

        if not expected_otp or clean_otp != expected_otp:
            raise DomainException(
                "Invalid delivery OTP. Please verify the 6-digit code with the customer.",
                code="INVALID_OTP",
                status_code=400,
            )

        order.delivery_verified_at = datetime.now(timezone.utc)
        status_update = OrderStatusUpdate(
            status=OrderStatus.DELIVERED,
            reason="Verified via Customer Delivery OTP (Store Handover / Open-Box Delivery)"
        )
        return await self.update_order_status(order_id, status_update)

    async def update_fulfillment_details(
        self,
        order_id: str,
        data: Any = None,
        manual_invoice_url: Optional[str] = None,
        item_serials: Optional[Dict[str, List[str]]] = None,
        item_imeis: Optional[Dict[str, List[str]]] = None,
    ) -> Order:
        """Add manual invoice URL, IMEI/serial numbers, or custom fulfillment type."""
        order = await self.get_order(order_id)
        if data is not None:
            if isinstance(data, dict):
                if data.get("fulfillment_type"):
                    order.fulfillment_type = data["fulfillment_type"]
                if data.get("tracking_number"):
                    order.tracking_number = data["tracking_number"]
                if data.get("tracking_url"):
                    order.tracking_url = data["tracking_url"]
                manual_invoice_url = manual_invoice_url or data.get("manual_invoice_url")
                item_serials = item_serials or data.get("item_serials")
                item_imeis = item_imeis or data.get("item_imeis")
            else:
                if getattr(data, "fulfillment_type", None):
                    order.fulfillment_type = data.fulfillment_type
                if getattr(data, "tracking_number", None):
                    order.tracking_number = data.tracking_number
                if getattr(data, "tracking_url", None):
                    order.tracking_url = data.tracking_url
                manual_invoice_url = manual_invoice_url or getattr(data, "manual_invoice_url", None)
                item_serials = item_serials or getattr(data, "item_serials", None)
                item_imeis = item_imeis or getattr(data, "item_imeis", None)

        if manual_invoice_url:
            order.manual_invoice_url = manual_invoice_url

        if item_serials and isinstance(item_serials, dict):
            for item in order.items:
                if str(item.id) in item_serials:
                    item.serial_numbers = item_serials[str(item.id)]

        if item_imeis and isinstance(item_imeis, dict):
            for item in order.items:
                if str(item.id) in item_imeis:
                    item.imei_numbers = item_imeis[str(item.id)]

        await self.repository.update(order)
        await self.session.commit()
        return await self.get_order(order_id)

    async def get_order_invoice_html(
        self,
        order_id: str,
        user: Optional[Any] = None,
        is_staff: bool = False,
        user_id: Optional[str] = None,
        seller_id: Optional[str] = None,
    ) -> str:
        """Render downloadable/printable Tax Invoice HTML for delivered orders."""
        order = await self.get_order(order_id)
        effective_uid = user_id or (str(user.id) if user and hasattr(user, "id") else None)

        has_access = False
        if is_staff:
            has_access = True
        elif seller_id:
            seller_match = any(
                str(getattr(item, "seller_id", "")) == str(seller_id)
                for item in order.items
            )
            if not seller_match:
                # Legacy rows can carry a NULL order_items.seller_id; ownership
                # is then derived from the product. Mirror the RLS helper so the
                # check does not depend on the backfill having caught every row.
                seller_match = bool((await self.session.execute(text(
                    """
                    SELECT 1
                    FROM order_items oi
                    LEFT JOIN products p ON p.id = oi.product_id
                    WHERE oi.order_id = :oid
                      AND (
                            oi.seller_id::text = :sid
                         OR (oi.seller_id IS NULL AND p.seller_id::text = :sid)
                      )
                    LIMIT 1
                    """
                ), {"oid": order_id, "sid": str(seller_id)})).first())
            if seller_match:
                has_access = True
        elif effective_uid and str(order.user_id) == str(effective_uid):
            has_access = True
        elif order.status == OrderStatus.DELIVERED:
            # Delivered orders: viewable by anyone possessing the direct invoice link
            has_access = True

        if not has_access:
            raise DomainException("Access denied to this invoice", code="FORBIDDEN", status_code=403)

        if not is_staff and not seller_id and order.status != OrderStatus.DELIVERED:
            raise DomainException(
                "Invoice is available once the order is delivered",
                code="ORDER_NOT_DELIVERED",
                status_code=400,
            )

        # Get seller details if available. A seller downloading an invoice must
        # see the seller who actually fulfilled the line, not their own details:
        # `seller_id` here is the *caller*, used only for the access check.
        seller_dict = None
        target_sid = None
        if order.items:
            target_sid = next(
                (
                    getattr(item, "seller_id", None)
                    for item in order.items
                    if getattr(item, "seller_id", None)
                ),
                None,
            )
        if not target_sid:
            # Legacy rows carry a NULL order_items.seller_id; fall back to the
            # catalog author so the invoice is still issued by a real seller.
            target_sid = (await self.session.execute(text(
                """
                SELECT p.seller_id
                FROM order_items oi
                JOIN products p ON p.id = oi.product_id
                WHERE oi.order_id = :oid AND p.seller_id IS NOT NULL
                LIMIT 1
                """
            ), {"oid": order_id})).scalar()
        if target_sid:
            from modules.sellers.models import Seller
            seller_row = (await self.session.execute(
                select(Seller).where(Seller.id == target_sid)
            )).scalar_one_or_none()
            if seller_row:
                seller_dict = {
                    "business_name": seller_row.business_name,
                    "address": seller_row.address,
                    "address_line2": seller_row.address_line2,
                    "city": seller_row.city,
                    "state": seller_row.state,
                    "pincode": seller_row.pincode,
                    "gstin": seller_row.gstin,
                    "email": seller_row.email,
                    "phone": seller_row.phone,
                }

        from modules.orders.invoice import build_tax_invoice_data, render_invoice_html

        # The invoice shows a real payment reference, so pull the SUCCESS
        # payment (if any) rather than rendering "—" for prepaid orders.
        payment_row = (await self.session.execute(text(
            """
            SELECT provider_payment_id, provider::text AS provider, amount
            FROM payments
            WHERE order_id = :oid AND status::text = 'SUCCESS'
            ORDER BY created_at DESC
            LIMIT 1
            """
        ), {"oid": order_id})).mappings().first()

        invoice_data = build_tax_invoice_data(
            order, seller_dict, dict(payment_row) if payment_row else None
        )
        return render_invoice_html(invoice_data)
