from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, EmailStr, Field

from modules.orders.models import OrderStatus


class Address(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    street: str = Field(..., min_length=5, max_length=255)
    city: str = Field(..., min_length=2, max_length=100)
    state: str = Field(..., min_length=2, max_length=100)
    postal_code: str = Field(..., min_length=3, max_length=20)
    country: str = Field(..., min_length=2, max_length=2)
    phone: Optional[str] = Field(None, max_length=20)


class OrderItemCreate(BaseModel):
    product_id: str = Field(..., min_length=36, max_length=36)
    variant_id: Optional[str] = Field(None, min_length=36, max_length=36)
    quantity: int = Field(..., gt=0)


class OrderCreate(BaseModel):
    customer_id: Optional[str] = Field(None, min_length=36, max_length=36)
    idempotency_key: Optional[str] = Field(None, max_length=255)
    shipping_address: Optional[Address] = None
    billing_address: Optional[Address] = None
    items: List[OrderItemCreate] = Field(..., min_length=1)
    notes: Optional[str] = Field(None, max_length=1000)
    metadata_info: Optional[dict[str, Any]] = None


class OrderItemResponse(BaseModel):
    id: str
    product_id: str
    variant_id: Optional[str] = None
    seller_id: Optional[str] = None
    seller_name: Optional[str] = None
    quantity: int
    unit_price: int
    subtotal: int
    tax: int
    total: int
    product_name: str
    variant_name: Optional[str] = None
    serial_numbers: Optional[List[str]] = None
    imei_numbers: Optional[List[str]] = None
    hsn_code: Optional[str] = "8517"
    created_at: datetime

    class Config:
        from_attributes = True


class OrderResponse(BaseModel):
    id: str
    user_id: str
    customer_id: Optional[str] = None
    business_id: str
    status: OrderStatus
    idempotency_key: str
    subtotal: int
    tax_total: int
    shipping_total: int
    discount_total: int
    total: int
    currency: str
    shipping_address: dict
    billing_address: Optional[dict] = None
    notes: Optional[str] = None
    metadata_info: Optional[dict] = None
    created_at: datetime
    updated_at: datetime
    items: List[OrderItemResponse]

    class Config:
        from_attributes = True


class OrderNotesUpdate(BaseModel):
    notes: Optional[str] = Field(None, max_length=2000)

class OrderStatusUpdate(BaseModel):
    status: OrderStatus
    reason: Optional[str] = Field(None, max_length=500)
    tracking_number: Optional[str] = Field(None, max_length=120)
    tracking_url: Optional[str] = Field(None, max_length=500)


class PaginatedOrdersResponse(BaseModel):
    items: List[OrderResponse]
    total: int
    page: int
    page_size: int
    has_next: bool
    has_prev: bool


# --------------------------------------------------------------------------
# Checkout (v0.2)
# --------------------------------------------------------------------------

class CheckoutAddress(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    phone: str = Field(..., pattern=r"^[0-9]{10}$", description="10-digit Indian mobile")
    email: Optional[EmailStr] = None
    line1: str = Field(..., min_length=5, max_length=255)
    line2: Optional[str] = Field(None, max_length=255)
    city: str = Field(..., min_length=2, max_length=120)
    state: str = Field(..., min_length=2, max_length=120)
    pincode: str = Field(..., pattern=r"^[1-9][0-9]{5}$", description="6-digit Indian PIN")
    country: str = Field("IN", min_length=2, max_length=2)


class CheckoutItem(BaseModel):
    product_id: str = Field(..., min_length=36, max_length=36)
    variant_id: Optional[str] = Field(None, min_length=36, max_length=36)
    quantity: int = Field(..., gt=0, le=99)
    # Optional: the seller offer the buyer picked. When omitted, checkout
    # attributes the line to the cheapest active offer that has stock, so a
    # shared-catalog product routes to a seller who can actually fulfil it.
    seller_listing_id: Optional[str] = Field(None, min_length=36, max_length=36)


class CheckoutRequest(BaseModel):
    """Server-authoritative checkout: the backend resolves items from the
    user's cart (or explicit items), recomputes every price, applies the
    coupon atomically, reserves stock, and creates the order."""
    items: Optional[List[CheckoutItem]] = Field(
        default=None,
        description="Explicit items; when omitted the user's active server cart is used",
    )
    address_id: Optional[str] = Field(None, min_length=36, max_length=36)
    shipping_address: Optional[CheckoutAddress] = None
    customer_email: Optional[EmailStr] = None
    coupon_code: Optional[str] = Field(None, max_length=50)
    payment_method: str = Field(..., pattern="^(COD|ONLINE)$")
    notes: Optional[str] = Field(None, max_length=1000)
    idempotency_key: Optional[str] = Field(None, max_length=255)


class OrderResponseV2(OrderResponse):
    order_number: Optional[str] = None
    payment_method: Optional[str] = None
    coupon_code: Optional[str] = None
    tracking_number: Optional[str] = None
    tracking_url: Optional[str] = None
    shipped_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    payment_status: Optional[str] = None
    carrier_status: Optional[dict] = None
    # Open-Box Delivery verification OTP & policy fields
    delivery_otp: Optional[str] = None
    is_open_box: bool = True
    delivery_verified_at: Optional[datetime] = None
    # Payment transaction details (populated from payments table join)
    payment_txnid: Optional[str] = None       # EaseBuzz txnid or provider reference
    payment_provider_id: Optional[str] = None  # Provider payment ID (easepayid etc.)
    payment_provider: Optional[str] = None    # Gateway used: "cashfree" | "easebuzz"
    # Primary seller details
    seller_name: Optional[str] = None
    seller_id: Optional[str] = None
    # Tax Invoicing & Fulfillment
    invoice_number: Optional[str] = None
    invoice_generated_at: Optional[datetime] = None
    manual_invoice_url: Optional[str] = None
    fulfillment_type: Optional[str] = "STANDARD"
    refund_details: Optional["RefundStatusInfo"] = None


class RefundStatusInfo(BaseModel):
    refund_id: Optional[str] = None
    cf_refund_id: Optional[str] = None
    refund_status: str
    status_description: Optional[str] = None
    refund_arn: Optional[str] = None
    refund_mode: Optional[str] = None
    refund_speed: Optional[str] = None
    refund_note: Optional[str] = None
    refund_amount: Optional[int] = None
    created_at: Optional[str] = None
    processed_at: Optional[str] = None
    estimated_by: Optional[str] = None
    provider: Optional[str] = None
    last_synced_at: Optional[str] = None


class VerifyDeliveryOtpRequest(BaseModel):
    otp: str = Field(..., min_length=4, max_length=10)


class OrderFulfillUpdate(BaseModel):
    fulfillment_type: str = "STORE_PICKUP"  # STORE_PICKUP | MANUAL_COURIER
    tracking_number: Optional[str] = None
    tracking_url: Optional[str] = None
    manual_invoice_url: Optional[str] = None
    item_serials: Optional[Dict[str, List[str]]] = None  # item_id -> ["SN1", "SN2"]
    item_imeis: Optional[Dict[str, List[str]]] = None    # item_id -> ["IMEI1", "IMEI2"]


class PickupLocationInput(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=100)
    add: Optional[str] = Field(None, min_length=5, max_length=255)
    city: Optional[str] = Field(None, min_length=2, max_length=100)
    state: Optional[str] = Field(None, min_length=2, max_length=100)
    pin_code: Optional[str] = Field(None, pattern=r"^[1-9][0-9]{5}$")
    country: Optional[str] = Field(None, max_length=50)
    phone: Optional[str] = Field(None, pattern=r"^[0-9]{10}$")


class ShipDelhiveryRequest(BaseModel):
    pickup_location: Optional[PickupLocationInput] = None
    seller_name: Optional[str] = None


class CheckoutResponse(BaseModel):
    order: OrderResponseV2
    payment_required: bool
    payment_id: Optional[str] = None


class PaginatedOrdersResponseV2(BaseModel):
    items: List[OrderResponseV2]
    total: int
    page: int
    page_size: int
    has_next: bool
    has_prev: bool
