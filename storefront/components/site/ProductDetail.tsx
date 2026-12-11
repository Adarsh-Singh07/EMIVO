"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { useRouter, usePathname } from "next/navigation";
import {
  X,
  ShoppingBag,
  Zap,
  Heart,
  RefreshCw,
  Share2,
  Truck,
  ShieldCheck,
  RotateCcw,
  Minus,
  Plus,
  Check,
  ChevronRight,
  Loader2,
  Star,
  Store,
  Bell,
  CheckCircle2,
  MessageCircle,
  ArrowUpRight,
} from "lucide-react";
import type { StoreSellerOffer } from "@/lib/products";
import PincodeChecker from "./PincodeChecker";
import ProductCard from "./ProductCard";
import ProductReviews from "./ProductReviews";
import ProductOffers from "./ProductOffers";
import BankOfferBadge from "./BankOfferBadge";
import FlashSaleCountdown from "./FlashSaleCountdown";
import { useCart } from "./CartProvider";
import { useWishlist } from "@/lib/wishlist-context";
import { COMPARE_MAX, toggleCompare, useCompareIds, pushRecent } from "@/lib/compare";
import { useAuth } from "@/lib/auth-context";
import { toast } from "sonner";
import { inr } from "@/lib/format";
import { track, itemParams } from "@/lib/analytics";
import { type Product } from "@/lib/products";
import { storeApi } from "@/lib/store-api";

const TABS = [
  { id: "description", label: "Description" },
  { id: "specs", label: "Specifications" },
] as const;

type TabId = (typeof TABS)[number]["id"];

export default function ProductDetail({
  product,
  related,
}: {
  product: Product;
  related: Product[];
}) {
  const router = useRouter();
  const pathname = usePathname();
  const { add } = useCart();
  const { user } = useAuth();
  const wishlist = useWishlist();
  const compareIds = useCompareIds();

  useEffect(() => {
    // Next.js client-side router caches payloads. Force a refresh on mount
    // so if the user hits the browser Back button after checkout, they see accurate stock.
    router.refresh();
  }, [router]);

  // view_item — product detail viewed (fires only when analytics is configured).
  useEffect(() => {
    track("view_item", itemParams({
      id: product.id,
      name: product.name,
      brand: product.brand,
      price: product.price,
      category: product.categoryName || product.category,
    }));
  }, [product.id, product.name, product.brand, product.price, product.categoryName, product.category]);

  const [activeImg, setActiveImg] = useState(0);
  const [lightboxOpen, setLightboxOpen] = useState(false);
  const [touchStart, setTouchStart] = useState<number | null>(null);
  const [touchEnd, setTouchEnd] = useState<number | null>(null);
  // Broken-image fallback (WS2): a dead image URL renders a neutral
  // placeholder tile, never a black/broken block.
  const [brokenImgs, setBrokenImgs] = useState<Set<number>>(new Set());
  const markBroken = (i: number) =>
    setBrokenImgs((prev) => {
      if (prev.has(i)) return prev;
      const next = new Set(prev);
      next.add(i);
      return next;
    });

  // Description may be WYSIWYG HTML (admin editor) or markdown (imported /
  // AI-generated copy: #, ###, **bold**, - bullets). Convert markdown first,
  // then sanitize with DOMPurify (client-side — it needs a DOM). Raw text or
  // HTML is never injected on any render path.
  const [safeDescription, setSafeDescription] = useState("");
  useEffect(() => {
    let cancelled = false;
    if (product.description) {
      Promise.all([import("dompurify"), import("marked")]).then(([pur, mk]) => {
        if (cancelled) return;
        const html = mk.marked.parse(product.description!, { async: false, breaks: true });
        setSafeDescription(pur.default.sanitize(html));
      });
    } else {
      setSafeDescription("");
    }
    return () => {
      cancelled = true;
    };
  }, [product.description]);

  const onTouchStart = (e: React.TouchEvent) => setTouchStart(e.targetTouches[0].clientX);
  const onTouchMove = (e: React.TouchEvent) => setTouchEnd(e.targetTouches[0].clientX);
  const onTouchEndHandler = () => {
    if (!touchStart || !touchEnd) return;
    const dist = touchStart - touchEnd;
    const isLeftSwipe = dist > 50;
    const isRightSwipe = dist < -50;
    const n = images.length;
    if (isLeftSwipe) setActiveImg((v) => (v + 1) % n);
    if (isRightSwipe) setActiveImg((v) => (v - 1 + n) % n);
    setTouchStart(null);
    setTouchEnd(null);
  };
  const [variantIdx, setVariantIdx] = useState<number | null>(null);
  const [qty, setQty] = useState(1);
  const [tab, setTab] = useState<TabId>("description");
  const [adding, setAdding] = useState(false);
  const [buying, setBuying] = useState(false);

  // Reset per-product state on client-side navigation between products.
  useEffect(() => {
    setActiveImg(0);
    setVariantIdx(null);
    setQty(1);
    setTab("description");
    setBrokenImgs(new Set());
    if (product.sellers && product.sellers.length > 0) {
      setSelectedSeller(product.sellers.find((s) => s.in_stock) || product.sellers[0]);
    } else {
      setSelectedSeller(null);
    }
  }, [product.id]);

  const [orderedOrderId, setOrderedOrderId] = useState<string | null>(null);
  useEffect(() => {
    if (user) {
      import("@/lib/store-api").then(({ storeApi }) => {
        storeApi.listOrders({ page: 1, page_size: 50 }).then((res) => {
          for (const order of (res.items || [])) {
            if (["PENDING", "CONFIRMED", "PROCESSING", "PACKED", "SHIPPED", "OUT_FOR_DELIVERY"].includes(order.status?.toUpperCase() || "")) {
              if (order.items?.some((i: any) => i.product_id === product.id)) {
                setOrderedOrderId(order.order_number || order.id);
                break;
              }
            }
          }
        }).catch(() => {}); // silent fail
      });
    }
  }, [user, product.id]);

  // Recently-viewed tracker.
  useEffect(() => {
    pushRecent({
      id: product.id,
      slug: product.slug,
      name: product.name,
      img: product.img,
      price: product.price,
    });
  }, [product.id, product.slug, product.name, product.img, product.price]);

  const hasVariants = (product.variants?.length ?? 0) > 0;
  const selectedVariant = hasVariants && variantIdx != null ? product.variants![variantIdx] : null;
  const [selectedSeller, setSelectedSeller] = useState<StoreSellerOffer | null>(() => {
    if (product.sellers && product.sellers.length > 0) {
      return product.sellers.find((s) => s.in_stock) || product.sellers[0];
    }
    return null;
  });
  const [sellersModalOpen, setSellersModalOpen] = useState(false);

  const displayPrice = selectedVariant
    ? selectedVariant.price
    : (selectedSeller ? selectedSeller.price : product.price);
  const displayMrp = (selectedSeller?.mrp && selectedSeller.mrp > displayPrice) ? selectedSeller.mrp : product.mrp;
  const displayDiscount = selectedSeller ? selectedSeller.discount_percent : product.discount;

  const stockAvailable = product.stockAvailable;
  const isComingSoon = product.status === "COMING_SOON";
  const outOfStock = !isComingSoon && (!product.inStock || stockAvailable === 0);
  const lowStock = !outOfStock && stockAvailable != null && stockAvailable > 0 && stockAvailable <= 5;
  const maxQty = stockAvailable != null && stockAvailable > 0 ? stockAvailable : 10;

  const images = useMemo(() => {
    const isImageUrl = (u: string) => !/\.(mp4|webm|mov|m4v)(\?|#|$)/i.test(u);
    const list = (product.images.length > 0 ? product.images : [product.img]).filter(
      (u) => u && isImageUrl(u)
    );
    return list.length > 0 ? list : [product.img];
  }, [product.images, product.img]);

  const wished = wishlist.has(product.id);
  const comparing = compareIds.includes(product.id);

  // Back-in-stock alert (WhatsApp + Email)
  const userHasRealEmail = Boolean(
    user?.email && !user.email.trim().toLowerCase().endsWith("@users.elektrix.in")
  );
  const [notifyPhone, setNotifyPhone] = useState(user?.phone?.replace(/\D/g, "").slice(-10) || "");
  const [notifyEmail, setNotifyEmail] = useState(userHasRealEmail && user?.email ? user.email : "");
  const [notifyLoading, setNotifyLoading] = useState(false);
  const [notifySuccess, setNotifySuccess] = useState(false);
  const [notifyViaBoth, setNotifyViaBoth] = useState(false);

  useEffect(() => {
    if (user?.phone && !notifyPhone) {
      setNotifyPhone(user.phone.replace(/\D/g, "").slice(-10));
    }
    if (user?.email && !user.email.trim().toLowerCase().endsWith("@users.elektrix.in") && !notifyEmail) {
      setNotifyEmail(user.email);
    }
  }, [user, notifyPhone, notifyEmail]);

  const cleanRealEmail = (val: string): string | undefined => {
    const trimmed = val.trim().toLowerCase();
    if (!trimmed) return undefined;
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) return undefined;
    if (trimmed.endsWith("@users.elektrix.in")) return undefined;
    return trimmed;
  };

  const handleNotifyMe = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = notifyPhone.replace(/\D/g, "").slice(-10);
    if (!clean || clean.length < 10) {
      toast.error("Please enter a valid 10-digit mobile number");
      return;
    }
    const rawEmail = notifyEmail.trim();
    const resolvedEmail = cleanRealEmail(rawEmail);
    if (rawEmail && !resolvedEmail) {
      toast.error("Please enter a valid personal email address");
      return;
    }
    setNotifyLoading(true);
    try {
      await storeApi.subscribeStockAlert(
        product.id,
        clean,
        resolvedEmail,
        resolvedEmail ? "both" : "whatsapp"
      );
      setNotifyViaBoth(Boolean(resolvedEmail));
      setNotifySuccess(true);
      toast.success(
        resolvedEmail
          ? "Subscribed! We'll notify you on WhatsApp & email when stock returns."
          : "Subscribed! We'll message you on WhatsApp when stock returns."
      );
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : "Failed to set up stock alert";
      toast.error(msg);
    } finally {
      setNotifyLoading(false);
    }
  };

  const handleWhatsAppPriorityClick = () => {
    const clean = notifyPhone.replace(/\D/g, "").slice(-10);
    if (clean.length === 10) {
      const resolvedEmail = cleanRealEmail(notifyEmail);
      storeApi
        .subscribeStockAlert(product.id, clean, resolvedEmail, resolvedEmail ? "both" : "whatsapp")
        .then(() => {
          setNotifyViaBoth(Boolean(resolvedEmail));
          setNotifySuccess(true);
        })
        .catch(() => {
          // Opening WhatsApp chat still works cleanly even if background call fails
        });
    }
  };

  const addToCart = async () => {
    if (outOfStock) return;
    setAdding(true);
    const ok = await add({
      id: product.id,
      name: product.name,
      brand: product.brand,
      price: displayPrice,
      mrp: displayMrp,
      img: product.img,
      variantId: selectedVariant?.id,
      sellerId: selectedSeller?.seller_id,
      sellerName: selectedSeller?.seller_name,
    });
    if (ok) toast.success("Added to cart");
    setAdding(false);
    return ok;
  };

  const buyNow = () => {
    if (outOfStock) return;
    setBuying(true);
    // Buy Now checks out ONLY this product — it does not touch the cart.
    // The /checkout page reads `buyNow`/`variant` and places a single-item
    // order; the buyer's saved cart stays intact.
    const qs = new URLSearchParams({ buyNow: product.id });
    if (selectedVariant?.id) qs.set("variant", selectedVariant.id);
    router.push(`/checkout?${qs.toString()}`);
    setBuying(false);
  };

  const handleWishlist = async () => {
    if (!user) {
      router.push(`/login?next=${encodeURIComponent(pathname || "/")}`);
      return;
    }
    try {
      const result = await wishlist.toggle(product.id);
      toast.success(result === "added" ? "Added to wishlist" : "Removed from wishlist");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not update wishlist");
    }
  };

  const handleCompare = () => {
    const wasIn = compareIds.includes(product.id);
    const { ids } = toggleCompare(product.id);
    if (!wasIn && ids.includes(product.id)) {
      toast.success("Added to compare");
      if (ids.length >= COMPARE_MAX) toast.info(`Compare holds up to ${COMPARE_MAX} products`);
    } else if (wasIn && !ids.includes(product.id)) {
      toast.success("Removed from compare");
    } else {
      toast.error(`You can compare up to ${COMPARE_MAX} products`);
    }
  };

  return (
    <div className="max-w-[1400px] mx-auto px-4 sm:px-6 lg:px-8 py-8">
      <nav className="text-xs sm:text-sm text-neutral-500 mb-6 flex items-center gap-1 overflow-x-auto whitespace-nowrap no-scrollbar">
        <Link href="/">Home</Link> <ChevronRight className="w-3 h-3" />
        <Link href="/shop" className="hover:text-neutral-900">
          Shop
        </Link>{" "}
        <ChevronRight className="w-3 h-3" />
        <Link
          href={`/shop?category=${product.category}`}
          className="capitalize hover:text-neutral-900"
        >
          {product.categoryName || product.category}
        </Link>{" "}
        <ChevronRight className="w-3 h-3" />
        <span className="text-neutral-900">{product.name}</span>
      </nav>

      <div className="grid lg:grid-cols-2 gap-10">
        {/* Gallery */}
        <div className="min-w-0 flex flex-col-reverse sm:flex-row gap-4">
          <div className="flex sm:flex-col gap-3 overflow-x-auto sm:overflow-x-visible pb-2 sm:pb-0 no-scrollbar snap-x snap-mandatory">
            {images.map((src, i) => (
              <button
                key={`${src}-${i}`}
                onClick={() => setActiveImg(i)}
                className={`relative w-20 h-20 shrink-0 rounded-xl overflow-hidden border-2 snap-center transition-all ${
                  activeImg === i
                    ? "border-neutral-950"
                    : "border-transparent opacity-70 hover:opacity-100"
                }`}
                aria-label={`View image ${i + 1}`}
              >
                {brokenImgs.has(i) ? (
                  <span className="absolute inset-0 grid place-items-center bg-neutral-100 text-[9px] text-neutral-700 px-1 text-center leading-tight">
                    {product.name.slice(0, 18)}
                  </span>
                ) : (
                  <Image src={src} alt={`${product.name} — image ${i + 1}`} fill sizes="80px" className="object-contain p-1" onError={() => markBroken(i)} />
                )}
              </button>
            ))}
          </div>
          <div 
            className="relative flex-1 aspect-square rounded-3xl overflow-hidden bg-white border border-neutral-100 cursor-zoom-in"
            onClick={() => setLightboxOpen(true)}
            onTouchStart={onTouchStart}
            onTouchMove={onTouchMove}
            onTouchEnd={onTouchEndHandler}
          >
            {brokenImgs.has(activeImg) ? (
              <span className="absolute inset-0 grid place-items-center bg-neutral-100 text-sm text-neutral-700 px-6 text-center">
                {product.name}
              </span>
            ) : (
              <Image
                src={images[activeImg] || product.img}
                alt={product.name}
                fill
                priority
                sizes="(max-width: 1024px) 100vw, 50vw"
                className="object-contain p-4"
                onError={() => markBroken(activeImg)}
              />
            )}
            {product.discount > 0 && !selectedVariant && (
              <span className="absolute top-4 left-4 bg-green-700 text-white text-xs font-semibold px-3 py-1.5 rounded-full">
                {product.discount}% OFF
              </span>
            )}
          </div>
        </div>

        {/* Details — min-w-0 stops the w-max trust marquee from stretching
            this grid item (and every CTA inside it) past the viewport */}
        <div className="min-w-0">
          <p className="text-[15px] uppercase tracking-[0.15em] text-neutral-500 font-medium">
            {product.brand}
          </p>
          <h1 className="text-2xl sm:text-3xl font-semibold tracking-tight mt-2 break-words">{product.name}</h1>

          {/* Live rating summary (honest — only shown when verified reviews exist; otherwise "Be the first to try") */}
          {typeof product.rating === "number" && product.rating > 0 && !!product.reviews && product.reviews > 0 ? (
            <button
              type="button"
              onClick={() => document.getElementById("reviews")?.scrollIntoView({ behavior: "smooth", block: "start" })}
              className="mt-3 inline-flex items-center gap-2 text-sm"
              aria-label={`Rated ${product.rating} out of 5 from ${product.reviews} reviews — jump to reviews`}
            >
              <span className="inline-flex items-center gap-0.5">
                {[1, 2, 3, 4, 5].map((n) => (
                  <Star
                    key={n}
                    className={`w-4 h-4 ${
                      n <= Math.round(product.rating!)
                        ? "fill-amber-400 text-amber-400"
                        : "text-neutral-300"
                    }`}
                  />
                ))}
              </span>
              <span className="font-semibold">{product.rating.toFixed(1)}</span>
              <span className="text-neutral-500 underline underline-offset-2">
                {product.reviews} review{product.reviews === 1 ? "" : "s"}
              </span>
            </button>
          ) : (
            <div className="mt-3 inline-flex items-center gap-2 text-xs text-neutral-500">
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-neutral-100 text-neutral-700 font-medium">
                <Star className="w-3.5 h-3.5 text-neutral-400" />
                Be the first to try
              </span>
            </div>
          )}

          <div className="flex flex-wrap items-end gap-x-3 gap-y-1 mt-5">
            <span className="text-3xl font-semibold">{inr(displayPrice)}</span>
            {product.mrp > displayPrice && (
              <span className="text-neutral-500 line-through text-lg">{inr(product.mrp)}</span>
            )}
            {!selectedVariant && product.discount > 0 && (
              <span className="text-green-700 text-sm font-medium mb-1">
                {product.discount}% off
              </span>
            )}
          </div>
          {!selectedVariant && product.onOffer && (
            <div className="mt-1">
              <span className="inline-flex items-center gap-1.5 rounded bg-amber-50 px-2 py-1 text-xs font-bold text-amber-700 border border-amber-200/50">
                <Star className="w-3 h-3 fill-amber-500 text-amber-500" />
                {product.offerName || "Festival Offer"} Active
              </span>
            </div>
          )}

          {/* Flash sale countdown */}
          {!selectedVariant && product.isFlashSale && product.offerEndsAt && (
            <FlashSaleCountdown endsAt={product.offerEndsAt} />
          )}

          {/* Bank card offers eligible for this product */}
          {!selectedVariant && <BankOfferBadge productId={product.id} />}

          {/* Stock badge */}
          <p className="mt-2">
            {outOfStock ? (
              <span className="inline-flex items-center gap-1.5 text-sm font-medium text-red-600">
                <span className="w-2 h-2 rounded-full bg-red-500" /> Out of stock
              </span>
            ) : lowStock ? (
              <span className="inline-flex items-center gap-1.5 text-sm font-medium text-amber-700">
                <span className="w-2 h-2 rounded-full bg-amber-500" /> Only {stockAvailable} left
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 text-sm font-medium text-green-700">
                <span className="w-2 h-2 rounded-full bg-green-500" /> In stock
              </span>
            )}
          </p>
          <p className="text-sm text-neutral-500 mt-1">
            Inclusive of all taxes
          </p>

          {/* Amazon / Flipkart Multi-Seller Buy-Box Bar */}
          <div className="mt-4 p-3.5 rounded-2xl bg-neutral-50/90 border border-neutral-200/90 space-y-2.5">
            <div className="flex items-center justify-between flex-wrap gap-2 text-sm">
              <div className="flex items-center gap-1.5">
                <span className="text-neutral-500 text-xs uppercase tracking-wider font-medium">Sold by:</span>
                <button
                  type="button"
                  onClick={() => setSellersModalOpen(true)}
                  className="font-semibold text-neutral-900 hover:text-black hover:underline flex items-center gap-1.5 transition-colors"
                  title="Click to view seller details"
                >
                  <span>{selectedSeller ? selectedSeller.seller_name : (product.sellerName || "Apana Enterprises")}</span>
                  {((selectedSeller ? selectedSeller.rating : (product.sellerRating ?? 0)) > 0 &&
                    (selectedSeller ? selectedSeller.rating_count : 0) > 0) ? (
                    <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md bg-amber-100 text-amber-900 font-bold text-xs">
                      <Star className="w-3 h-3 fill-amber-500 text-amber-500" />
                      {(selectedSeller ? selectedSeller.rating : (product.sellerRating ?? 0)).toFixed(1)}
                    </span>
                  ) : (
                    <span className="px-1.5 py-0.5 rounded-md bg-emerald-50 text-emerald-700 border border-emerald-200 font-medium text-[11px]">
                      Verified Seller
                    </span>
                  )}
                </button>
              </div>

              <div className="flex items-center gap-1.5 text-xs text-neutral-600 font-medium">
                <Truck className="w-4 h-4 text-neutral-700 shrink-0" />
                <span>
                  Delivery in {selectedSeller ? selectedSeller.estimated_delivery_days : (product.sellerDeliveryDays ?? 2)} days
                  {selectedSeller?.city ? ` (${selectedSeller.city})` : ""}
                </span>
              </div>
            </div>

            {/* Direct Seller Switcher Dropdown */}
            {product.sellers && product.sellers.length > 1 && (
              <div className="pt-2 border-t border-neutral-200/70 space-y-1.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-neutral-700">Choose Seller:</span>
                  <button
                    type="button"
                    onClick={() => setSellersModalOpen(true)}
                    className="font-semibold text-blue-600 hover:text-blue-800 hover:underline text-[11px]"
                  >
                    Compare all ({product.sellers.length}) &rarr;
                  </button>
                </div>
                <select
                  value={selectedSeller?.seller_id || product.sellers[0]?.seller_id}
                  onChange={(e) => {
                    const found = product.sellers?.find((s) => s.seller_id === e.target.value);
                    if (found) setSelectedSeller(found);
                  }}
                  className="w-full rounded-xl border border-neutral-300 bg-white px-3 py-2 text-xs font-semibold text-neutral-900 focus:outline-none focus:ring-2 focus:ring-neutral-900 cursor-pointer shadow-sm"
                >
                  {product.sellers.map((s) => (
                    <option key={s.seller_id} value={s.seller_id}>
                      {s.seller_name} · Delivery in {s.estimated_delivery_days} days · {inr(s.price)}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* Highlights, high on the PDP (owner spec WS2) */}
          {product.highlights.length > 0 && (
            <ul className="mt-4 space-y-1.5">
              {product.highlights.slice(0, 5).map((h) => (
                <li key={h} className="flex items-start gap-2 text-sm text-neutral-700">
                  <Check className="w-4 h-4 mt-0.5 text-green-700 shrink-0" />
                  {h}
                </li>
              ))}
            </ul>
          )}

          {/* Available offers under the price (Myntra/AJIO pattern, WS3) */}
          {!selectedVariant && <ProductOffers />}

          <PincodeChecker
            originPincode={selectedSeller?.pincode || "841508"}
            sellerName={selectedSeller?.seller_name || product.sellerName || "Apana Enterprises"}
          />

          {/* Variant selector */}
          {hasVariants && (
            <div className="mt-6">
              <p className="text-sm font-medium mb-2">
                Variant:{" "}
                <span className="font-normal text-neutral-500">{selectedVariant?.name || "Standard"}</span>
              </p>
              <div className="flex flex-wrap gap-2">
                <button
                  onClick={() => setVariantIdx(null)}
                  className={`h-10 px-4 rounded-full border text-sm font-medium transition-all ${
                    variantIdx == null
                      ? "border-neutral-950 ring-1 ring-neutral-950"
                      : "border-neutral-200 hover:border-neutral-400"
                  }`}
                >
                  Standard · {inr(product.price)}
                </button>
                {product.variants!.map((v, i) => (
                  <button
                    key={v.id}
                    onClick={() => setVariantIdx(i)}
                    className={`h-10 px-4 rounded-full border text-sm font-medium transition-all ${
                      variantIdx === i
                        ? "border-neutral-950 ring-1 ring-neutral-950"
                        : "border-neutral-200 hover:border-neutral-400"
                    }`}
                  >
                    {v.name} · {inr(v.price)}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Qty + CTAs */}
          <div className="flex items-center gap-3 mt-7">
            <div className="inline-flex items-center border border-neutral-200 rounded-full">
              <button
                onClick={() => setQty((q) => Math.max(1, q - 1))}
                className="p-3 hover:bg-neutral-100 rounded-l-full"
                aria-label="Decrease quantity"
              >
                <Minus className="w-4 h-4" />
              </button>
              <span className="px-4 text-sm font-medium">{qty}</span>
              <button
                onClick={() =>
                  setQty((q) => {
                    if (q + 1 > maxQty) {
                      toast.error(
                        stockAvailable != null ? `Only ${stockAvailable} available` : "Quantity limit reached"
                      );
                      return q;
                    }
                    return q + 1;
                  })
                }
                disabled={outOfStock || qty >= maxQty}
                className="p-3 hover:bg-neutral-100 rounded-r-full disabled:opacity-40 disabled:cursor-not-allowed"
                aria-label="Increase quantity"
              >
                <Plus className="w-4 h-4" />
              </button>
            </div>

            {outOfStock && <span className="text-sm font-medium text-red-600">Out of stock</span>}
          </div>

          {/* CTAs or Notify Me When Out of Stock */}
          {outOfStock ? (
            <div className="mt-6 rounded-2xl border border-neutral-200 bg-white p-4 sm:p-5">
              <div className="flex items-start gap-2.5">
                <Bell className="w-4 h-4 text-neutral-900 mt-0.5 shrink-0" />
                <div>
                  <h3 className="font-semibold text-neutral-950 text-sm sm:text-base leading-snug">
                    Notify when back in stock
                  </h3>
                  <p className="text-xs sm:text-sm text-neutral-600 mt-0.5">
                    Request a restock alert on WhatsApp chat, or subscribe with mobile and email below.
                  </p>
                </div>
              </div>

              {/* Priority CTA: Direct WhatsApp Chat Request */}
              <a
                href={`https://wa.me/918092024066?text=${encodeURIComponent(
                  `Hi ELEKTRIX, please notify me when ${product.name} is back in stock!`
                )}`}
                target="_blank"
                rel="noopener noreferrer"
                onClick={handleWhatsAppPriorityClick}
                className="mt-4 w-full h-11 px-4 rounded-xl bg-[#166534] hover:bg-[#14532d] text-white text-sm font-semibold inline-flex items-center justify-center gap-2 transition-colors"
              >
                <MessageCircle className="w-4 h-4 shrink-0" />
                <span>Request restock alert on WhatsApp</span>
                <ArrowUpRight className="w-4 h-4 shrink-0" />
              </a>

              <div className="mt-4 pt-4 border-t border-neutral-200">
                <p className="text-xs font-medium text-neutral-700 mb-2.5">
                  Or subscribe for automatic WhatsApp &amp; email alerts
                </p>

                {notifySuccess ? (
                  <div className="flex items-center gap-2.5 text-emerald-900 bg-emerald-50 border border-emerald-200 rounded-xl p-3 text-sm font-medium">
                    <CheckCircle2 className="w-4 h-4 text-emerald-700 shrink-0" />
                    <span>
                      {notifyViaBoth
                        ? "Alert saved. We'll notify you on WhatsApp and email as soon as stock returns."
                        : "Alert saved. We'll message you on WhatsApp as soon as stock returns."}
                    </span>
                  </div>
                ) : (
                  <form onSubmit={handleNotifyMe} className="space-y-2.5">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <div className="relative">
                        <span className="absolute left-3.5 top-1/2 -translate-y-1/2 text-neutral-700 text-sm font-semibold">
                          +91
                        </span>
                        <input
                          type="tel"
                          inputMode="numeric"
                          aria-label="Mobile number for restock alert"
                          value={notifyPhone}
                          onChange={(e) => setNotifyPhone(e.target.value.replace(/\D/g, "").slice(0, 10))}
                          placeholder="10-digit mobile number"
                          className="w-full h-10 pl-12 pr-3 bg-white border border-neutral-300 rounded-xl text-sm text-neutral-950 placeholder:text-neutral-500 focus:outline-none focus:ring-2 focus:ring-neutral-950"
                        />
                      </div>
                      <input
                        type="email"
                        aria-label="Email address for restock alert"
                        value={notifyEmail}
                        onChange={(e) => setNotifyEmail(e.target.value)}
                        placeholder="Email for mail alert (optional)"
                        className="w-full h-10 px-3.5 bg-white border border-neutral-300 rounded-xl text-sm text-neutral-950 placeholder:text-neutral-500 focus:outline-none focus:ring-2 focus:ring-neutral-950"
                      />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <button
                        type="submit"
                        disabled={notifyLoading || notifyPhone.length < 10}
                        className="h-10 px-5 bg-neutral-950 text-white rounded-xl text-sm font-semibold hover:bg-neutral-800 disabled:opacity-50 transition-colors inline-flex items-center justify-center gap-2"
                      >
                        {notifyLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Bell className="w-4 h-4" />}
                        {notifyEmail.trim() ? "Notify via WhatsApp & Email" : "Notify via WhatsApp"}
                      </button>
                      {user && !userHasRealEmail && !notifyEmail.trim() && (
                        <Link
                          href="/account/profile?setup=email"
                          className="text-xs font-medium text-neutral-700 underline underline-offset-2 hover:text-neutral-950"
                        >
                          Add email to your profile
                        </Link>
                      )}
                    </div>
                  </form>
                )}
              </div>
            </div>
          ) : (
            <div className="flex flex-row gap-2 sm:gap-4 mt-6">
              {orderedOrderId ? (
                <Link
                  href={`/order-tracking?order=${orderedOrderId}`}
                  className="min-w-0 flex-1 h-12 sm:h-14 inline-flex items-center justify-center gap-2 bg-neutral-950 text-white rounded-xl sm:rounded-2xl text-sm sm:text-base font-semibold hover:bg-neutral-800 transition-colors shadow-sm"
                >
                  <Truck className="w-4 h-4 sm:w-5 sm:h-5" /> Track Your Order
                </Link>
              ) : null}
              <button
                onClick={addToCart}
                disabled={adding}
                className="min-w-0 flex-1 h-12 sm:h-14 inline-flex items-center justify-center gap-2 bg-neutral-950 text-white rounded-xl sm:rounded-2xl text-sm sm:text-base font-semibold hover:bg-neutral-800 disabled:opacity-50 disabled:cursor-not-allowed shadow-md transition-all active:scale-[0.98]"
              >
                {adding ? <Loader2 className="w-4 h-4 sm:w-5 sm:h-5 animate-spin" /> : <ShoppingBag className="w-4 h-4 sm:w-5 sm:h-5" />}
                Add to Cart
              </button>
              <button
                onClick={buyNow}
                disabled={buying}
                className="min-w-0 flex-1 h-12 sm:h-14 inline-flex items-center justify-center gap-2 bg-amber-400 text-amber-950 rounded-xl sm:rounded-2xl text-sm sm:text-base font-bold hover:bg-amber-500 disabled:opacity-50 disabled:cursor-not-allowed shadow-sm transition-all active:scale-[0.98]"
              >
                {buying ? <Loader2 className="w-4 h-4 sm:w-5 sm:h-5 animate-spin" /> : <Zap className="w-4 h-4 sm:w-5 sm:h-5" />}
                Buy Now
              </button>
            </div>
          )}

          <div className="flex gap-2 mt-4 overflow-x-auto scrollbar-hide snap-x snap-mandatory pb-2 ">
            <button
              onClick={handleWishlist}
              aria-pressed={wished}
              className={`shrink-0 min-w-[100px] h-11 inline-flex items-center justify-center gap-2 border rounded-full text-sm hover:bg-neutral-50 snap-start ${
                wished ? "border-red-200 text-red-600" : "border-neutral-200"
              }`}
            >
              <Heart className={`w-4 h-4 ${wished ? "fill-red-500 text-red-500" : ""}`} />{" "}
              {wished ? "Wishlisted" : "Wishlist"}
            </button>
            <button
              onClick={() => {
                if (comparing) router.push("/compare");
                else handleCompare();
              }}
              aria-pressed={comparing}
              className={`shrink-0 min-w-[100px] h-11 inline-flex items-center justify-center gap-2 border rounded-full text-sm hover:bg-neutral-50 snap-start ${
                comparing ? "border-emerald-600 text-emerald-700" : "border-neutral-200"
              }`}
            >
              <RefreshCw className="w-4 h-4" /> {comparing ? "Go to Compare" : "Compare"}
            </button>
            <button
              className="shrink-0 min-w-[100px] h-11 inline-flex items-center justify-center gap-2 border border-neutral-200 rounded-full text-sm hover:bg-neutral-50 snap-start"
              onClick={() => {
                navigator.clipboard?.writeText(window.location.href);
                toast.success("Link copied to clipboard");
              }}
            >
              <Share2 className="w-4 h-4" /> Share
            </button>
          </div>

          {/* Shop with confidence — static strip (WS2). Returns wording is
              applied selectively: one line here, full policy on the refund
              page only. */}
          <div className="mt-8 rounded-2xl border border-neutral-200 bg-neutral-50/60 px-4 py-3.5">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-x-3 gap-y-2.5">
              {[
                { icon: Truck, label: "Free delivery over ₹999" },
                { icon: ShoppingBag, label: "Open-box delivery" },
                { icon: ShieldCheck, label: product.warranty_info || "Brand warranty" },
                { icon: RotateCcw, label: product.return_policy || "Damaged / wrong items replaced or refunded" },
              ].map(({ icon: Icon, label }) => (
                <div key={label} className="flex items-center gap-2 text-xs text-neutral-600">
                  <Icon className="w-4 h-4 text-neutral-500 shrink-0" />
                  <span className="leading-tight">{label}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Tabs */}
      <div className="mt-16">
        <div className="flex gap-6 border-b border-neutral-200 overflow-x-auto no-scrollbar">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={`pb-3 text-sm font-medium -mb-px border-b-2 transition-colors whitespace-nowrap ${
                tab === t.id
                  ? "border-neutral-950 text-neutral-950"
                  : "border-transparent text-neutral-500 hover:text-neutral-900"
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>

        <div className="py-8 max-w-3xl">
          {tab === "description" && (
            <div className="space-y-4 text-neutral-600">
              {safeDescription ? (
                <div
                  className="leading-relaxed text-neutral-600 [&>p]:mb-4 [&>ul]:list-disc [&>ul]:pl-5 [&>ul]:mb-4 [&>h1]:text-xl [&>h1]:font-bold [&>h1]:mb-2 [&>h1]:text-neutral-900 [&>h2]:text-xl [&>h2]:font-bold [&>h2]:mb-2 [&>h2]:text-neutral-900 [&>h3]:text-lg [&>h3]:font-semibold [&>h3]:mb-2 [&>h3]:text-neutral-800 [&>strong]:font-semibold [&>strong]:text-neutral-900 [&_img]:max-w-full [&_img]:h-auto [&_img]:rounded-2xl [&_img]:my-4 [&_video]:max-w-full [&_video]:h-auto [&_video]:rounded-2xl [&_video]:my-4"
                  dangerouslySetInnerHTML={{ __html: safeDescription }}
                />
              ) : (
                <p>{product.tagline}</p>
              )}
              {product.highlights.length > 0 && (
                <ul className="space-y-2">
                  {product.highlights.map((h) => (
                    <li key={h} className="flex items-start gap-2">
                      <Check className="w-4 h-4 mt-0.5 text-green-700 shrink-0" />
                      {h}
                    </li>
                  ))}
                </ul>
              )}
              <ul className="space-y-2 mt-4 pt-4 border-t border-neutral-100">
                {[
                  "Genuine product with manufacturer warranty",
                  "Free & fast shipping on orders above ₹999",
                  "Easy Replacement on Damaged/Defective Delivery",
                  "Secure encrypted checkout",
                ].map((item) => (
                  <li key={item} className="flex items-start gap-2">
                    <Check className="w-4 h-4 mt-0.5 text-green-700 shrink-0" />
                    {item}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {tab === "specs" && (
            <div className="border border-neutral-200 rounded-2xl overflow-hidden text-sm">
              {[
                ["Brand", product.brand],
                ["Category", product.categoryName || product.category],
                ["SKU", product.sku || "—"],
                ["Availability", outOfStock ? "Out of stock" : lowStock ? `Only ${stockAvailable} left` : "In stock"],
                ...(product.variants?.map((v) => [`Variant — ${v.name}`, inr(v.price)] as [string, string]) || []),
                ...(product.specs || []).map((s) => [s.name, s.value] as [string, string]),
              ].map(([k, v], i) => (
                <div key={`${k}-${i}`} className={`flex justify-between gap-4 px-4 py-3 ${i % 2 ? "bg-neutral-50" : ""}`}>
                  <span className="text-neutral-500 capitalize shrink-0">{k}</span>
                  <span className="font-medium text-neutral-900 text-right break-words min-w-0">{v}</span>
                </div>
              ))}
            </div>
          )}

        </div>
      </div>

      {/* Reviews — a standalone, always-visible section above related
          products (owner review 2026-10-20: reviews must not hide
          behind a tab or below "You may also like"). */}
      <section id="reviews" aria-label="Customer reviews" className="mt-4 scroll-mt-28">
        <h2 className="text-2xl font-semibold tracking-tight mb-6">Reviews</h2>
        <div className="max-w-3xl">
          <ProductReviews slug={product.slug} />
        </div>
      </section>

      {/* Related products carousel */}
      {related.length > 0 && (
        <section className="mt-10" aria-label="Related products">
          <div className="flex items-end justify-between mb-6">
            <h2 className="text-2xl font-semibold tracking-tight">You may also like</h2>
            <Link href="/shop" className="text-sm font-medium hover:text-neutral-500">
              View all →
            </Link>
          </div>
          <div className="flex gap-4 sm:gap-6 overflow-x-auto no-scrollbar snap-x snap-mandatory pb-2 ">
            {related.map((p) => (
              <div key={p.id} className="w-[70vw] sm:w-64 shrink-0 snap-start">
                <ProductCard product={p} />
              </div>
            ))}
          </div>
        </section>
      )}

      {lightboxOpen && (
        <div className="fixed inset-0 z-[100] bg-black/95 backdrop-blur flex flex-col">
          <div className="flex items-center justify-between p-4 sm:p-6 text-white absolute top-0 w-full z-10">
            <span className="text-sm font-medium">{activeImg + 1} / {images.length}</span>
            <button onClick={() => setLightboxOpen(false)} className="p-2 hover:bg-white/10 rounded-full transition-colors">
              <X className="w-6 h-6" />
            </button>
          </div>
          <div className="flex-1 relative flex items-center justify-center">
             <div className="flex overflow-x-auto snap-x snap-mandatory h-full w-full scrollbar-hide items-center">
               {images.map((img, idx) => (
                 <div key={idx} className="w-full shrink-0 h-full relative snap-center flex items-center justify-center">
                   <div className="relative w-full h-[80vh] max-w-4xl max-h-4xl">
                     {brokenImgs.has(idx) ? (
                       <span className="absolute inset-0 grid place-items-center text-neutral-500 text-sm">
                         {product.name}
                       </span>
                     ) : (
                       <Image src={img} alt="" fill className="object-contain" sizes="100vw" onError={() => markBroken(idx)} />
                     )}
                   </div>
                 </div>
               ))}
             </div>
          </div>
        </div>
      )}
      {/* Sellers Modal - Amazon & Flipkart comparison style */}
      {sellersModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm animate-in fade-in duration-200">
          <div className="relative w-full max-w-xl bg-white rounded-3xl shadow-2xl border border-neutral-100 overflow-hidden flex flex-col max-h-[85vh]">
            <div className="p-6 border-b border-neutral-100 flex items-start justify-between bg-neutral-50/50">
              <div>
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-neutral-500">
                  <Store className="w-3.5 h-3.5 text-neutral-700" />
                  Verified Marketplace Sellers
                </div>
                <h3 className="text-xl font-bold tracking-tight text-neutral-900 mt-1">
                  All Offers for {product.name}
                </h3>
                <p className="text-xs text-neutral-500 mt-0.5">
                  Select your preferred seller based on lowest price, fast delivery, or rating.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSellersModalOpen(false)}
                className="p-2 rounded-full hover:bg-neutral-200/60 transition-colors text-neutral-500 hover:text-neutral-900"
                aria-label="Close"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="p-6 overflow-y-auto space-y-3.5">
              {(product.sellers && product.sellers.length > 0 ? product.sellers : [
                {
                  id: "default-elektrix",
                  seller_id: product.sellerId || "default",
                  seller_name: product.sellerName || "Apana Enterprises",
                  price: product.price,
                  mrp: product.mrp,
                  discount_percent: product.discount,
                  stock: 10,
                  in_stock: true,
                  condition: "NEW",
                  estimated_delivery_days: product.sellerDeliveryDays || 2,
                  rating: product.sellerRating || 0,
                  rating_count: 0,
                  city: "Gopalganj",
                  pincode: "841508",
                } as StoreSellerOffer
              ]).map((s: StoreSellerOffer, idx: number) => {
                const isSelected = selectedSeller ? s.seller_id === selectedSeller.seller_id : idx === 0;
                return (
                  <div
                    key={s.id}
                    className={`p-4 rounded-2xl border transition-all ${
                      isSelected
                        ? "border-neutral-900 bg-neutral-50/80 ring-1 ring-neutral-900"
                        : "border-neutral-200 hover:border-neutral-300 bg-white"
                    }`}
                  >
                    <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3 sm:gap-4">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="font-semibold text-base text-neutral-900 truncate">
                            {s.seller_name}
                          </span>
                          {s.rating > 0 && s.rating_count > 0 ? (
                            <span className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full bg-amber-50 border border-amber-200/60 text-amber-800 font-bold text-xs">
                              <Star className="w-3 h-3 fill-amber-500 text-amber-500" />
                              {s.rating.toFixed(1)}
                            </span>
                          ) : (
                            <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 font-medium text-[10px]">
                              Verified Seller
                            </span>
                          )}
                          {idx === 0 && (
                            <span className="text-[10px] uppercase font-bold tracking-wider px-2 py-0.5 rounded-full bg-green-100 text-green-800">
                              Lowest Price
                            </span>
                          )}
                        </div>

                        <div className="flex items-center gap-3 text-xs text-neutral-500 mt-2 flex-wrap">
                          <span className="inline-flex items-center gap-1">
                            <Truck className="w-3.5 h-3.5 text-neutral-600 shrink-0" />
                            Delivery in {s.estimated_delivery_days} days
                          </span>
                          {s.city && <span>• Ships from {s.city}</span>}
                        </div>

                        <div className="mt-2 text-xs text-neutral-500 flex items-center gap-2">
                          <span className="inline-flex items-center gap-1 text-green-700 font-medium">
                            <ShieldCheck className="w-3.5 h-3.5 shrink-0" />
                            Genuine Brand Warranty
                          </span>
                        </div>
                      </div>

                      <div className="flex sm:flex-col items-center sm:items-end justify-between sm:justify-start gap-2 pt-2.5 sm:pt-0 border-t sm:border-t-0 border-neutral-100 shrink-0">
                        <div className="text-left sm:text-right">
                          <div className="text-lg sm:text-xl font-bold text-neutral-900 leading-tight">
                            {inr(s.price)}
                          </div>
                          <div className="flex items-center gap-1.5 sm:justify-end">
                            {s.mrp && s.mrp > s.price && (
                              <span className="text-xs text-neutral-400 line-through">
                                {inr(s.mrp)}
                              </span>
                            )}
                            {s.discount_percent > 0 && (
                              <span className="text-xs font-semibold text-green-700">
                                {s.discount_percent}% OFF
                              </span>
                            )}
                          </div>
                        </div>

                        <div className="sm:mt-2">
                          {isSelected ? (
                            <span className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-neutral-900 text-white text-xs font-semibold shadow-sm">
                              <Check className="w-3.5 h-3.5" /> Selected
                            </span>
                          ) : (
                            <button
                              type="button"
                              onClick={() => {
                                setSelectedSeller(s);
                                setSellersModalOpen(false);
                                toast.success(`Switched seller to ${s.seller_name}`);
                              }}
                              className="px-3.5 py-1.5 rounded-xl border border-neutral-300 hover:border-neutral-900 text-neutral-900 hover:bg-neutral-900 hover:text-white transition-all text-xs font-semibold shadow-sm"
                            >
                              Select Seller
                            </button>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="p-4 bg-neutral-50 border-t border-neutral-100 text-center text-xs text-neutral-500">
              All sellers on ELEKTRIX are verified and bound by standard warranty and easy returns.
            </div>
          </div>
        </div>
      )}
    </div>
  );
}