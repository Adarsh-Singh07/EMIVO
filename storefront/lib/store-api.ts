/**
 * ELEKTRIX v0.2 storefront API client.
 *
 * Typed wrapper over the /store, /carts, /orders/checkout, /payments,
 * /wishlist, /addresses, /coupons, /notifications and /newsletter endpoints
 * documented in docs/API_V02_CONTRACT.md.
 *
 * - Auth + refresh-token rotation are handled by lib/api-client.ts `fetchApi`.
 * - Guest carts send `X-Cart-Session: <uuid>` (see getCartSessionId()).
 * - ALL monetary values are integer paise. Format with lib/format.ts `inr()`.
 */

import { fetchApi, getAccessToken } from "./api-client";

/* ------------------------------------------------------------------ */
/* Types (contract-shaped)                                             */
/* ------------------------------------------------------------------ */

export interface StoreStock {
  on_hand: number;
  reserved: number;
  available: number;
  in_stock: boolean;
}

export interface StoreSpec {
  name: string;
  value: string;
}

export interface StoreVariant {
  id: string;
  name: string;
  sku?: string;
  price: number; // paise
}

export interface StoreSellerOffer {
  id: string; // seller_listing_id
  seller_id: string;
  seller_name: string;
  price: number; // paise
  mrp?: number;
  discount_percent: number;
  stock: number;
  in_stock: boolean;
  condition: string;
  estimated_delivery_days: number;
  rating: number;
  rating_count: number;
  city?: string;
  pincode?: string;
}

export interface StoreProduct {
  id: string;
  name: string;
  slug: string;
  description?: string;
  brand?: string;
  sku?: string;
  category_id?: string;
  category_name?: string;
  category_slug?: string;
  price: number; // paise
  mrp?: number; // paise
  effective_price: number; // paise — authoritative selling price
  discount_percent?: number;
  on_offer?: boolean;
  status?: string;
  featured?: boolean;
  specs?: StoreSpec[];
  tags?: string[];
  images?: string[];
  variants?: StoreVariant[];
  stock?: StoreStock | null;
  rating_avg?: number | null;
  rating_count?: number;
  seller_id?: string;
  seller_name?: string;
  seller_listing_id?: string;
  seller_rating?: number;
  seller_delivery_days?: number;
  sellers?: StoreSellerOffer[];
  created_at?: string;
}

export interface ProductReview {
  id: string;
  rating: number;
  title?: string | null;
  body?: string | null;
  verified_purchase: boolean;
  author_name?: string | null;
  created_at: string;
}

export interface ProductReviewsResponse {
  summary: { average: number | null; count: number };
  items: ProductReview[];
  mine: ProductReview | null;
}

export interface StoreCategory {
  id: string;
  name: string;
  slug: string;
  parent_id?: string | null;
  product_count?: number;
  image_url?: string;
  icon?: string;
  keywords?: string;
  children?: StoreCategory[];
}

export interface StoreBrandFacet {
  name: string;
  slug?: string | null;
  logo_url?: string | null;
  product_count: number;
}

export interface StorePriceBucket {
  label: string;
  min_price?: number | null; // paise
  max_price?: number | null; // paise
  product_count?: number;
}

/** Per-category landing-page admin overrides (a subset; see admin editor). */
export interface CategoryPageOverrides {
  hero_title?: string;
  hero_subtitle?: string;
  hero_image?: string;
  hero_link?: string;
  brand_section_title?: string;
  price_section_title?: string;
  price_buckets?: StorePriceBucket[];
  featured_product_ids?: string[];
  seo_title?: string;
  seo_description?: string;
}

export interface StoreCategoryPage {
  category: StoreCategory;
  children: StoreCategory[];
  brands: StoreBrandFacet[];
  price_buckets: StorePriceBucket[];
  featured: StoreProduct[];
  overrides: CategoryPageOverrides;
}

export interface ProductListParams {
  q?: string;
  category?: string; // slug or id
  brand?: string;
  min_price?: number; // paise
  max_price?: number; // paise
  featured?: boolean;
  in_stock?: boolean;
  sort?: "relevance" | "price_asc" | "price_desc" | "newest" | "name" | "discount";
  page?: number;
  page_size?: number;
}

export interface ProductPage {
  items: StoreProduct[];
  total: number;
  page: number;
  page_size: number;
  has_next: boolean;
  has_prev: boolean;
}

export interface SearchSuggestion {
  id: string;
  name: string;
  slug: string;
  brand?: string;
  image?: string;
  effective_price: number; // paise
}

export interface CartItem {
  id: string;
  product_id: string;
  variant_id?: string | null;
  quantity: number;
  unit_price: number; // paise
  subtotal: number; // paise
  product_name: string;
  variant_name?: string | null;
  stock_available?: number | null;
}

export interface Cart {
  id: string;
  business_id?: string;
  user_id?: string | null;
  session_id?: string | null;
  subtotal: number; // paise
  items: CartItem[];
}

export interface Address {
  id: string;
  full_name: string;
  phone: string;
  line1: string;
  line2?: string | null;
  city: string;
  state: string;
  pincode: string;
  country: string;
  label?: string | null;
  is_default: boolean;
  created_at?: string;
}

export type AddressInput = Omit<Address, "id" | "is_default" | "created_at"> & {
  is_default?: boolean;
};

export interface WishlistItem {
  id: string;
  product_id: string;
  created_at: string;
  product: StoreProduct;
}

export interface CouponValidation {
  is_valid: boolean;
  coupon?: { code: string; description?: string } & Record<string, unknown>;
  discount_amount: number; // paise
  message: string;
}

export interface ShippingAddressInput {
  full_name: string;
  phone: string;
  line1: string;
  line2?: string;
  city: string;
  state: string;
  pincode: string;
  country: string;
}

export interface CheckoutPayload {
  items?: Array<{ product_id: string; variant_id?: string; quantity: number }>;
  address_id?: string;
  shipping_address?: ShippingAddressInput & { email?: string };
  customer_email?: string;
  coupon_code?: string;
  payment_method: "COD" | "ONLINE";
  notes?: string;
  idempotency_key?: string;
}

export interface OrderItemV2 {
  product_id: string;
  product_name: string;
  variant_id?: string | null;
  variant_name?: string | null;
  seller_id?: string | null;
  seller_name?: string | null;
  quantity: number;
  unit_price: number; // paise
  subtotal: number; // paise
  serial_numbers?: string[] | null;
  imei_numbers?: string[] | null;
  hsn_code?: string | null;
}

export interface OrderV2 {
  id: string;
  order_number?: string;
  seller_id?: string | null;
  seller_name?: string | null;
  status:
    | "PENDING"
    | "CONFIRMED"
    | "PROCESSING"
    | "SHIPPED"
    | "OUT_FOR_DELIVERY"
    | "DELIVERED"
    | "RETURNED"
    | "CANCELLED"
    | "REFUNDED"
    | "PAYMENT_FAILED"
    | string;
  subtotal: number;
  tax_total?: number;
  shipping_total: number;
  discount_total: number;
  total: number; // paise
  currency: string;
  payment_method?: "COD" | "ONLINE" | string;
  payment_status?: string;
  payment_txnid?: string | null;       // EaseBuzz txnid / provider reference
  payment_provider_id?: string | null; // Provider payment ID
  payment_provider?: string | null;    // Gateway used: "cashfree" | "easebuzz"
  coupon_code?: string | null;
  tracking_number?: string | null;
  tracking_url?: string | null;
  delivery_otp?: string | null;
  invoice_number?: string | null;
  invoice_generated_at?: string | null;
  manual_invoice_url?: string | null;
  fulfillment_type?: string | null;
  is_open_box?: boolean;
  shipped_at?: string | null;
  delivered_at?: string | null;
  shipping_address?: ShippingAddressInput & { name?: string; street?: string };
  items: OrderItemV2[];
  created_at: string;
  updated_at?: string;
  refund_details?: RefundStatusInfo | null;
}

export interface RefundStatusInfo {
  refund_id?: string | null;
  cf_refund_id?: string | null;
  refund_status: string;
  status_description?: string | null;
  refund_arn?: string | null;
  refund_mode?: string | null;
  refund_speed?: string | null;
  refund_note?: string | null;
  refund_amount?: number | null;
  created_at?: string | null;
  processed_at?: string | null;
  estimated_by?: string | null;
  provider?: string | null;
  last_synced_at?: string | null;
}

export interface CheckoutResponse {
  order: OrderV2;
  payment_required: boolean;
  payment_id?: string;
}

export type ReturnReason = "DAMAGED" | "DEFECTIVE" | "WRONG_ITEM" | "NOT_AS_DESCRIBED";

export interface ReturnRequestItem {
  id: string;
  return_number?: string | null;
  order_id: string;
  order_number?: string | null;
  order_item_id: string;
  product_id?: string | null;
  product_name?: string | null;
  variant_name?: string | null;
  unit_price?: number | null;
  purchased_qty?: number | null;
  qty: number;
  reason: ReturnReason | string;
  customer_note?: string | null;
  status: string;
  refund_amount: number;
  pickup_tracking?: string | null;
  resolution_note?: string | null;
  requested_at: string;
}

export interface PaymentInitiateResponse {
  payment: { id: string; status?: string } & Record<string, unknown>;
  provider: "cashfree" | "mock" | string;
  checkout: {
    client_id?: string;
    environment?: string;
    payment_session_id?: string;
    provider_order_id?: string;
    amount?: number; // paise
    currency?: string;
    name?: string;
    description?: string;
    provider?: string;
    checkout_url?: string;
    access_key?: string;
    // Easebuzz EaseCheckout SDK inputs (salt stays server-side)
    key?: string;
    env?: "test" | "prod";
  };
}

export interface NotificationItem {
  id: string;
  type: string;
  title: string;
  body: string;
  link?: string | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationPage {
  items: NotificationItem[];
  unread_count: number;
}

export interface ShippingEstimate {
  serviceable: boolean;
  pincode?: string;
  city?: string;
  district?: string;
  state?: string;
  state_code?: string;
  place_name?: string;
  estimated_days?: string;
  estimated_days_min?: number;
  estimated_days_max?: number;
  expected_delivery_date?: string;
  formatted_delivery_date?: string;
  delivery_date_range?: string;
  cod_available?: boolean;
  prepaid_available?: boolean;
  origin_pincode?: string;
  warehouse_location?: string;
  message?: string;
}

export interface ReverseGeocodeResult {
  success: boolean;
  pincode?: string;
  city?: string;
  state?: string;
  estimate?: ShippingEstimate | null;
  message?: string;
}

export interface StoreConfig {
  online_payment_available: boolean;
  payment_provider: string;
  /** Effective default gateway customers pay through (no chooser): "cashfree" | "easebuzz". */
  default_gateway?: string;
  default_gateway_available?: boolean;
  /** Per-category gateway overrides: { fashion: "easebuzz", ... }. */
  category_gateways?: Record<string, string>;
  /** Per-gateway availability (admin status display + fallback). */
  easebuzz_available?: boolean;
  cashfree_available?: boolean;
  /** Cashfree is in sandbox (test) mode — the UI must label it. */
  cashfree_sandbox?: boolean;
  cod_enabled: boolean;
  cod_fee_paise: number;
  flat_shipping_paise: number;
  free_shipping_threshold_paise: number;
  currency: string;
  storefront_url: string;
  banner?: {
    active: boolean;
    title?: string;
    subtitle?: string;
    image_url?: string;
    link?: string;
  };
  announcement?: string;
}

export interface SellerApplicationInput {
  name: string;
  business_name: string;
  email: string;
  phone: string;
  city: string;
  state?: string;
  pincode: string;
  address?: string;
  gstin?: string;
  category?: string;
  comments?: string;
}

export interface SellerApplicationResult {
  id: string;
  status: string;
  message: string;
}

/* ------------------------------------------------------------------ */
/* Cart session (guest carts)                                          */
/* ------------------------------------------------------------------ */

const CART_SESSION_KEY = "elektrix_cart_session";

/** Rudimentary RFC4122 v4 UUID — crypto.randomUUID where available. */
function uuid(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

/**
 * Returns the persisted guest cart session id, creating one on first use.
 * Sent as the `X-Cart-Session` header on every cart call so guest carts
 * survive reloads and can be merged into the account on login.
 */
export function getCartSessionId(): string {
  if (typeof window === "undefined") return "";
  let id = localStorage.getItem(CART_SESSION_KEY);
  if (!id) {
    id = uuid();
    localStorage.setItem(CART_SESSION_KEY, id);
  }
  return id;
}

/** Extra headers for cart endpoints (guest session id). */
function cartHeaders(): Record<string, string> {
  const session = typeof window === "undefined" ? "" : getCartSessionId();
  return session ? { "X-Cart-Session": session } : {};
}

/* ------------------------------------------------------------------ */
/* Store catalog (public)                                              */
/* ------------------------------------------------------------------ */

export const storeApi = {
  /* ----- Catalog ----- */

  listProducts(params: ProductListParams = {}): Promise<ProductPage> {
    const sp = new URLSearchParams();
    if (params.q) sp.set("q", params.q);
    if (params.category) sp.set("category", params.category);
    if (params.brand) sp.set("brand", params.brand);
    if (params.min_price != null) sp.set("min_price", String(params.min_price));
    if (params.max_price != null) sp.set("max_price", String(params.max_price));
    if (params.featured) sp.set("featured", "true");
    if (params.in_stock) sp.set("in_stock", "true");
    if (params.sort) sp.set("sort", params.sort);
    if (params.page) sp.set("page", String(params.page));
    if (params.page_size) sp.set("page_size", String(params.page_size));
    const qs = sp.toString();
    return fetchApi<ProductPage>(`/store/products${qs ? `?${qs}` : ""}`);
  },

  searchProducts(q: string): Promise<SearchSuggestion[]> {
    return fetchApi<SearchSuggestion[]>(
      `/store/products/search?q=${encodeURIComponent(q)}`
    );
  },

  getProduct(idOrSlug: string): Promise<StoreProduct> {
    return fetchApi<StoreProduct>(`/store/products/${encodeURIComponent(idOrSlug)}`);
  },

  getRelated(slugOrId: string, limit = 8): Promise<StoreProduct[]> {
    return fetchApi<StoreProduct[]>(
      `/store/products/${encodeURIComponent(slugOrId)}/related?limit=${limit}`
    );
  },

  /* ----- Product reviews ----- */

  getProductReviews(slugOrId: string): Promise<ProductReviewsResponse> {
    return fetchApi<ProductReviewsResponse>(
      `/store/products/${encodeURIComponent(slugOrId)}/reviews`
    );
  },

  upsertProductReview(
    slugOrId: string,
    data: { rating: number; title?: string; body?: string }
  ): Promise<ProductReview> {
    return fetchApi<ProductReview>(
      `/store/products/${encodeURIComponent(slugOrId)}/reviews`,
      { method: "PUT", body: JSON.stringify(data) }
    );
  },

  deleteProductReview(slugOrId: string): Promise<void> {
    return fetchApi<void>(
      `/store/products/${encodeURIComponent(slugOrId)}/reviews`,
      { method: "DELETE" }
    );
  },

  getCategories(): Promise<StoreCategory[]> {
    return fetchApi<StoreCategory[]>("/store/categories");
  },

  /** Brand facet. Pass a category slug/id to scope to that category's tree. */
  getBrands(category?: string): Promise<StoreBrandFacet[]> {
    const qs = category ? `?category=${encodeURIComponent(category)}` : "";
    return fetchApi<StoreBrandFacet[]>(`/store/brands${qs}`);
  },

  /** Flipkart-style category landing payload: node, children, brands, price
   *  buckets, featured products and admin overrides. */
  getCategoryPage(slug: string): Promise<StoreCategoryPage> {
    return fetchApi<StoreCategoryPage>(`/store/category-pages/${encodeURIComponent(slug)}`);
  },

  /* ----- Cart (guest: X-Cart-Session; logged-in: Bearer) ----- */

  getCart(): Promise<Cart> {
    return fetchApi<Cart>("/carts", { headers: cartHeaders() });
  },

  addCartItem(
    cartId: string,
    item: { product_id: string; variant_id?: string; quantity: number }
  ): Promise<Cart> {
    return fetchApi<Cart>(`/carts/${cartId}/items`, {
      method: "POST",
      body: JSON.stringify(item),
      headers: cartHeaders(),
    });
  },

  updateCartItem(cartId: string, itemId: string, quantity: number): Promise<Cart> {
    return fetchApi<Cart>(`/carts/${cartId}/items/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify({ quantity }),
      headers: cartHeaders(),
    });
  },

  removeCartItem(cartId: string, itemId: string): Promise<Cart | void> {
    return fetchApi<Cart | void>(`/carts/${cartId}/items/${itemId}`, {
      method: "DELETE",
      headers: cartHeaders(),
    });
  },

  clearCart(cartId: string): Promise<Cart | void> {
    return fetchApi<Cart | void>(`/carts/${cartId}/clear`, {
      method: "POST",
      headers: cartHeaders(),
    });
  },

  /** Merge the guest session cart into the logged-in user's cart (auth).
   * The merge endpoint requires both the guest cart's id and its session
   * token (same ownership rule as every other cart route). */
  async mergeCart(sessionId: string): Promise<Cart> {
    let cartId = "";
    try {
      // Fetch the guest cart WITHOUT the auth token: with Bearer attached
      // this endpoint would return the user's cart, not the guest cart.
      cartId = (await fetchApi<Cart>("/carts", { headers: cartHeaders() }, true)).id;
    } catch {
      // No guest cart yet — the merge call below fails harmlessly (best-effort).
    }
    return fetchApi<Cart>("/carts/merge", {
      method: "POST",
      body: JSON.stringify({ session_id: sessionId, cart_id: cartId }),
    });
  },

  /* ----- Addresses (auth) ----- */

  listAddresses(): Promise<{ items: Address[] }> {
    return fetchApi<{ items: Address[] }>("/addresses");
  },

  createAddress(data: AddressInput): Promise<Address> {
    return fetchApi<Address>("/addresses", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  updateAddress(id: string, data: Partial<AddressInput>): Promise<Address> {
    return fetchApi<Address>(`/addresses/${id}`, {
      method: "PUT",
      body: JSON.stringify(data),
    });
  },

  setDefaultAddress(id: string): Promise<Address | void> {
    return fetchApi<Address | void>(`/addresses/${id}/default`, { method: "POST" });
  },

  deleteAddress(id: string): Promise<void> {
    return fetchApi<void>(`/addresses/${id}`, { method: "DELETE" });
  },

  /* ----- Wishlist (auth) ----- */

  getWishlist(): Promise<{ items: WishlistItem[] }> {
    return fetchApi<{ items: WishlistItem[] }>("/wishlist");
  },

  addToWishlist(productId: string): Promise<void> {
    return fetchApi<void>(`/wishlist/${productId}`, { method: "POST" });
  },

  removeFromWishlist(productId: string): Promise<void> {
    return fetchApi<void>(`/wishlist/${productId}`, { method: "DELETE" });
  },

  /* ----- Stock Alerts (Notify Me) ----- */

  subscribeStockAlert(
    productId: string,
    phone: string,
    email?: string,
    channel: string = "whatsapp"
  ): Promise<{ id: string; product_id: string; phone: string }> {
    return fetchApi<{ id: string; product_id: string; phone: string }>(
      `/products/${productId}/notify-me`,
      {
        method: "POST",
        body: JSON.stringify({ phone, email, channel }),
      }
    );
  },

  /* ----- Coupons (auth) ----- */

  /** Active coupons for display (PDP offers, cart "Available coupons").
   *  This is the public /store/coupons listing — validation still happens
   *  server-side via validateCoupon() at checkout/cart apply time. */
  listCoupons(): Promise<Array<{ code: string; description?: string } & Record<string, unknown>>> {
    return fetchApi("/store/coupons");
  },

  validateCoupon(code: string, cartSubtotal: number): Promise<CouponValidation> {
    return fetchApi<CouponValidation>("/coupons/validate", {
      method: "POST",
      body: JSON.stringify({ code, cart_subtotal: cartSubtotal }),
    });
  },

  /* ----- Checkout & payments (auth) ----- */

  checkout(payload: CheckoutPayload): Promise<CheckoutResponse> {
    return fetchApi<CheckoutResponse>("/orders/checkout", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  trackOrder(orderNumber: string): Promise<OrderV2> {
    return fetchApi<OrderV2>(`/orders/track/${encodeURIComponent(orderNumber)}`);
  },

  getCarrierTracking(orderId: string): Promise<{
    order_id: string;
    order_number: string;
    status: string;
    tracking_number?: string | null;
    tracking_url?: string | null;
    carrier?: string;
    instructions?: string | null;
    scans?: Array<{
      date?: string;
      status?: string;
      location?: string;
      instructions?: string;
    }>;
  }> {
    return fetchApi(`/orders/${encodeURIComponent(orderId)}/tracking`);
  },

  /** Ownership-checked fetch by order UUID (used by the /pay page). */
  getOrder(orderId: string): Promise<OrderV2> {
    return fetchApi<OrderV2>(`/orders/${encodeURIComponent(orderId)}`);
  },

  // ---- Support tickets ----
  createTicket(payload: { category: string; subject: string; description: string; order_id?: string }): Promise<{ id: string; subject: string; status: string }> {
    return fetchApi(`/support/tickets`, { method: "POST", body: JSON.stringify(payload) });
  },
  listTickets(): Promise<Array<{ id: string; subject: string; category: string; status: string; order_number?: string; updated_at: string }>> {
    return fetchApi(`/support/tickets`);
  },
  getTicket(id: string): Promise<{ id: string; subject: string; status: string; messages: Array<{ id: string; sender: string; body: string; created_at: string }> }> {
    return fetchApi(`/support/tickets/${encodeURIComponent(id)}`);
  },
  replyTicket(id: string, body: string): Promise<unknown> {
    return fetchApi(`/support/tickets/${encodeURIComponent(id)}/messages`, { method: "POST", body: JSON.stringify({ body }) });
  },
  chat(message: string, ctx?: { user_name?: string; history?: Array<{ role: string; text: string }> }): Promise<{ reply: string; ticket?: { id: string; subject: string } | null; is_authenticated?: boolean }> {
    return fetchApi(`/support/chat`, {
      method: "POST",
      body: JSON.stringify({ message, user_name: ctx?.user_name, history: ctx?.history }),
    });
  },

  /** Live duplicate check for the register form. Both args optional; pass only
   * the ones you want checked. Never throws on a network hiccup — returns
   * false for any requested field so the form stays usable offline. */
  async checkAvailability(args: { email?: string; phone?: string }): Promise<{ email_taken: boolean; phone_taken: boolean }> {
    const sp = new URLSearchParams();
    if (args.email) sp.set("email", args.email);
    if (args.phone) sp.set("phone", args.phone);
    try {
      const qs = sp.toString();
      return await fetchApi<{ email_taken: boolean; phone_taken: boolean }>(`/auth/availability${qs ? `?${qs}` : ""}`);
    } catch {
      return { email_taken: false, phone_taken: false };
    }
  },

  /** Request a one-time registration verification code sent to email */
  requestRegistrationEmailOtp(email: string, firstName?: string): Promise<{ channel: string; status: string }> {
    return fetchApi("/auth/otp/request", {
      method: "POST",
      body: JSON.stringify({ email, purpose: "register", first_name: firstName }),
    });
  },

  /** Verify the registration verification code sent to email */
  verifyRegistrationEmailOtp(email: string, code: string): Promise<{ status: string; verified: boolean; token: string }> {
    return fetchApi("/auth/otp/verify-registration", {
      method: "POST",
      body: JSON.stringify({ email, code }),
    });
  },



  getShippingEstimate(pincode: string, originPincode?: string): Promise<ShippingEstimate> {
    const originParam = originPincode ? `&origin_pincode=${encodeURIComponent(originPincode)}` : "";
    return fetchApi<ShippingEstimate>(`/store/shipping-estimate?pincode=${encodeURIComponent(pincode)}${originParam}`);
  },

  reverseGeocode(lat: number, lon: number): Promise<ReverseGeocodeResult> {
    return fetchApi<ReverseGeocodeResult>(`/store/reverse-geocode?lat=${lat}&lon=${lon}`);
  },


  cancelOrder(orderId: string, reason?: string): Promise<OrderV2> {
    return fetchApi<OrderV2>(`/orders/${encodeURIComponent(orderId)}/cancel`, {
      method: "POST",
      body: reason ? JSON.stringify({ reason }) : undefined,
    });
  },

  listOrderReturns(orderId: string): Promise<{ items: ReturnRequestItem[]; total: number }> {
    return fetchApi<{ items: ReturnRequestItem[]; total: number }>(
      `/orders/${encodeURIComponent(orderId)}/return-requests`
    );
  },

  createReturnRequest(
    orderId: string,
    payload: {
      order_item_id: string;
      qty: number;
      reason: ReturnReason;
      customer_note?: string;
    }
  ): Promise<ReturnRequestItem> {
    return fetchApi<ReturnRequestItem>(
      `/orders/${encodeURIComponent(orderId)}/return-requests`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    );
  },

  closeReturnRequest(returnId: string): Promise<ReturnRequestItem> {
    return fetchApi<ReturnRequestItem>(
      `/return-requests/${encodeURIComponent(returnId)}/close`,
      { method: "POST", body: JSON.stringify({}) }
    );
  },

  listOrders(params: { page?: number; page_size?: number; status?: string } = {}): Promise<{
    items: OrderV2[];
    total?: number;
    page?: number;
  }> {
    const sp = new URLSearchParams();
    if (params.page) sp.set("page", String(params.page));
    if (params.page_size) sp.set("page_size", String(params.page_size));
    if (params.status) sp.set("status", params.status);
    const qs = sp.toString();
    return fetchApi(`/orders${qs ? `?${qs}` : ""}`);
  },

  initiatePayment(payload: {
    order_id: string;
    idempotency_key: string;
    amount?: number;
    /** Gateway the buyer picked at checkout (EASEBUZZ | CASHFREE). */
    provider?: "EASEBUZZ" | "CASHFREE";
  }): Promise<PaymentInitiateResponse> {
    return fetchApi<PaymentInitiateResponse>("/payments/initiate", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  /** Ask the backend to verify the payment with the gateway (source of truth)
   *  and capture it — used right after the embedded gateway reports success,
   *  so settlement never depends on the gateway's redirect alone. */
  verifyPaymentSuccess(paymentId: string): Promise<{ id: string; status?: string }> {
    return fetchApi(`/payments/${encodeURIComponent(paymentId)}/verify-success`, {
      method: "POST",
      body: JSON.stringify({ provider_payment_id: paymentId }),
    });
  },

  /** Query Cashfree/Easebuzz for all attempts on this order and capture if paid. */
  reconcileOrderPayment(orderId: string): Promise<{
    order_id: string;
    order_number?: string | null;
    order_status: string;
    reconciled: string;
  }> {
    return fetchApi(`/payments/reconcile-order/${encodeURIComponent(orderId)}`, {
      method: "POST",
    });
  },

  /** Record a payment failure or cancellation from client checkout lightbox. */
  recordPaymentFailure(paymentId: string, reason?: string): Promise<{ id: string; status?: string }> {
    return fetchApi(`/payments/${encodeURIComponent(paymentId)}/fail`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    });
  },

  /* ----- Notifications (auth) ----- */

  listNotifications(params: { unread_only?: boolean; limit?: number } = {}): Promise<NotificationPage> {
    const sp = new URLSearchParams();
    if (params.unread_only) sp.set("unread_only", "true");
    if (params.limit) sp.set("limit", String(params.limit));
    const qs = sp.toString();
    return fetchApi<NotificationPage>(`/notifications${qs ? `?${qs}` : ""}`);
  },

  markNotificationRead(id: string): Promise<void> {
    return fetchApi<void>(`/notifications/${id}/read`, { method: "POST" });
  },

  markAllNotificationsRead(): Promise<void> {
    return fetchApi<void>("/notifications/read-all", { method: "POST" });
  },

  /* ----- Newsletter (public) ----- */

  subscribeToNewsletter(email: string): Promise<{ subscribed: boolean; message: string }> {
    return fetchApi<{ subscribed: boolean; message: string }>("/newsletter/subscribe", {
      method: "POST",
      body: JSON.stringify({ email }),
    });
  },

  /* ----- Seller Application (public) ----- */

  applySeller(data: SellerApplicationInput): Promise<SellerApplicationResult> {
    return fetchApi<SellerApplicationResult>("/sellers/apply", {
      method: "POST",
      body: JSON.stringify(data),
    });
  },

  /* ----- Store Config (public) ----- */

  getStoreConfig(): Promise<StoreConfig> {
    return fetchApi<StoreConfig>("/store/config");
  },

  resolveGateway(productIds: string[]): Promise<{
    gateway: string | null;
    reason: "category" | "default";
    matched_category: string | null;
  }> {
    const q = encodeURIComponent(productIds.filter(Boolean).join(","));
    return fetchApi(`/store/resolve-gateway?product_ids=${q}`);
  },
};

/** True when an access token cookie exists (cheap client-side auth check). */
export const hasAuthToken = (): boolean => Boolean(getAccessToken());
