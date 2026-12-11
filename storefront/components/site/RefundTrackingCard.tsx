"use client";

import { CheckCircle2, Clock, AlertTriangle, RotateCcw } from "lucide-react";
import type { OrderV2, RefundStatusInfo } from "@/lib/store-api";
import { inr, formatDate } from "@/lib/format";

function formatShortDate(val?: string | null): string | null {
  if (!val) return null;
  const s = val.trim();
  if (!s) return null;
  const d = new Date(s.length <= 10 ? `${s}T00:00:00` : s);
  if (Number.isNaN(d.getTime())) return s;
  return d.toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

export function getRefundBadgeStyle(refund?: RefundStatusInfo | null): {
  bg: string;
  text: string;
  border: string;
  dot: string;
  label: string;
} {
  const rst = (refund?.refund_status || "PENDING").toUpperCase();
  if (rst === "SUCCESS") {
    return {
      bg: "bg-emerald-50",
      text: "text-emerald-800",
      border: "border-emerald-200",
      dot: "bg-emerald-500",
      label: "Refund Credited",
    };
  }
  if (rst === "ONHOLD") {
    return {
      bg: "bg-amber-50",
      text: "text-amber-800",
      border: "border-amber-200",
      dot: "bg-amber-500",
      label: "Refund On Hold",
    };
  }
  if (rst === "FAILED" || rst === "CANCELLED") {
    return {
      bg: "bg-red-50",
      text: "text-red-700",
      border: "border-red-200",
      dot: "bg-red-500",
      label: rst === "FAILED" ? "Refund Failed" : "Refund Cancelled",
    };
  }
  return {
    bg: "bg-amber-50",
    text: "text-amber-800",
    border: "border-amber-200",
    dot: "bg-amber-500",
    label: "Refund Pending",
  };
}

export default function RefundTrackingCard({ order }: { order: OrderV2 }) {
  const refund = order.refund_details;
  const status = (refund?.refund_status || "PENDING").toUpperCase();
  const amount = refund?.refund_amount ?? order.total;
  const eta = formatShortDate(refund?.estimated_by);
  const badge = getRefundBadgeStyle(refund);

  const isSuccess = status === "SUCCESS";
  const isError = status === "FAILED" || status === "CANCELLED";

  const Icon = isSuccess
    ? CheckCircle2
    : isError
      ? AlertTriangle
      : status === "ONHOLD"
        ? RotateCcw
        : Clock;

  const heading = isSuccess
    ? `Refund of ${inr(amount)} processed`
    : isError
      ? `Refund of ${inr(amount)} ${status.toLowerCase()}`
      : status === "ONHOLD"
        ? `Refund of ${inr(amount)} is on hold`
        : `Full refund of ${inr(amount)} — Pending with bank`;

  const subtitle = isSuccess
    ? refund?.refund_arn
      ? `Processed by your payment partner. Bank ARN: ${refund.refund_arn}.`
      : "Processed by your payment partner and credited to your original payment method."
    : isError
      ? refund?.status_description ||
        "The refund could not be completed automatically. Please contact ELEKTRIX support for immediate help."
      : status === "ONHOLD"
        ? refund?.status_description ||
          "Your refund is temporarily on hold with the bank or payment gateway."
        : eta
          ? `Refund sent to the bank for processing. It should be processed by ${eta}.`
          : "Refund sent to the bank for processing. Typically credited within 5–7 business days.";

  return (
    <div className={`rounded-2xl border p-4 sm:p-5 ${badge.bg} ${badge.border}`}>
      <div className="flex items-start gap-3">
        <Icon className={`w-5 h-5 shrink-0 mt-0.5 ${badge.text}`} />
        <div className="flex-1 min-w-0">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className={`text-sm font-semibold ${badge.text}`}>{heading}</p>
            <span
              className={`inline-flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full border bg-white/80 ${badge.text} ${badge.border}`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${badge.dot}`} />
              {badge.label}
            </span>
          </div>
          <p className="text-xs text-neutral-700 mt-1 leading-relaxed">{subtitle}</p>

          {(refund?.refund_id ||
            refund?.cf_refund_id ||
            refund?.refund_arn ||
            refund?.created_at ||
            refund?.processed_at ||
            refund?.status_description) && (
            <div className="mt-3 pt-3 border-t border-black/10 grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1.5 text-xs">
              {refund?.status_description && (
                <div className="flex items-center justify-between sm:justify-start sm:gap-2">
                  <span className="text-neutral-500">Gateway status:</span>
                  <span className="font-medium text-neutral-900">{refund.status_description}</span>
                </div>
              )}
              {eta && !isSuccess && !isError && (
                <div className="flex items-center justify-between sm:justify-start sm:gap-2">
                  <span className="text-neutral-500">Expected by:</span>
                  <span className="font-semibold text-neutral-900">{eta}</span>
                </div>
              )}
              {refund?.refund_arn && (
                <div className="flex items-center justify-between sm:justify-start sm:gap-2">
                  <span className="text-neutral-500">Bank ARN:</span>
                  <span className="font-mono font-semibold text-neutral-900">{refund.refund_arn}</span>
                </div>
              )}
              {refund?.refund_id && (
                <div className="flex items-center justify-between sm:justify-start sm:gap-2">
                  <span className="text-neutral-500">Refund ID:</span>
                  <span className="font-mono text-neutral-800">{refund.refund_id}</span>
                </div>
              )}
              {refund?.cf_refund_id && (
                <div className="flex items-center justify-between sm:justify-start sm:gap-2">
                  <span className="text-neutral-500">Cashfree Ref:</span>
                  <span className="font-mono text-neutral-800">{refund.cf_refund_id}</span>
                </div>
              )}
              {refund?.processed_at ? (
                <div className="flex items-center justify-between sm:justify-start sm:gap-2">
                  <span className="text-neutral-500">Processed on:</span>
                  <span className="text-neutral-800">{formatDate(refund.processed_at)}</span>
                </div>
              ) : refund?.created_at ? (
                <div className="flex items-center justify-between sm:justify-start sm:gap-2">
                  <span className="text-neutral-500">Initiated on:</span>
                  <span className="text-neutral-800">{formatDate(refund.created_at)}</span>
                </div>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
