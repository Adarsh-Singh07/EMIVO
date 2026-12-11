"use client";

import { useEffect, useState, useCallback } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import Image from "next/image";
import {
  Package,
  ChevronRight,
  LogIn,
  ShieldAlert,
  ArrowLeft,
  Calendar,
  MapPin,
  Truck,
  X,
  CheckCircle2,
  RotateCcw,
  AlertTriangle,
  CreditCard,
  PhoneCall,
  Loader2,
  ExternalLink,
  Ban,
  Tag,
  LifeBuoy,
  Search,
  FileText,
} from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { storeApi, type OrderV2, type ReturnRequestItem, type ReturnReason } from "@/lib/store-api";
import { openOrderInvoice } from "@/lib/invoice";
import { inr, formatDate } from "@/lib/format";
import { toast } from "sonner";
import PaymentRetryActions from "@/components/site/PaymentRetryActions";
import RefundTrackingCard, { getRefundBadgeStyle } from "@/components/site/RefundTrackingCard";

/* ── Status presentation ─────────────────────────────────────────── */
const STATUS_STYLES: Record<string, { bg: string; text: string; border: string; label: string }> = {
  PENDING:           { bg: "bg-amber-50",    text: "text-amber-700",   border: "border-amber-200",   label: "Payment Pending" },
  PAYMENT_PENDING:   { bg: "bg-orange-50",   text: "text-orange-700",  border: "border-orange-200",  label: "Payment Pending" },
  CONFIRMED:         { bg: "bg-blue-50",     text: "text-blue-700",    border: "border-blue-200",    label: "Confirmed" },
  PROCESSING:        { bg: "bg-indigo-50",   text: "text-indigo-700",  border: "border-indigo-200",  label: "Processing" },
  PACKED:            { bg: "bg-violet-50",   text: "text-violet-700",  border: "border-violet-200",  label: "Packed" },
  SHIPPED:           { bg: "bg-purple-50",   text: "text-purple-700",  border: "border-purple-200",  label: "Shipped" },
  OUT_FOR_DELIVERY:  { bg: "bg-sky-50",      text: "text-sky-700",     border: "border-sky-200",     label: "Out for Delivery" },
  DELIVERED:         { bg: "bg-green-50",    text: "text-green-700",   border: "border-green-200",   label: "Delivered" },
  RETURNED:          { bg: "bg-amber-50",    text: "text-amber-700",   border: "border-amber-200",   label: "Returned" },
  CANCELLED:         { bg: "bg-red-50",      text: "text-red-700",     border: "border-red-200",     label: "Cancelled" },
  REFUNDED:          { bg: "bg-neutral-50",  text: "text-neutral-600", border: "border-neutral-200", label: "Refunded" },
  PAYMENT_FAILED:    { bg: "bg-red-50",      text: "text-red-700",     border: "border-red-200",     label: "Payment Failed" },
};

const TIMELINE_STEPS = [
  { key: "PENDING",          icon: Package,      label: "Order Placed" },
  { key: "CONFIRMED",        icon: CheckCircle2, label: "Confirmed" },
  { key: "PROCESSING",       icon: RotateCcw,    label: "Processing" },
  { key: "PACKED",           icon: Package,      label: "Packed" },
  { key: "SHIPPED",          icon: Truck,        label: "Shipped" },
  { key: "OUT_FOR_DELIVERY", icon: Truck,        label: "Out for Delivery" },
  { key: "DELIVERED",        icon: CheckCircle2, label: "Delivered" },
];

const CANCEL_REASONS = [
  "Changed my mind",
  "Found a better price elsewhere",
  "Ordered by mistake",
  "Shipping time too long",
  "Product no longer needed",
  "Other",
];

const CAN_CANCEL = new Set(["PENDING", "CONFIRMED", "PROCESSING"]);

const RETURN_REASONS: Array<{ value: ReturnReason; label: string }> = [
  { value: "DAMAGED", label: "Physically damaged" },
  { value: "DEFECTIVE", label: "Defective / not working" },
  { value: "WRONG_ITEM", label: "Wrong item received" },
  { value: "NOT_AS_DESCRIBED", label: "Not as described" },
];

const RETURN_STATUS_STYLES: Record<string, { bg: string; text: string; border: string; label: string }> = {
  REQUESTED:        { bg: "bg-amber-50",   text: "text-amber-700",   border: "border-amber-200",   label: "Requested" },
  APPROVED:         { bg: "bg-blue-50",    text: "text-blue-700",    border: "border-blue-200",    label: "Approved" },
  PICKUP_SCHEDULED: { bg: "bg-sky-50",     text: "text-sky-700",     border: "border-sky-200",     label: "Pickup Scheduled" },
  RETURNED:         { bg: "bg-amber-50",   text: "text-amber-700",   border: "border-amber-200",   label: "Received" },
  REFUNDED:         { bg: "bg-green-50",   text: "text-green-700",   border: "border-green-200",   label: "Refunded" },
  REJECTED:         { bg: "bg-red-50",     text: "text-red-700",     border: "border-red-200",     label: "Declined" },
  CLOSED:           { bg: "bg-neutral-50", text: "text-neutral-600", border: "border-neutral-200", label: "Closed" },
};

/** Human gateway name from the payment record — never hard-code one. */
function gatewayLabel(provider?: string | null): string {
  const g = (provider || "").toLowerCase();
  if (g === "cashfree") return "Cashfree";
  if (g === "easebuzz") return "Easebuzz";
  return "Online Payment";
}

function statusStyle(status: string) {
  return (
    STATUS_STYLES[status?.toUpperCase()] ?? {
      bg: "bg-neutral-50",
      text: "text-neutral-600",
      border: "border-neutral-200",
      label: status,
    }
  );
}

function orderBadgeStyle(order: OrderV2) {
  if (order.status?.toUpperCase() === "REFUNDED") {
    return getRefundBadgeStyle(order.refund_details);
  }
  return statusStyle(order.status);
}

/* ── Cancel Modal ──────────────────────────────────────────────────── */
function CancelModal({
  order,
  onClose,
  onConfirm,
}: {
  order: OrderV2;
  onClose: () => void;
  onConfirm: (reason: string) => Promise<void>;
}) {
  const [reason, setReason] = useState(CANCEL_REASONS[0]);
  const [custom, setCustom] = useState("");
  const [loading, setLoading] = useState(false);

  const handleConfirm = async () => {
    setLoading(true);
    const finalReason = reason === "Other" ? custom.trim() || "Other" : reason;
    await onConfirm(finalReason);
    setLoading(false);
  };

  return (
    <div
      className="fixed inset-0 z-[100] flex items-end sm:items-center justify-center p-4"
      onClick={onClose}
    >
      <div className="absolute inset-0 bg-neutral-950/40 backdrop-blur-sm" />
      <div
        className="relative bg-white w-full max-w-md rounded-3xl shadow-2xl p-6 sm:p-8 z-10"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between mb-6">
          <div>
            <div className="flex items-center gap-2 mb-1">
              <div className="w-8 h-8 rounded-full bg-red-100 grid place-items-center">
                <Ban className="w-4 h-4 text-red-600" />
              </div>
              <h2 className="text-lg font-semibold">Cancel Order</h2>
            </div>
            <p className="text-sm text-neutral-500">
              Order {order.order_number || `#${order.id.slice(0, 8).toUpperCase()}`}
            </p>
          </div>
          <button
            onClick={onClose}
            className="p-2 rounded-full hover:bg-neutral-100 text-neutral-500"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="mb-6">
          <p className="text-sm font-medium text-neutral-700 mb-3">
            Why are you cancelling?
          </p>
          <div className="space-y-2">
            {CANCEL_REASONS.map((r) => (
              <label
                key={r}
                className="flex items-center gap-3 p-3 rounded-xl border border-neutral-200 cursor-pointer hover:bg-neutral-50 transition-colors"
              >
                <input
                  type="radio"
                  name="cancel-reason"
                  value={r}
                  checked={reason === r}
                  onChange={() => setReason(r)}
                  className="accent-neutral-950 w-4 h-4"
                />
                <span className="text-sm text-neutral-700">{r}</span>
              </label>
            ))}
          </div>
          {reason === "Other" && (
            <textarea
              className="mt-3 w-full border border-neutral-300 rounded-xl p-3 text-sm outline-none focus:border-neutral-950 resize-none"
              placeholder="Tell us more (optional)"
              rows={3}
              value={custom}
              onChange={(e) => setCustom(e.target.value)}
            />
          )}
        </div>

        <div className="flex items-start gap-3 p-4 rounded-xl bg-amber-50 border border-amber-200 mb-6">
          <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
          <p className="text-sm text-amber-700">
            Cancellation is permanent. If you paid online, refunds are processed within 5–7 business days.
          </p>
        </div>

        <div className="flex gap-3">
          <button
            onClick={onClose}
            className="flex-1 h-12 rounded-xl border border-neutral-200 text-sm font-medium hover:bg-neutral-50 transition-colors"
          >
            Keep Order
          </button>
          <button
            onClick={handleConfirm}
            disabled={loading}
            className="flex-1 h-12 rounded-xl bg-red-600 text-white text-sm font-semibold hover:bg-red-700 transition-colors disabled:opacity-60 flex items-center justify-center gap-2"
          >
            {loading && <Loader2 className="w-4 h-4 animate-spin" />}
            {loading ? "Cancelling…" : "Confirm Cancel"}
          </button>
        </div>
      </div>
    </div>
  );
}

/* ── Return Modal ──────────────────────────────────────────────────── */
function ReturnModal({
  order,
  eligibleItems,
  onClose,
  onSubmitted,
}: {
  order: OrderV2;
  eligibleItems: Array<{ id: string; product_name: string; variant_name?: string | null; maxQty: number; unit_price: number }>;
  onClose: () => void;
  onSubmitted: (created: ReturnRequestItem) => void;
}) {
  const [itemId, setItemId] = useState(eligibleItems[0]?.id || "");
  const selectedItem = eligibleItems.find((i) => i.id === itemId) || eligibleItems[0];
  const [qty, setQty] = useState(1);
  const [reason, setReason] = useState<ReturnReason>("DEFECTIVE");
  const [note, setNote] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async () => {
    if (!selectedItem) return;
    setLoading(true);
    try {
      const created = await storeApi.createReturnRequest(order.id, {
        order_item_id: selectedItem.id,
        qty,
        reason,
        customer_note: note.trim() || undefined,
      });
      toast.success(`Return ${created.return_number || ""} submitted`);
      onSubmitted(created);
    } catch (err: any) {
      toast.error(err?.message || "Could not submit return request.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[100] flex items-end sm:items-center justify-center p-4"
      onClick={onClose}
    >
      <div className="absolute inset-0 bg-neutral-950/40 backdrop-blur-sm" />
      <div
        className="relative bg-white w-full max-w-md rounded-3xl shadow-2xl p-6 sm:p-8 z-10 max-h-[90vh] overflow-y-auto"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between mb-5">
          <div>
            <div className="flex items-center gap-2 mb-1">
              <div className="w-8 h-8 rounded-full bg-amber-100 grid place-items-center">
                <RotateCcw className="w-4 h-4 text-amber-700" />
              </div>
              <h2 className="text-lg font-semibold">Request Return</h2>
            </div>
            <p className="text-sm text-neutral-500">
              Order {order.order_number || `#${order.id.slice(0, 8).toUpperCase()}`}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-full hover:bg-neutral-100 text-neutral-500"
            aria-label="Close"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="space-y-4 mb-6">
          {eligibleItems.length > 1 && (
            <div>
              <label className="block text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1.5">
                Item to return
              </label>
              <select
                value={itemId}
                onChange={(e) => {
                  setItemId(e.target.value);
                  setQty(1);
                }}
                className="w-full h-11 rounded-xl border border-neutral-200 px-3 text-sm bg-white"
              >
                {eligibleItems.map((it) => (
                  <option key={it.id} value={it.id}>
                    {it.product_name} ({it.maxQty} eligible · {inr(it.unit_price)})
                  </option>
                ))}
              </select>
            </div>
          )}

          {selectedItem && selectedItem.maxQty > 1 && (
            <div>
              <label className="block text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1.5">
                Quantity (max {selectedItem.maxQty})
              </label>
              <input
                type="number"
                min={1}
                max={selectedItem.maxQty}
                value={qty}
                onChange={(e) =>
                  setQty(Math.min(selectedItem.maxQty, Math.max(1, Number(e.target.value) || 1)))
                }
                className="w-full h-11 rounded-xl border border-neutral-200 px-3 text-sm bg-white"
              />
            </div>
          )}

          <div>
            <p className="text-sm font-medium text-neutral-700 mb-2">Reason for return</p>
            <div className="space-y-2">
              {RETURN_REASONS.map((r) => (
                <label
                  key={r.value}
                  className="flex items-center gap-3 p-3 rounded-xl border border-neutral-200 cursor-pointer hover:bg-neutral-50 transition-colors"
                >
                  <input
                    type="radio"
                    name="return-reason"
                    value={r.value}
                    checked={reason === r.value}
                    onChange={() => setReason(r.value)}
                    className="accent-neutral-950 w-4 h-4"
                  />
                  <span className="text-sm text-neutral-700">{r.label}</span>
                </label>
              ))}
            </div>
          </div>

          <div>
            <label className="block text-sm font-medium text-neutral-700 mb-1.5">
              Details (optional)
            </label>
            <textarea
              className="w-full border border-neutral-200 rounded-xl p-3 text-sm outline-none focus:border-neutral-950 resize-none"
              placeholder="Describe the damage, defect, or issue"
              rows={3}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </div>
        </div>

        <div className="flex gap-3">
          <button
            type="button"
            onClick={onClose}
            className="flex-1 h-12 rounded-xl border border-neutral-200 text-sm font-medium hover:bg-neutral-50 transition-colors"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={handleSubmit}
            disabled={loading || !selectedItem}
            className="flex-1 h-12 rounded-xl bg-neutral-950 text-white text-sm font-semibold hover:bg-neutral-800 transition-colors disabled:opacity-60 flex items-center justify-center gap-2"
          >
            {loading && <Loader2 className="w-4 h-4 animate-spin" />}
            {loading ? "Submitting…" : "Submit Return"}
          </button>
        </div>
      </div>
    </div>
  );
}

/* ── Order Timeline ────────────────────────────────────────────────── */
function OrderTimeline({ status }: { status: string }) {
  const upper = status?.toUpperCase();
  if (
    ["CANCELLED", "PAYMENT_FAILED", "PAYMENT_PENDING", "REFUNDED", "RETURNED"].includes(upper)
  ) {
    return null;
  }
  const currentIdx = TIMELINE_STEPS.findIndex((s) => s.key === upper);

  return (
    <div className="relative">
      <div className="absolute left-4 top-5 bottom-5 w-0.5 bg-neutral-100" />
      <div className="space-y-4">
        {TIMELINE_STEPS.map((step, idx) => {
          const done = idx < currentIdx;
          const active = idx === currentIdx;
          const Icon = step.icon;
          return (
            <div key={step.key} className="relative flex items-start gap-4">
              <div
                className={`relative z-10 w-8 h-8 rounded-full grid place-items-center shrink-0 transition-colors ${
                  done
                    ? "bg-green-600 text-white"
                    : active
                    ? "bg-neutral-950 text-white ring-4 ring-neutral-950/10"
                    : "bg-white border-2 border-neutral-200 text-neutral-400"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
              </div>
              <div className="pt-1">
                <p
                  className={`text-sm font-medium ${
                    done || active ? "text-neutral-900" : "text-neutral-400"
                  }`}
                >
                  {step.label}
                </p>
                {active && (
                  <p className="text-xs text-neutral-500 mt-0.5">Current status</p>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/* ── Order Detail Panel ────────────────────────────────────────────── */
function OrderDetail({
  order: initialOrder,
  onBack,
  onCancelled,
}: {
  order: OrderV2;
  onBack: () => void;
  onCancelled: (id: string, updated: OrderV2) => void;
}) {
  const router = useRouter();
  const [order, setOrder] = useState<OrderV2>(initialOrder);
  const [showCancelModal, setShowCancelModal] = useState(false);
  const [showReturnModal, setShowReturnModal] = useState(false);
  const [orderReturns, setOrderReturns] = useState<ReturnRequestItem[]>([]);
  const [withdrawingId, setWithdrawingId] = useState<string | null>(null);

  useEffect(() => {
    setOrder(initialOrder);
    if (initialOrder.status?.toUpperCase() === "REFUNDED") {
      let active = true;
      storeApi
        .getOrder(initialOrder.id)
        .then((fresh) => {
          if (active && fresh) {
            setOrder(fresh);
          }
        })
        .catch(() => {});
      return () => {
        active = false;
      };
    }
  }, [initialOrder]);

  const st = orderBadgeStyle(order);
  const canCancel = CAN_CANCEL.has(order.status?.toUpperCase());

  const loadOrderReturns = useCallback(() => {
    const upper = order.status?.toUpperCase();
    if (!["DELIVERED", "RETURNED", "REFUNDED"].includes(upper)) {
      setOrderReturns([]);
      return;
    }
    storeApi
      .listOrderReturns(order.id)
      .then((res) => setOrderReturns(Array.isArray(res?.items) ? res.items : []))
      .catch(() => setOrderReturns([]));
  }, [order.id, order.status]);

  useEffect(() => {
    loadOrderReturns();
  }, [loadOrderReturns]);

  const activeReturnedByItem = orderReturns.reduce<Record<string, number>>((acc, rr) => {
    if (!["REJECTED", "CLOSED"].includes((rr.status || "").toUpperCase())) {
      acc[rr.order_item_id] = (acc[rr.order_item_id] || 0) + (rr.qty || 0);
    }
    return acc;
  }, {});

  const eligibleReturnItems = (order.items || [])
    .map((it: any) => ({
      id: it.id,
      product_name: it.product_name || "Item",
      variant_name: it.variant_name,
      unit_price: it.unit_price || 0,
      maxQty: Math.max((it.quantity || 0) - (activeReturnedByItem[it.id] || 0), 0),
    }))
    .filter((it) => it.id && it.maxQty > 0);

  const deliveredMs = order.delivered_at ? Date.parse(order.delivered_at) : NaN;
  const withinReturnWindow =
    Number.isFinite(deliveredMs) && Date.now() - deliveredMs <= 7 * 24 * 60 * 60 * 1000;
  const canRequestReturn =
    ["DELIVERED", "RETURNED"].includes(order.status?.toUpperCase()) &&
    withinReturnWindow &&
    eligibleReturnItems.length > 0;

  const handleDownloadInvoice = async () => {
    try {
      await openOrderInvoice(order.id, order.order_number);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not open tax invoice");
    }
  };

  // Product cards: fetch each ordered product's live listing for its image
  // and slug so buyers can tap through to the product page.
  const [productMeta, setProductMeta] = useState<Record<string, { img?: string; slug?: string }>>({});
  useEffect(() => {
    let cancelled = false;
    (async () => {
      const ids = Array.from(new Set((order.items || []).map((i: any) => i.product_id))).filter(Boolean);
      const results = await Promise.allSettled(
        ids.map((id) => storeApi.getProduct(id))
      );
      if (cancelled) return;
      const meta: Record<string, { img?: string; slug?: string }> = {};
      results.forEach((res) => {
        if (res.status === "fulfilled" && res.value) {
          const prod: any = res.value;
          const firstImg = Array.isArray(prod.images) ? prod.images[0] : undefined;
          meta[prod.id] = {
            img: prod.image || prod.img || (typeof firstImg === "string" ? firstImg : firstImg?.url),
            slug: prod.slug || prod.id,
          };
        }
      });
      setProductMeta(meta);
    })();
    return () => {
      cancelled = true;
    };
  }, [order.id]);

  const handleCancel = async (reason: string) => {
    try {
      const updated = await storeApi.cancelOrder(order.id, reason);
      toast.success("Order cancelled successfully");
      onCancelled(order.id, updated);
      setShowCancelModal(false);
    } catch (err: any) {
      toast.error(err?.message || "Failed to cancel. Please contact support.");
      setShowCancelModal(false);
    }
  };

  const addr = order.shipping_address as any;

  // WS7: tracking must be the courier AWB — never mirror the order id.
  const trackingNumber =
    order.tracking_number &&
    order.tracking_number !== order.id &&
    order.tracking_number !== order.order_number
      ? order.tracking_number
      : null;

  return (
    <div className="max-w-[800px] mx-auto px-4 sm:px-6 py-8">
      <button
        onClick={onBack}
        className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-neutral-500 hover:text-neutral-950 mb-8 transition-colors"
      >
        <ArrowLeft className="w-4 h-4" /> Back to Orders
      </button>

      {/* Header */}
      <div className="border border-neutral-200 rounded-3xl overflow-hidden bg-white mb-4">
        <div className="p-6 sm:p-8 bg-gradient-to-br from-neutral-50 to-white border-b border-neutral-100">
          <div className="flex flex-col sm:flex-row sm:items-start gap-4 justify-between">
            <div>
              <p className="text-xs font-semibold uppercase tracking-widest text-neutral-400 mb-1">
                Order Details
              </p>
              <h1 className="text-2xl font-bold tracking-tight">
                {order.order_number || `#${order.id.slice(0, 8).toUpperCase()}`}
              </h1>
              <div className="flex flex-wrap gap-3 mt-2 text-xs text-neutral-500">
                <span className="flex items-center gap-1">
                  <Calendar className="w-3.5 h-3.5" />
                  {formatDate(order.created_at)}
                </span>
                {order.payment_method && (
                  <span className="flex items-center gap-1">
                    <CreditCard className="w-3.5 h-3.5" />
                    {order.payment_method === "COD"
                      ? "Cash on Delivery"
                      : `Online Payment (${gatewayLabel(order.payment_provider)})`}
                  </span>
                )}
                {order.payment_status && (
                  <span className="flex items-center gap-1">
                    {order.payment_status.toUpperCase() === "REFUNDED" && order.refund_details ? (
                      <>
                        <span className={`inline-block h-2 w-2 rounded-full ${getRefundBadgeStyle(order.refund_details).dot}`} />
                        {getRefundBadgeStyle(order.refund_details).label}
                      </>
                    ) : (
                      <>
                        <span
                          className={`inline-block h-2 w-2 rounded-full ${
                            ["SUCCESS", "CONFIRMED"].includes(order.payment_status.toUpperCase())
                              ? "bg-green-500"
                              : ["CREATED", "PENDING", "INITIATED"].includes(order.payment_status.toUpperCase())
                                ? "bg-amber-400"
                                : order.payment_status.toUpperCase() === "REFUNDED"
                                  ? "bg-amber-400"
                                  : "bg-red-400"
                          }`}
                        />
                        Payment {order.payment_status.toLowerCase()}
                      </>
                    )}
                  </span>
                )}
                {order.payment_txnid && (
                  <span className="flex items-center gap-1 font-mono" title="Transaction ID">
                    Txn: {order.payment_txnid}
                  </span>
                )}
                {order.payment_provider_id && (
                  <span className="flex items-center gap-1 font-mono" title="Gateway payment ID">
                    ID: {order.payment_provider_id}
                  </span>
                )}
              </div>
            </div>
            <span
              className={`inline-flex items-center gap-1.5 text-sm px-4 py-1.5 rounded-full border font-semibold ${st.bg} ${st.text} ${st.border}`}
            >
              {st.label}
            </span>
          </div>
        </div>

        {/* Items */}
        <div className="divide-y divide-neutral-100">
          {(order.items || []).map((item: any) => {
            const meta = productMeta[item.product_id];
            const href = meta?.slug ? `/product/${meta.slug}` : undefined;
            const img = meta?.img;
            return (
              <div
                key={item.id || item.product_id}
                className="p-5 sm:p-6 flex items-start gap-4"
              >
                {href ? (
                  <Link href={href} className="shrink-0" aria-label={item.product_name}>
                    {img ? (
                      <img
                        src={img}
                        alt={item.product_name}
                        className="w-16 h-16 sm:w-20 sm:h-20 rounded-xl object-cover border border-neutral-200"
                      />
                    ) : (
                      <div className="w-16 h-16 sm:w-20 sm:h-20 rounded-xl bg-neutral-100 border border-neutral-200 grid place-items-center text-neutral-300">
                        <Package className="w-6 h-6" />
                      </div>
                    )}
                  </Link>
                ) : (
                  <div className="w-16 h-16 sm:w-20 sm:h-20 rounded-xl bg-neutral-100 border border-neutral-200 grid place-items-center text-neutral-300 shrink-0 animate-pulse">
                    <Package className="w-6 h-6" />
                  </div>
                )}
                <div className="flex-1 min-w-0">
                  {href ? (
                    <Link
                      href={href}
                      className="font-medium text-sm leading-snug line-clamp-2 hover:underline underline-offset-2"
                    >
                      {item.product_name || "Product"}
                    </Link>
                  ) : (
                    <p className="font-medium text-sm leading-snug line-clamp-2">
                      {item.product_name || "Product"}
                    </p>
                  )}
                  {item.variant_name && (
                    <p className="text-xs text-neutral-500 mt-0.5">{item.variant_name}</p>
                  )}
                  <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500 mt-1">
                    <span>Qty: {item.quantity}</span>
                    <span>•</span>
                    <span>
                      Sold by: <strong className="text-orange-600 font-semibold font-sans">{(item as any).seller_name || (order as any).seller_name || "Apana Enterprises"}</strong>
                    </span>
                  </div>
                </div>
                <div className="text-right shrink-0">
                  <p className="font-semibold text-sm">
                    {inr(item.subtotal ?? item.unit_price * item.quantity)}
                  </p>
                  <p className="text-xs text-neutral-400">{inr(item.unit_price)} each</p>
                </div>
              </div>
            );
          })}
        </div>

        {/* Price summary */}
        <div className="p-5 sm:p-6 bg-neutral-50 border-t border-neutral-100">
          <div className="space-y-2 text-sm max-w-xs ml-auto">
            <div className="flex justify-between text-neutral-600">
              <span>Subtotal</span>
              <span>{inr(order.subtotal)}</span>
            </div>
            {(order.discount_total ?? 0) > 0 && (
              <div className="flex justify-between text-green-600">
                <span className="flex items-center gap-1">
                  <Tag className="w-3.5 h-3.5" /> Discount
                </span>
                <span>−{inr(order.discount_total)}</span>
              </div>
            )}
            {(order.shipping_total ?? 0) > 0 && (
              <div className="flex justify-between text-neutral-600">
                <span className="flex items-center gap-1">
                  <Truck className="w-3.5 h-3.5" /> Shipping fee
                </span>
                <span>{inr(order.shipping_total)}</span>
              </div>
            )}
            <div className="flex justify-between font-bold text-base pt-2 border-t border-neutral-200">
              <span>Total</span>
              <span>{inr(order.total)}</span>
            </div>
          </div>
        </div>
      </div>

      {/* Shipping address */}
      {addr && (
        <div className="border border-neutral-200 rounded-2xl p-5 bg-white mb-4">
          <h3 className="text-sm font-semibold mb-2 flex items-center gap-2">
            <MapPin className="w-4 h-4 text-neutral-500" /> Delivery Address
          </h3>
          <p className="text-sm text-neutral-700 leading-relaxed">
            {addr.full_name || addr.name}
            {addr.phone && (
              <span className="block text-neutral-500 text-xs mt-0.5">{addr.phone}</span>
            )}
            <span className="block mt-0.5">
              {addr.line1 || addr.street}
              {addr.line2 ? `, ${addr.line2}` : ""}
            </span>
            <span className="block text-neutral-500 text-xs">
              {addr.city}, {addr.state} –{" "}
              {addr.pincode || addr.postal_code}
            </span>
          </p>
        </div>
      )}

      {/* Tracking */}
      {trackingNumber && (
        <div className="border border-neutral-200 rounded-2xl p-5 bg-white mb-4">
          <h3 className="text-sm font-semibold mb-3 flex items-center gap-2">
            <Truck className="w-4 h-4 text-neutral-500" /> Tracking
          </h3>
          <div className="flex items-center justify-between">
            <div>
              <p className="text-xs text-neutral-500">Tracking Number</p>
              <p className="font-mono font-semibold mt-0.5">{trackingNumber}</p>
            </div>
            {order.tracking_url && (
              <a
                href={order.tracking_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 text-sm font-medium px-4 py-2 rounded-xl bg-neutral-950 text-white hover:bg-neutral-800"
              >
                Track <ExternalLink className="w-3.5 h-3.5" />
              </a>
            )}
          </div>
        </div>
      )}

      {/* Timeline */}
      <div className="border border-neutral-200 rounded-2xl p-5 bg-white mb-4">
        <h3 className="text-sm font-semibold mb-4">Order Progress</h3>
        <OrderTimeline status={order.status} />
        {order.status?.toUpperCase() === "REFUNDED" && (
          <div className="mt-2">
            <RefundTrackingCard order={order} />
          </div>
        )}
        {order.status?.toUpperCase() === "CANCELLED" && (
          <div className="flex items-center gap-3 p-4 rounded-xl bg-red-50 border border-red-100">
            <Ban className="w-5 h-5 text-red-500 shrink-0" />
            <div>
              <p className="text-sm font-medium text-red-700">Order cancelled</p>
              <p className="text-xs text-red-500 mt-0.5">
                Any amount paid will be refunded to the original payment method.
              </p>
            </div>
          </div>
        )}
        {order.status?.toUpperCase() === "PENDING" && (order.payment_method || "").toUpperCase() === "ONLINE" && (
          <div className="flex items-start gap-3 p-4 rounded-xl bg-amber-50 border border-amber-100">
            <Ban className="w-5 h-5 text-amber-500 shrink-0 mt-0.5" />
            <div className="flex-1">
              <p className="text-sm font-medium text-amber-700">Payment not completed yet</p>
              <p className="text-xs text-amber-600/80 mt-0.5">
                This order is saved but needs payment. Complete it now — stock is held for 2 hours from placement.
              </p>
              <button
                onClick={() => router.push(`/pay/${encodeURIComponent(order.id)}`)}
                className="mt-2.5 inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-neutral-950 text-white text-xs font-semibold hover:bg-neutral-800"
              >
                <CreditCard className="w-3.5 h-3.5" /> Complete Payment
              </button>
            </div>
          </div>
        )}
        {order.status?.toUpperCase() === "PAYMENT_FAILED" && (
          <PaymentRetryActions
            order={order}
            onChanged={() => {
              // Window expired server-side — refresh this order in place.
              if (order.order_number) {
                storeApi
                  .trackOrder(order.order_number)
                  .then((updated) => onCancelled(order.id, updated))
                  .catch(() => {});
              }
            }}
          />
        )}

        {/* Open-Box / Store Pickup Delivery OTP Banner */}
        {order.status?.toUpperCase() === "OUT_FOR_DELIVERY" && (
          <div className="rounded-2xl bg-amber-50 border-2 border-amber-300 p-4 sm:p-5 space-y-2.5 my-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 rounded-xl bg-amber-500/20 text-amber-900 grid place-items-center text-lg font-bold shrink-0">
                  📦
                </div>
                <div>
                  <h4 className="font-bold text-neutral-900 text-sm">Delivery Verification OTP</h4>
                  <p className="text-xs text-neutral-600">Inspect device before sharing OTP with delivery executive or store counter.</p>
                </div>
              </div>
              {order.delivery_otp && (
                <div className="flex items-center gap-2 bg-white px-4 py-2 rounded-xl border border-amber-300 shadow-inner shrink-0 self-start sm:self-auto">
                  <span className="text-xs font-semibold text-neutral-500 uppercase tracking-wider">OTP:</span>
                  <span className="font-mono text-xl font-bold tracking-widest text-amber-950">{order.delivery_otp}</span>
                </div>
              )}
            </div>
            <p className="text-xs text-amber-900/90 bg-amber-100/70 p-2.5 rounded-xl border border-amber-200 leading-relaxed">
              ⚠️ <strong>Strict Policy:</strong> Please ensure the package is opened and the device is physically checked in front of the delivery executive or store representative before sharing your OTP.
            </p>
          </div>
        )}

        {/* Delivered Tax Invoice Card */}
        {order.status?.toUpperCase() === "DELIVERED" && (
          <div className="rounded-2xl bg-emerald-50 border border-emerald-200 p-4 sm:p-5 my-4 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-3">
            <div>
              <p className="text-sm font-bold text-emerald-900 flex items-center gap-1.5">
                <CheckCircle2 className="w-4 h-4 text-emerald-600" /> Order Delivered Successfully
              </p>
              <p className="text-xs text-emerald-700/80 mt-0.5">
                {order.invoice_number ? `Invoice #${order.invoice_number} · ` : ""}Your official GST tax invoice is available for download.
              </p>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              <button
                type="button"
                onClick={handleDownloadInvoice}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700 transition-colors shadow-sm cursor-pointer"
              >
                <FileText className="w-3.5 h-3.5" /> Download Tax Invoice
              </button>
              {order.manual_invoice_url && (
                <a
                  href={order.manual_invoice_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-neutral-300 bg-white text-neutral-700 text-xs font-semibold hover:bg-neutral-50 transition-colors"
                >
                  <ExternalLink className="w-3.5 h-3.5" /> Store Bill
                </a>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Actions */}
      <div className="flex flex-wrap gap-3">
        {order.status?.toUpperCase() === "DELIVERED" && (
          <button
            type="button"
            onClick={handleDownloadInvoice}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700 transition-colors shadow-sm cursor-pointer"
          >
            <FileText className="w-4 h-4" /> Download Tax Invoice
          </button>
        )}
        {canCancel && (
          <button
            onClick={() => setShowCancelModal(true)}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl border border-red-200 text-red-600 text-sm font-medium hover:bg-red-50 transition-colors"
          >
            <Ban className="w-4 h-4" /> Cancel Order
          </button>
        )}
        {canRequestReturn && (
          <button
            type="button"
            onClick={() => setShowReturnModal(true)}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl border border-amber-300 bg-amber-50 text-amber-800 text-sm font-semibold hover:bg-amber-100 transition-colors cursor-pointer"
          >
            <RotateCcw className="w-4 h-4" /> Request Return
          </button>
        )}
        {!["PAYMENT_FAILED"].includes(order.status?.toUpperCase()) && (
          <Link
            href={`/order-tracking?order=${order.order_number || order.id}`}
            className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl border border-neutral-200 text-neutral-700 text-sm font-medium hover:bg-neutral-50 transition-colors"
          >
            <Truck className="w-4 h-4" /> Track Order
          </Link>
        )}
        <Link
          href={`/support?order=${encodeURIComponent(order.id)}`}
          className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl border border-neutral-200 text-neutral-700 text-sm font-medium hover:bg-neutral-50 transition-colors"
        >
          <LifeBuoy className="w-4 h-4" /> Get Help
        </Link>
        <Link
          href="/contact"
          className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl border border-neutral-200 text-neutral-700 text-sm font-medium hover:bg-neutral-50 transition-colors"
        >
          <PhoneCall className="w-4 h-4" /> Email Us
        </Link>
      </div>

      {/* Transaction details */}
      {(order.payment_txnid || order.payment_provider_id) && (
        <div className="border border-neutral-200 rounded-2xl p-5 bg-white mt-4">
          <h3 className="text-sm font-semibold mb-3 flex items-center gap-2">
            <CreditCard className="w-4 h-4 text-neutral-500" /> Payment Details
          </h3>
          <div className="space-y-2 text-sm">
            {order.payment_txnid && (
              <div className="flex items-center justify-between">
                <span className="text-neutral-500">Transaction ID</span>
                <span className="font-mono font-semibold text-neutral-800 text-xs">{order.payment_txnid}</span>
              </div>
            )}
            {order.payment_provider_id && order.payment_provider_id !== order.payment_txnid && (
              <div className="flex items-center justify-between">
                <span className="text-neutral-500">Provider Ref</span>
                <span className="font-mono font-semibold text-neutral-800 text-xs">{order.payment_provider_id}</span>
              </div>
            )}
            <div className="flex items-center justify-between">
              <span className="text-neutral-500">Method</span>
              <span className="font-medium text-neutral-700">
                {order.payment_method === "COD" ? "Cash on Delivery" : `Online Payment (${gatewayLabel(order.payment_provider)})`}
              </span>
            </div>
          </div>
        </div>
      )}

      {orderReturns.length > 0 && (
        <div className="border border-neutral-200 rounded-2xl p-5 bg-white mt-4">
          <h3 className="text-sm font-semibold mb-3 flex items-center gap-2">
            <RotateCcw className="w-4 h-4 text-neutral-500" /> Return Requests
          </h3>
          <div className="space-y-3">
            {orderReturns.map((rr) => {
              const rs = RETURN_STATUS_STYLES[rr.status?.toUpperCase()] || {
                bg: "bg-neutral-50",
                text: "text-neutral-700",
                border: "border-neutral-200",
                label: rr.status,
              };
              const reasonLabel =
                RETURN_REASONS.find((r) => r.value === rr.reason)?.label || rr.reason;
              return (
                <div
                  key={rr.id}
                  className="rounded-xl border border-neutral-200 bg-neutral-50/70 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3"
                >
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-semibold text-neutral-900">
                        {rr.return_number || rr.id.slice(0, 8)}
                      </span>
                      <span
                        className={`text-xs px-2.5 py-0.5 rounded-full border font-semibold ${rs.bg} ${rs.text} ${rs.border}`}
                      >
                        {rs.label}
                      </span>
                    </div>
                    <p className="text-sm font-medium text-neutral-900 mt-1">
                      {rr.product_name || "Item"} &times; {rr.qty}
                    </p>
                    <p className="text-xs text-neutral-500 mt-0.5">
                      {reasonLabel} &middot; Refund: {inr(rr.refund_amount)}
                      {rr.pickup_tracking ? ` · Pickup AWB: ${rr.pickup_tracking}` : ""}
                    </p>
                    {rr.resolution_note && (
                      <p className="text-xs text-neutral-600 mt-1">
                        Update: {rr.resolution_note}
                      </p>
                    )}
                  </div>
                  {rr.status?.toUpperCase() === "REQUESTED" && (
                    <button
                      type="button"
                      disabled={withdrawingId === rr.id}
                      onClick={async () => {
                        setWithdrawingId(rr.id);
                        try {
                          await storeApi.closeReturnRequest(rr.id);
                          toast.success("Return request withdrawn");
                          loadOrderReturns();
                        } catch (err: any) {
                          toast.error(err?.message || "Could not withdraw return request");
                        } finally {
                          setWithdrawingId(null);
                        }
                      }}
                      className="self-start sm:self-center shrink-0 px-3 py-1.5 rounded-lg border border-neutral-300 bg-white text-xs font-medium text-neutral-700 hover:bg-neutral-100 disabled:opacity-50"
                    >
                      {withdrawingId === rr.id ? "Withdrawing…" : "Withdraw"}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {showCancelModal && (
        <CancelModal
          order={order}
          onClose={() => setShowCancelModal(false)}
          onConfirm={handleCancel}
        />
      )}

      {showReturnModal && (
        <ReturnModal
          order={order}
          eligibleItems={eligibleReturnItems}
          onClose={() => setShowReturnModal(false)}
          onSubmitted={() => {
            setShowReturnModal(false);
            loadOrderReturns();
          }}
        />
      )}
    </div>
  );
}

/* ── Order Card ──────────────────────────────────────────────────────*/
function OrderCard({ order, onClick }: { order: OrderV2; onClick: () => void }) {
  const st = orderBadgeStyle(order);
  const firstItem = order.items?.[0];
  // WS7: never mirror the order id as a tracking number.
  const trackingNumber =
    order.tracking_number &&
    order.tracking_number !== order.id &&
    order.tracking_number !== order.order_number
      ? order.tracking_number
      : null;

  return (
    <button
      onClick={onClick}
      className="w-full text-left bg-white border border-neutral-200 rounded-2xl overflow-hidden hover:shadow-md hover:border-neutral-300 transition-all group"
    >
      <div className="px-5 py-3 bg-neutral-50 border-b border-neutral-100 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3 min-w-0">
          <span className="text-xs font-semibold text-neutral-500 uppercase tracking-wider truncate">
            {order.order_number || `#${order.id.slice(0, 8).toUpperCase()}`}
          </span>
          <span className="text-neutral-300 hidden sm:block">|</span>
          <span className="text-xs text-neutral-500 hidden sm:flex items-center gap-1 shrink-0">
            <Calendar className="w-3 h-3" />
            {formatDate(order.created_at)}
          </span>
        </div>
        <span
          className={`text-xs px-3 py-1 rounded-full border font-semibold shrink-0 ${st.bg} ${st.text} ${st.border}`}
        >
          {st.label}
        </span>
      </div>

      <div className="p-5 flex items-start gap-4">

        <div className="flex-1 min-w-0">
          <p className="font-medium text-sm leading-snug line-clamp-2">
            {firstItem?.product_name || "Order"}
            {(order.items?.length ?? 0) > 1 && (
              <span className="text-neutral-500">
                {" "}+{(order.items?.length ?? 1) - 1} more
              </span>
            )}
          </p>
          {(firstItem as any)?.variant_name && (
            <p className="text-xs text-neutral-500 mt-0.5">
              {(firstItem as any).variant_name}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-3 mt-2">
            <span className="text-base font-bold">{inr(order.total)}</span>
            {order.payment_method && (
              <span className="text-xs text-neutral-500 flex items-center gap-1">
                <CreditCard className="w-3 h-3" />
                {order.payment_method === "COD" ? "Cash on Delivery" : "Online"}
              </span>
            )}
          </div>
        </div>

        <div className="shrink-0 flex items-center text-neutral-400 group-hover:text-neutral-700 transition-colors mt-4">
          <ChevronRight className="w-5 h-5" />
        </div>
      </div>

      {trackingNumber && (
        <div className="px-5 pb-3">
          <p className="text-xs text-neutral-500 flex items-center gap-1.5">
            <Truck className="w-3.5 h-3.5" />
            Tracking:{" "}
            <span className="font-mono font-medium text-neutral-700">
              {trackingNumber}
            </span>
          </p>
        </div>
      )}
    </button>
  );
}

/* ── Main Page ───────────────────────────────────────────────────────*/
const STATUS_FILTERS = [
  { key: "all", label: "All" },
  { key: "on_the_way", label: "On the way" },
  { key: "delivered", label: "Delivered" },
  { key: "cancelled", label: "Cancelled" },
  { key: "returned", label: "Returned" },
] as const;

const TIME_FILTERS = [
  { key: "all", label: "All time" },
  { key: "30d", label: "Last 30 days" },
  { key: "6m", label: "Last 6 months" },
  { key: "2026", label: "2026" },
  { key: "older", label: "2025 & older" },
] as const;

const ON_THE_WAY = new Set(["CONFIRMED", "PROCESSING", "PACKED", "SHIPPED", "OUT_FOR_DELIVERY"]);

function matchesStatus(order: OrderV2, key: string): boolean {
  const s = (order.status || "").toUpperCase();
  switch (key) {
    case "all":
      return true;
    case "on_the_way":
      return ON_THE_WAY.has(s);
    case "delivered":
      return s === "DELIVERED";
    case "cancelled":
      return s === "CANCELLED" || s === "PAYMENT_FAILED";
    case "returned":
      return s === "RETURNED" || s === "REFUNDED";
    default:
      return true;
  }
}

function matchesTime(order: OrderV2, key: string): boolean {
  if (key === "all" || !order.created_at) return true;
  const t = Date.parse(order.created_at);
  if (!Number.isFinite(t)) return true;
  const now = Date.now();
  switch (key) {
    case "30d":
      return now - t <= 30 * 24 * 3600 * 1000;
    case "6m":
      return now - t <= 182 * 24 * 3600 * 1000;
    case "2026":
      return new Date(t).getFullYear() === 2026;
    case "older":
      return new Date(t).getFullYear() <= 2025;
    default:
      return true;
  }
}

export default function CustomerOrdersPage() {
  const { user, loading } = useAuth();
  const [orders, setOrders] = useState<OrderV2[]>([]);
  const [fetching, setFetching] = useState(false);
  const [error, setError] = useState("");
  const [selectedOrder, setSelectedOrder] = useState<OrderV2 | null>(null);
  // WS7: Flipkart-style order filters (search + status + time).
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [timeFilter, setTimeFilter] = useState<string>("all");

  const loadOrders = useCallback(() => {
    if (!user) return;
    setFetching(true);
    storeApi
      .listOrders({ page: 1, page_size: 50 })
      .then((data) => setOrders(data.items || []))
      .catch((err) =>
        setError(err instanceof Error ? err.message : "Failed to load orders")
      )
      .finally(() => setFetching(false));
  }, [user]);

  useEffect(() => {
    loadOrders();
  }, [loadOrders]);

  const handleCancelled = (id: string, updated: OrderV2) => {
    setOrders((prev) => prev.map((o) => (o.id === id ? updated : o)));
    if (selectedOrder?.id === id) setSelectedOrder(updated);
  };

  // WS7: client-side search + status + time filters over the loaded orders.
  const filteredOrders = orders.filter((o) => {
    if (!matchesStatus(o, statusFilter)) return false;
    if (!matchesTime(o, timeFilter)) return false;
    const q = search.trim().toLowerCase();
    if (!q) return true;
    const hay = [
      o.order_number,
      o.id,
      ...(o.items || []).map((i: any) => i.product_name),
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  });
  const filtersActive =
    search.trim() !== "" || statusFilter !== "all" || timeFilter !== "all";

  if (loading || (fetching && orders.length === 0)) {
    return (
      <div className="max-w-[900px] mx-auto px-4 sm:px-6 py-12">
        <div className="h-7 bg-neutral-100 rounded w-32 mb-8 animate-pulse" />
        <div className="space-y-4">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-28 bg-neutral-100 rounded-2xl animate-pulse" />
          ))}
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <div className="max-w-xl mx-auto px-4 py-24 text-center">
        <ShieldAlert className="w-16 h-16 text-neutral-400 mx-auto mb-6" />
        <h1 className="text-3xl font-semibold tracking-tight mb-3">
          Sign in to view orders
        </h1>
        <p className="text-neutral-500 mb-6">
          Your order history will appear here after you log in.
        </p>
        <Link
          href="/login?next=/account/orders"
          className="inline-flex items-center gap-2 h-12 px-8 bg-neutral-950 text-white rounded-full text-sm font-medium hover:bg-neutral-800"
        >
          <LogIn className="w-4 h-4" /> Log In
        </Link>
      </div>
    );
  }

  if (selectedOrder) {
    return (
      <OrderDetail
        order={selectedOrder}
        onBack={() => setSelectedOrder(null)}
        onCancelled={handleCancelled}
      />
    );
  }

  return (
    <div className="max-w-[900px] mx-auto px-4 sm:px-6 py-8">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">My Orders</h1>
          {orders.length > 0 && (
            <p className="text-neutral-500 text-sm mt-1">
              {filteredOrders.length} of {orders.length} order{orders.length !== 1 ? "s" : ""} shown
            </p>
          )}
        </div>
        <Link
          href="/shop"
          className="text-sm font-medium text-neutral-500 hover:text-neutral-950 transition-colors"
        >
          Continue Shopping →
        </Link>
      </div>

      {/* WS7: search + status + time filters */}
      {orders.length > 0 && (
        <div className="mb-6 space-y-3">
          <div className="relative">
            <Search className="w-4 h-4 absolute left-4 top-1/2 -translate-y-1/2 text-neutral-400 pointer-events-none" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search by order number or product name"
              aria-label="Search orders"
              className="w-full h-11 rounded-full border border-neutral-200 pl-11 pr-4 text-sm focus:outline-none focus:border-neutral-950"
            />
          </div>
          <div className="flex gap-2 overflow-x-auto no-scrollbar scroll-fade-x pb-1 snap-x" role="group" aria-label="Filter by status">
            {STATUS_FILTERS.map((f) => (
              <button
                key={f.key}
                onClick={() => setStatusFilter(f.key)}
                aria-pressed={statusFilter === f.key}
                className={`shrink-0 px-4 h-9 inline-flex items-center rounded-full border text-sm font-medium transition-colors snap-start ${
                  statusFilter === f.key
                    ? "border-neutral-950 bg-neutral-950 text-white"
                    : "border-neutral-200 text-neutral-600 hover:border-neutral-400"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>
          <div className="flex gap-2 overflow-x-auto no-scrollbar scroll-fade-x pb-1 snap-x" role="group" aria-label="Filter by time">
            {TIME_FILTERS.map((f) => (
              <button
                key={f.key}
                onClick={() => setTimeFilter(f.key)}
                aria-pressed={timeFilter === f.key}
                className={`shrink-0 px-3.5 h-8 inline-flex items-center rounded-full border text-xs font-medium transition-colors snap-start ${
                  timeFilter === f.key
                    ? "border-neutral-950 bg-neutral-950 text-white"
                    : "border-neutral-200 text-neutral-600 hover:border-neutral-400"
                }`}
              >
                {f.label}
              </button>
            ))}
          </div>
          {filtersActive && (
            <button
              onClick={() => {
                setSearch("");
                setStatusFilter("all");
                setTimeFilter("all");
              }}
              className="text-xs font-medium text-neutral-500 underline underline-offset-2"
            >
              Clear filters
            </button>
          )}
        </div>
      )}

      {error && (
        <div className="flex items-center gap-3 p-4 rounded-xl bg-red-50 border border-red-100 mb-6">
          <AlertTriangle className="w-5 h-5 text-red-500 shrink-0" />
          <p className="text-sm font-medium text-red-700 flex-1">{error}</p>
          <button
            onClick={loadOrders}
            className="text-xs font-semibold text-red-600 hover:text-red-800 underline shrink-0"
          >
            Retry
          </button>
        </div>
      )}

      {!error && orders.length === 0 && (
        <div className="text-center py-24">
          <Package className="w-20 h-20 text-neutral-200 mx-auto mb-6" />
          <h2 className="text-xl font-semibold mb-2">No orders yet</h2>
          <p className="text-neutral-500 mb-8">
            You haven&apos;t placed any orders yet. Start shopping!
          </p>
          <Link
            href="/shop"
            className="inline-flex items-center gap-2 h-12 px-8 bg-neutral-950 text-white rounded-full text-sm font-semibold hover:bg-neutral-800"
          >
            Shop Now
          </Link>
        </div>
      )}

      <div className="space-y-4">
        {filteredOrders.map((order) => (
          <OrderCard
            key={order.id}
            order={order}
            onClick={() => setSelectedOrder(order)}
          />
        ))}
      </div>

      {filtersActive && filteredOrders.length === 0 && (
        <div className="text-center py-16 border border-dashed border-neutral-200 rounded-3xl">
          <Search className="w-10 h-10 text-neutral-300 mx-auto mb-4" />
          <p className="font-medium text-neutral-900">No orders match your filters</p>
          <button
            onClick={() => {
              setSearch("");
              setStatusFilter("all");
              setTimeFilter("all");
            }}
            className="mt-4 h-10 px-6 inline-flex items-center gap-2 bg-neutral-950 text-white rounded-full text-xs font-semibold hover:bg-neutral-800"
          >
            <X className="w-3.5 h-3.5" /> Clear filters
          </button>
        </div>
      )}
    </div>
  );
}
