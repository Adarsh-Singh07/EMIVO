"use client";

import { useEffect, useState, Suspense, useCallback } from "react";
import { useSearchParams } from "next/navigation";
import { Search, Package, CheckCircle2, ChevronRight, MapPin, Clock, ExternalLink, Truck } from "lucide-react";
import { storeApi, type OrderV2 } from "@/lib/store-api";
import { openOrderInvoice } from "@/lib/invoice";
import { useAuth } from "@/lib/auth-context";
import { toast } from "sonner";
import Link from "next/link";
import { inr, formatDate } from "@/lib/format";
import PaymentRetryActions from "@/components/site/PaymentRetryActions";
import RefundTrackingCard, { getRefundBadgeStyle } from "@/components/site/RefundTrackingCard";

const STEPS = [
  { status: "PENDING", label: "Order placed" },
  { status: "PAYMENT_PENDING", label: "Payment pending" },
  { status: "CONFIRMED", label: "Confirmed" },
  { status: "PROCESSING", label: "Processing" },
  { status: "PACKED", label: "Packed" },
  { status: "SHIPPED", label: "Shipped" },
  { status: "OUT_FOR_DELIVERY", label: "Out for delivery" },
  { status: "DELIVERED", label: "Delivered" },
];

function getActiveIndex(status: string) {
  const s = status.toUpperCase();
  const idx = STEPS.findIndex((st) => st.status === s);
  return idx >= 0 ? idx : 0;
}

function OrderTrackingContent() {
  const searchParams = useSearchParams();
  const { user, loading: authLoading } = useAuth();

  const [orderNumberInput, setOrderNumberInput] = useState("");
  const [order, setOrder] = useState<OrderV2 | null>(null);
  const [carrierTracking, setCarrierTracking] = useState<any | null>(null);
  const [loading, setLoading] = useState(false);
  const [searched, setSearched] = useState(false);
  const [error, setError] = useState("");

  const urlOrderNumber = searchParams.get("orderId") || searchParams.get("order") || "";

  const fetchOrder = useCallback(async (orderNumber: string) => {
    if (!orderNumber.trim()) return;
    setLoading(true);
    setSearched(true);
    setError("");
    try {
      // v0.2 tracking is by human-readable order number (e.g. ELK-YYMMDD-XXXXXX)
      // Allow guest tracking by order number
      const data = await storeApi.trackOrder(orderNumber.trim());
      setOrder(data);
      if (data && data.tracking_number) {
        storeApi.getCarrierTracking(data.id)
          .then(setCarrierTracking)
          .catch(() => setCarrierTracking(null));
      } else {
        setCarrierTracking(null);
      }
    } catch (err) {
      setOrder(null);
      setCarrierTracking(null);
      setError(err instanceof Error ? err.message : "Order not found");
    } finally {
      setLoading(false);
    }
  }, []);

  const handleDownloadInvoice = async (orderId: string, orderNumber?: string) => {
    try {
      await openOrderInvoice(orderId, orderNumber);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not open tax invoice");
    }
  };

  useEffect(() => {
    if (urlOrderNumber) {
      setOrderNumberInput(urlOrderNumber);
      fetchOrder(urlOrderNumber);
    }
  }, [urlOrderNumber, fetchOrder]);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (!orderNumberInput.trim()) {
      toast.error("Enter your order number");
      return;
    }
    fetchOrder(orderNumberInput);
  };

  const activeIndex = order ? getActiveIndex(order.status) : 0;
  const isCancelled = order && ["CANCELLED", "REFUNDED", "PAYMENT_FAILED"].includes(order.status.toUpperCase());
  const shippingAddr = order?.shipping_address;

  // WS7: the tracking number must be the courier AWB — never mirror the
  // order id/order number (a backend data bug the customer flagged).
  const trackingNumber =
    order?.tracking_number &&
    order.tracking_number !== order.id &&
    order.tracking_number !== order.order_number
      ? order.tracking_number
      : null;
  const shippedStage = order
    ? ["SHIPPED", "OUT_FOR_DELIVERY", "DELIVERED"].includes(order.status.toUpperCase())
    : false;

  return (
    <div className="max-w-[800px] mx-auto px-4 sm:px-6 lg:px-8 py-16">
      <div className="flex items-center gap-2 text-xs uppercase tracking-[0.2em] text-neutral-500 mb-3">
        <Link href="/account" className="hover:text-neutral-900">
          My Account
        </Link>
        <ChevronRight className="w-3.5 h-3.5" />
        <span>Track Order</span>
      </div>
      <h1 className="text-4xl font-semibold tracking-tight mb-6">Track Your Order</h1>

      {authLoading ? (
        <div className="h-14 rounded-full bg-neutral-100 animate-pulse mb-10" />
      ) : (
        <form onSubmit={handleSearch} className="flex gap-2 max-w-lg mb-10">
          <input
            value={orderNumberInput}
            onChange={(e) => setOrderNumberInput(e.target.value.toUpperCase())}
            placeholder="e.g. ELK-260816-4F2A9C"
            aria-label="Order number"
            className="h-12 flex-1 min-w-0 border border-neutral-200 rounded-full px-5 text-sm focus:outline-none focus:border-neutral-950"
          />
          <button
            type="submit"
            className="h-12 px-6 inline-flex items-center gap-2 bg-neutral-950 text-white rounded-full text-sm font-semibold hover:bg-neutral-800 transition-colors shrink-0"
          >
            <Search className="w-4 h-4" /> Track
          </button>
        </form>
      )}

      {loading ? (
        <div className="h-64 rounded-3xl border border-neutral-100 animate-pulse bg-neutral-50" />
      ) : searched && order ? (
        <div className="border border-neutral-200 rounded-3xl p-6 sm:p-8 bg-white space-y-8">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-6 border-b border-neutral-100">
            <div>
              <p className="text-xs uppercase tracking-wider text-neutral-400">Order number</p>
              <p className="font-bold text-lg">{order.order_number || order.id.slice(0, 8)}</p>
            </div>
            {(() => {
              const upperStatus = order.status.toUpperCase();
              const isRefunded = upperStatus === "REFUNDED";
              const rBadge = isRefunded ? getRefundBadgeStyle(order.refund_details) : null;
              return (
                <span
                  className={`text-sm font-bold uppercase tracking-wider px-3 py-1 rounded-full border capitalize ${
                    rBadge
                      ? `${rBadge.bg} ${rBadge.text} ${rBadge.border}`
                      : upperStatus === "PAYMENT_FAILED"
                        ? "bg-amber-50 text-amber-700 border-amber-200"
                        : isCancelled
                          ? "bg-red-50 text-red-700 border-red-200"
                          : "text-green-700 bg-green-50 border-green-200"
                  }`}
                >
                  {rBadge ? rBadge.label : order.status.toLowerCase().replace("_", " ")}
                </span>
              );
            })()}
          </div>

          {/* Progress timeline */}
          {!isCancelled && (
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-8 py-4">
              {STEPS.map((s, i) => {
                const active = i <= activeIndex;
                const isLast = i === STEPS.length - 1;
                return (
                  <div
                    key={s.label}
                    className={`flex md:flex-col items-center gap-4 md:gap-2 flex-1 ${!isLast ? "md:relative" : ""}`}
                  >
                    <div className="flex items-center gap-2 md:flex-col">
                      <div
                        className={`w-10 h-10 rounded-full grid place-items-center shrink-0 border-2 transition-all ${
                          active
                            ? "bg-neutral-950 text-white border-neutral-950"
                            : "bg-neutral-50 text-neutral-400 border-neutral-200"
                        }`}
                      >
                        {i === 4 ? <CheckCircle2 className="w-4 h-4" /> : <Package className="w-4 h-4" />}
                      </div>
                      <span className={`text-xs font-semibold ${active ? "text-neutral-900" : "text-neutral-400"}`}>
                        {s.label}
                      </span>
                    </div>
                    {!isLast && (
                      <div
                        className={`hidden md:block absolute left-[calc(50%+20px)] top-[20px] w-[calc(100%-40px)] h-0.5 transition-all ${
                          i < activeIndex ? "bg-neutral-950" : "bg-neutral-200"
                        }`}
                      />
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {order.status.toUpperCase() === "PAYMENT_FAILED" ? (
            <PaymentRetryActions order={order} onChanged={() => fetchOrder(order.order_number || orderNumberInput)} />
          ) : order.status.toUpperCase() === "REFUNDED" ? (
            <RefundTrackingCard order={order} />
          ) : isCancelled ? (
            <p className="text-sm text-red-600 text-center py-2">
              This order was {order.status.toLowerCase()}.
            </p>
          ) : null}

          {/* Open-Box Delivery OTP Banner */}
          {order.status.toUpperCase() === "OUT_FOR_DELIVERY" && (
            <div className="rounded-2xl bg-amber-50 border-2 border-amber-300 p-5 shadow-sm space-y-2.5">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <div className="w-10 h-10 rounded-xl bg-amber-500/20 text-amber-900 grid place-items-center text-lg font-bold shrink-0">
                    📦
                  </div>
                  <div>
                    <h4 className="font-bold text-neutral-900 text-sm sm:text-base">Open-Box Delivery Verification</h4>
                    <p className="text-xs text-neutral-600">Strict Policy: Inspect your product before sharing this OTP.</p>
                  </div>
                </div>
                {order.delivery_otp ? (
                  <div className="flex items-center gap-2 bg-white px-4 py-2 rounded-xl border border-amber-300 shadow-inner shrink-0">
                    <span className="text-xs font-semibold text-neutral-500 uppercase tracking-wider">Delivery OTP:</span>
                    <span className="font-mono text-xl font-bold tracking-widest text-amber-950">{order.delivery_otp}</span>
                  </div>
                ) : null}
              </div>
              <p className="text-xs text-amber-900/90 bg-amber-100/70 p-2.5 rounded-xl border border-amber-200 leading-relaxed">
                ⚠️ <strong>Important:</strong> Please ensure the package is opened and the device is physically checked in front of the delivery executive. Do not share the OTP if the item is physically damaged, wrong, or missing.
              </p>
            </div>
          )}

          {/* Delivered Tax Invoice Download Banner */}
          {order.status.toUpperCase() === "DELIVERED" && (
            <div className="rounded-2xl bg-emerald-50 border border-emerald-200 p-5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-emerald-500/20 text-emerald-800 grid place-items-center text-lg font-bold shrink-0">
                  📄
                </div>
                <div>
                  <h4 className="font-bold text-neutral-900 text-sm sm:text-base">Order Delivered Successfully</h4>
                  <p className="text-xs text-neutral-600">Your official GST Tax Invoice is available for download.</p>
                </div>
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                <button
                  type="button"
                  onClick={() => handleDownloadInvoice(order.id, order.order_number)}
                  className="h-10 px-5 inline-flex items-center gap-2 rounded-full bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700 transition-colors shadow-sm cursor-pointer"
                >
                  Download Tax Invoice
                </button>
                {order.manual_invoice_url && (
                  <a
                    href={order.manual_invoice_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="h-10 px-4 inline-flex items-center gap-2 rounded-full border border-neutral-300 bg-white text-neutral-700 text-xs font-semibold hover:bg-neutral-50 transition-colors"
                  >
                    View Store Bill
                  </a>
                )}
              </div>
            </div>
          )}

          {/* Tracking link — courier AWB only, never the order id */}
          {(trackingNumber || order.tracking_url) && (
            <div className="rounded-2xl bg-neutral-50 border border-neutral-100 p-5 space-y-4">
              <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
                <div className="flex items-center gap-3 text-sm">
                  <div className="w-10 h-10 rounded-full bg-white border border-neutral-200 grid place-items-center shrink-0">
                    <Truck className="w-5 h-5 text-neutral-700" />
                  </div>
                  <div>
                    <p className="text-xs text-neutral-400 font-semibold uppercase tracking-wider">Courier</p>
                    <p className="font-semibold text-neutral-900">Delhivery Express</p>
                    <p className="text-xs text-neutral-600 font-mono mt-0.5">AWB: {trackingNumber}</p>
                  </div>
                </div>
                {order.tracking_url && (
                  <a
                    href={order.tracking_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="h-10 px-5 inline-flex items-center gap-2 rounded-full bg-neutral-950 text-white text-xs font-semibold hover:bg-neutral-800 transition-colors shadow-sm"
                  >
                    Track Live on Delhivery <ExternalLink className="w-3.5 h-3.5" />
                  </a>
                )}
              </div>

              {/* Real-time checkpoint scans if available */}
              {carrierTracking?.scans && carrierTracking.scans.length > 0 && (
                <div className="pt-3 border-t border-neutral-200/60">
                  <p className="text-xs font-bold uppercase tracking-wider text-neutral-500 mb-2">Latest Checkpoints</p>
                  <div className="space-y-2">
                    {carrierTracking.scans.slice(0, 3).map((scan: any, sIdx: number) => (
                      <div key={sIdx} className="flex items-start gap-2.5 text-xs text-neutral-600">
                        <div className="w-2 h-2 rounded-full bg-amber-500 mt-1.5 shrink-0" />
                        <div>
                          <span className="font-semibold text-neutral-900">{scan.status || "Checkpoint"}</span>
                          {scan.location ? ` — ${scan.location}` : ""}
                          {scan.date ? <span className="text-neutral-400 ml-1.5 font-mono">({new Date(scan.date).toLocaleString("en-IN")})</span> : null}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
          {!trackingNumber && !order.tracking_url && shippedStage && !isCancelled && (
            <div className="flex items-center gap-3 rounded-2xl bg-neutral-50 border border-neutral-100 p-4 text-sm text-neutral-500">
              <Truck className="w-5 h-5 text-neutral-400 shrink-0" />
              Tracking available after dispatch — the courier AWB appears here once your order ships.
            </div>
          )}

          <div className="grid sm:grid-cols-2 gap-6 pt-6 border-t border-neutral-100 text-sm">
            <div className="space-y-2">
              <h3 className="font-semibold text-neutral-900 flex items-center gap-2">
                <MapPin className="w-4 h-4 text-neutral-400" /> Delivery Address
              </h3>
              {shippingAddr ? (
                <p className="text-neutral-600 leading-relaxed pl-6">
                  <span className="font-medium text-neutral-800 block">
                    {shippingAddr.name || shippingAddr.full_name}
                  </span>
                  {shippingAddr.line1 || shippingAddr.street}
                  {shippingAddr.line2 ? `, ${shippingAddr.line2}` : ""}, {shippingAddr.city} —{" "}
                  {shippingAddr.pincode}
                </p>
              ) : (
                <p className="text-neutral-400 pl-6">Address unavailable</p>
              )}
            </div>
            <div className="space-y-2">
              <h3 className="font-semibold text-neutral-900 flex items-center gap-2">
                <Clock className="w-4 h-4 text-neutral-400" /> Order Summary
              </h3>
              <div className="pl-6 space-y-1 text-neutral-600">
                <p>
                  Placed:{" "}
                  <span className="font-medium text-neutral-800">
                    {order.created_at ? formatDate(order.created_at) : "—"}
                  </span>
                </p>
                <p>
                  Total: <span className="font-medium text-neutral-800">{inr(order.total)}</span>
                </p>
                <p>
                  Payment:{" "}
                  <span className="font-medium text-neutral-800">
                    {order.payment_method === "COD" ? "Cash on delivery" : "Paid online"}
                  </span>
                </p>
                {order.payment_status && (
                  <p>
                    Payment Status:{" "}
                    <span className={`font-medium capitalize ${order.payment_status === "SUCCESS" || order.payment_status === "PAID" ? "text-green-600" : order.payment_status === "FAILED" ? "text-red-600" : "text-amber-600"}`}>
                      {order.payment_status.toLowerCase()}
                    </span>
                  </p>
                )}
                {order.coupon_code && (
                  <p>
                    Coupon: <span className="font-medium text-neutral-800">{order.coupon_code}</span>
                  </p>
                )}
              </div>
            </div>
          </div>

          <div className="border-t border-neutral-100 pt-4">
            <p className="text-xs font-semibold uppercase tracking-wider text-neutral-400 mb-2">Items &amp; Seller</p>
            <div className="space-y-3 text-sm">
              {order.items.map((item, i) => (
                <div key={`${item.product_id}-${i}`} className="flex justify-between items-start gap-4 pb-2 border-b border-neutral-100 last:border-0 last:pb-0">
                  <div>
                    <span className="text-neutral-800 font-medium block">
                      {item.product_name} × {item.quantity}
                    </span>
                    <span className="text-xs text-neutral-500 flex items-center gap-1 mt-0.5">
                      <span>Sold by:</span>
                      <span className="text-orange-600 font-semibold">
                        {item.seller_name || order.seller_name || "Apana Enterprises"}
                      </span>
                    </span>
                  </div>
                  <span className="font-semibold text-neutral-900">{inr(item.subtotal)}</span>
                </div>
              ))}
            </div>
          </div>

          <p className="text-xs text-neutral-400 text-center pt-2">
            Carrier tracking appears here once the shipment status changes to shipped.
          </p>
        </div>
      ) : searched ? (
        <div className="border border-neutral-200 rounded-3xl p-12 text-center text-neutral-500 bg-white">
          <p className="font-medium mb-1">No order found for &quot;{orderNumberInput}&quot;</p>
          <p className="text-sm text-neutral-400">
            Double-check the order number from your confirmation email and that you are signed in
            to the account used to place the order.
          </p>
        </div>
      ) : (
        <div className="border border-neutral-200 rounded-3xl p-12 text-center text-neutral-400 bg-neutral-50/50">
          <Clock className="w-10 h-10 mx-auto mb-4 text-neutral-300" />
          <p className="text-sm">
            Enter your order number (from your confirmation) to track its fulfillment status.
          </p>
        </div>
      )}
    </div>
  );
}

export default function OrderTrackingPage() {
  return (
    <Suspense
      fallback={
        <div className="max-w-[800px] mx-auto px-4 py-20 text-center animate-pulse">
          <div className="h-6 bg-neutral-100 rounded w-1/4 mx-auto mb-4" />
          <div className="h-64 bg-neutral-100 rounded-3xl" />
        </div>
      }
    >
      <OrderTrackingContent />
    </Suspense>
  );
}
