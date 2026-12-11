from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator


class DashboardStats(BaseModel):
    """Real operational numbers for the admin dashboard."""
    today_orders: int
    today_revenue_paise: int
    pending_orders: int
    processing_orders: int
    low_stock_count: int
    out_of_stock_count: int
    pending_payments: int
    total_customers: int
    active_offers: int
    revenue_14d: List[dict] = []       # [{date, revenue_paise, orders}]
    recent_orders: List[dict] = []
    top_products_30d: List[dict] = []  # [{product_id, name, qty, revenue_paise}]


class AdminUser(BaseModel):
    id: str
    email: str
    first_name: str
    last_name: str
    is_active: bool
    suspended: bool = False
    suspension_reason: Optional[str] = None
    roles: List[str] = []
    created_at: datetime


class AdminUserList(BaseModel):
    items: List[AdminUser]
    total: int
    page: int
    page_size: int


class PickupLocationSchema(BaseModel):
    name: str = Field("ELEKTRIX", min_length=2, max_length=100)
    add: str = Field(..., min_length=5, max_length=255)
    city: str = Field(..., min_length=2, max_length=100)
    state: str = Field(..., min_length=2, max_length=100)
    pin_code: str = Field(..., pattern=r"^[1-9][0-9]{5}$")
    country: str = Field("India", max_length=50)
    phone: str = Field(..., pattern=r"^[0-9]{10}$")


class StoreSettingsUpdate(BaseModel):
    cod_enabled: Optional[bool] = None
    cod_fee_paise: Optional[int] = None
    cod_max_order_paise: Optional[int] = None
    free_shipping_threshold_paise: Optional[int] = None
    flat_shipping_paise: Optional[int] = None
    min_order_paise: Optional[int] = None
    pickup_location: Optional[PickupLocationSchema] = None
    banner_title: Optional[str] = None
    banner_subtitle: Optional[str] = None
    banner_image_url: Optional[str] = None
    banner_link: Optional[str] = None
    banner_active: Optional[bool] = None
    # Optional ISO dates (YYYY-MM-DD) — the storefront hides the banner
    # outside this window so seasonal promos self-expire.
    banner_starts_at: Optional[str] = None
    banner_ends_at: Optional[str] = None
    announcement: Optional[str] = None
    hero_slides: Optional[List[dict]] = None
    promo_tiles: Optional[List[dict]] = None
    # Per-category landing-page overrides: { "<category_slug>": {hero_image,
    # hero_title, hero_subtitle, brand_section_title, price_section_title,
    # price_buckets: [{label, min_price, max_price}],
    # featured_product_ids: [..], seo_title, seo_description} }
    category_pages: Optional[dict] = None
    # Admin-chosen default payment gateway customers pay through:
    # "cashfree" | "easebuzz" | None (None -> env PAYMENT_PROVIDER default).
    default_gateway: Optional[str] = None
    # Per-category payment gateway overrides: { "<category_slug>": "cashfree" | "easebuzz" }
    category_gateways: Optional[Dict[str, Optional[str]]] = None

    @field_validator("default_gateway")
    @classmethod
    def _validate_default_gateway(cls, v: Optional[str]) -> Optional[str]:
        if v in (None, ""):
            return None
        v = v.strip().lower()
        if v not in ("cashfree", "easebuzz"):
            raise ValueError("default_gateway must be 'cashfree', 'easebuzz' or null")
        return v

    @field_validator("category_gateways")
    @classmethod
    def _validate_category_gateways(
        cls, v: Optional[Dict[str, Optional[str]]]
    ) -> Optional[Dict[str, str]]:
        if v is None:
            return None
        cleaned: Dict[str, str] = {}
        for raw_slug, raw_gw in v.items():
            slug = str(raw_slug or "").strip().lower()
            if not slug:
                continue
            if raw_gw in (None, "", "default"):
                continue
            gw = str(raw_gw).strip().lower()
            if gw not in ("cashfree", "easebuzz"):
                raise ValueError(
                    f"category_gateways['{slug}'] must be 'cashfree', 'easebuzz' or null"
                )
            cleaned[slug] = gw
        return cleaned


class StoreSettingsResponse(BaseModel):
    cod_enabled: bool
    cod_fee_paise: int
    cod_max_order_paise: int
    free_shipping_threshold_paise: int
    flat_shipping_paise: int
    min_order_paise: int = 0
    banner: Optional[dict] = None
    announcement: Optional[str] = None
    hero_slides: Optional[List[dict]] = None
    promo_tiles: Optional[List[dict]] = None
    category_pages: Optional[dict] = None
    default_gateway: Optional[str] = None
    category_gateways: Optional[Dict[str, str]] = None
    pickup_location: Optional[dict] = None

class AdminInviteRequest(BaseModel):
    email: str
    first_name: str
    last_name: str
    password: str


class AdminCustomerUpdate(BaseModel):
    """Admin full customer edit: updates `users` + synced CRM `customers` row."""
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    first_name: Optional[str] = Field(None, max_length=100)
    last_name: Optional[str] = Field(None, max_length=100)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(None, max_length=20)
    password: Optional[str] = Field(None, min_length=8, max_length=128)
    address: Optional[str] = Field(None, max_length=1000)
    notes: Optional[str] = Field(None, max_length=2000)
    is_active: Optional[bool] = None
