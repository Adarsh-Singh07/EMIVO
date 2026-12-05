"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import {
  Heart,
  User,
  ShoppingBag,
  Menu,
  X,
  MapPin,
  ChevronDown,
  LogOut,
  Scale,
  Bell,
  Search,
  Package,
  Mail,
} from "lucide-react";
import { useCart } from "./CartProvider";
import SearchBox from "./SearchBox";
import NotificationsBell from "./NotificationsBell";
import { useWishlist } from "@/lib/wishlist-context";
import { getRememberedPincode, rememberPincode } from "@/lib/pincode-memory";
import { useCompareIds } from "@/lib/compare";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import { storeApi, type StoreCategory } from "@/lib/store-api";

const DEFAULT_PINCODE = "841508";

// Category nav links are resolved live so they always match the catalogue;
// the ones here are fallbacks when the API is unreachable.
const NAV_LINKS = [
  { href: "/", label: "Home" },
  { href: "/shop", label: "Shop" },
  { href: "/categories/mobiles", label: "Mobiles" },
  { href: "/categories/computing", label: "Computing" },
  { href: "/categories/audio", label: "Audio" },
  { href: "/categories/wearables", label: "Wearables" },
  { href: "/blog", label: "Blog" },
  { href: "/contact", label: "Contact" },
];

/**
 * Black announcement ribbon. Scrolls as a marquee on EVERY viewport —
 * mobile included — instead of sitting still or being clipped away.
 * The two identical copies make the translateX(-50%) loop seamless; the
 * second copy is hidden from assistive tech and unfocusable (A4) so screen
 * readers announce the announcement once.
 */
function TopRibbon() {
  const renderCopy = (hidden: boolean) => (
    <div
      className="flex items-center gap-6 pr-6 whitespace-nowrap"
      aria-hidden={hidden || undefined}
    >
      <span>
        Enjoy free shipping on orders over ₹999!{" "}
        <Link
          href="/shop"
          tabIndex={hidden ? -1 : undefined}
          className="underline underline-offset-2 font-medium"
        >
          Shop Now
        </Link>
      </span>
      <span className="opacity-50">•</span>
      <Link
        href="/order-tracking"
        tabIndex={hidden ? -1 : undefined}
        className="opacity-80 hover:opacity-100"
      >
        Order Tracking
      </Link>
      <Link
        href="/about"
        tabIndex={hidden ? -1 : undefined}
        className="opacity-80 hover:opacity-100"
      >
        About Us
      </Link>
      <Link
        href="/faq"
        tabIndex={hidden ? -1 : undefined}
        className="opacity-80 hover:opacity-100"
      >
        FAQ
      </Link>
      <span className="opacity-50">•</span>
      <span className="opacity-80">English · INR</span>
    </div>
  );

  return (
    <div className="bg-neutral-950 text-white text-xs overflow-hidden dark-surface">
      {/* Mobile: one calm static line — a scrolling marquee reads as
          clipped links in a still view and moving links are hard to tap
          (owner review 2026-10-20 screenshots). Marquee stays on sm+. */}
      <div className="sm:hidden text-center px-4 py-2">
        Enjoy free shipping on orders over ₹999!{" "}
        <Link href="/shop" className="underline underline-offset-2 font-medium">
          Shop Now
        </Link>
      </div>
      <div className="hidden sm:flex w-max animate-marquee" aria-label="Announcements">
        {renderCopy(false)}
        <div aria-hidden="true">{renderCopy(true)}</div>
      </div>
    </div>
  );
}

export default function Header() {
  const { count } = useCart();
  const { user, logout } = useAuth();
  const wishlist = useWishlist();
  const compareIds = useCompareIds();
  const router = useRouter();
  const pathname = usePathname();
  const [emailBannerDismissed, setEmailBannerDismissed] = useState(false);

  const missingRealEmail = Boolean(
    user && (!user.email || user.email.trim().toLowerCase().endsWith("@users.elektrix.in"))
  );

  const [mobileOpen, setMobileOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [pincode, setPincode] = useState(DEFAULT_PINCODE);
  const [pincodeDraft, setPincodeDraft] = useState(DEFAULT_PINCODE);
  const [pinOpen, setPinOpen] = useState(false);
  const [pinError, setPinError] = useState("");
  const [userMenuOpen, setUserMenuOpen] = useState(false);

  // Live top-level categories so the nav points at real landing pages.
  const [navCats, setNavCats] = useState<StoreCategory[]>([]);
  useEffect(() => {
    let cancelled = false;
    storeApi
      .getCategories()
      .then((cats) => {
        if (!cancelled) setNavCats(cats.filter((c) => !c.parent_id));
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const navLinks = useMemo(() => {
    if (navCats.length === 0) return NAV_LINKS;
    const catLinks = navCats.slice(0, 4).map((c) => ({
      href: `/categories/${encodeURIComponent(c.slug || c.id)}`,
      label: c.name,
    }));
    return [
      { href: "/", label: "Home" },
      { href: "/shop", label: "Shop" },
      ...catLinks,
      { href: "/blog", label: "Blog" },
      { href: "/contact", label: "Contact" },
    ];
  }, [navCats]);

  useEffect(() => {
    if (mobileOpen) {
      const scrollbarWidth = window.innerWidth - document.documentElement.clientWidth;
      document.body.style.overflow = "hidden";
      document.body.style.paddingRight = `${scrollbarWidth}px`;
    } else {
      document.body.style.overflow = "";
      document.body.style.paddingRight = "";
    }
    return () => {
      document.body.style.overflow = "";
      document.body.style.paddingRight = "";
    };
  }, [mobileOpen]);

  // Load the saved pincode only after mount to avoid SSR hydration mismatch.
  useEffect(() => {
    const saved = getRememberedPincode();
    if (saved) {
      setPincode(saved);
      setPincodeDraft(saved);
    }
  }, []);

  const applyPincode = () => {
    const v = pincodeDraft.trim();
    if (/^\d{6}$/.test(v)) {
      setPincode(v);
      rememberPincode(v);
      setPinOpen(false);
      setPinError("");
      toast.success(`Delivering to ${v}`);
    } else {
      setPinError("Please enter a valid 6-digit pincode (e.g. 841508).");
    }
  };

  const handleLogout = async () => {
    setUserMenuOpen(false);
    await logout();
    toast.success("Signed out successfully");
    router.push("/");
  };

  const displayName = user
    ? `${user.first_name || ""}`.trim() || user.email?.split("@")[0] || "Account"
    : null;

  return (
    <>
      <TopRibbon />

      <header className="sticky top-0 z-40 bg-white/95 backdrop-blur border-b border-neutral-100">
        {/* Mobile density (owner decision 2026-10-20): the app felt zoomed-in
            on phones. Header is compact on mobile — h-14, smaller icons —
            while desktop keeps the roomy layout. */}
        <div className="max-w-[1400px] mx-auto px-2 sm:px-4 h-14 lg:h-[72px] flex items-center gap-1 sm:gap-3 lg:gap-5">
          {/* Mobile hamburger */}
          <button
            className="lg:hidden p-2 -ml-1"
            onClick={() => setMobileOpen((v) => !v)}
            aria-label="Menu"
            aria-expanded={mobileOpen}
          >
            {mobileOpen ? <X className="w-5 h-5" /> : <Menu className="w-5 h-5" />}
          </button>

          {/* Logo + tagline */}
          <Link href="/" className="flex flex-col items-start shrink-0 leading-none">
            <div className="flex items-center gap-1.5">
              <img src="/branding/icon.png" alt="ELEKTRIX" className="w-5 h-5 sm:w-8 sm:h-8 rounded-lg object-cover" />
              <span className="text-[15px] sm:text-2xl font-bold tracking-tight">ELEKTRIX</span>
            </div>
            <span className="hidden lg:block text-[10px] text-neutral-500 mt-0.5 ml-10">
              India&apos;s Multi-Category E-Commerce Marketplace
            </span>
          </Link>

          {/* Delivering-to widget (desktop) */}
          <button
            onClick={() => setPinOpen((v) => !v)}
            className="hidden lg:flex flex-col items-start text-left shrink-0"
            aria-label="Change delivery pincode"
            aria-expanded={pinOpen}
          >
            <span className="text-[11px] text-neutral-500">Delivering to</span>
            <span className="text-sm font-semibold flex items-center gap-1">
              <MapPin className="w-3.5 h-3.5 text-neutral-500" /> {pincode}
              <ChevronDown
                className={`w-3.5 h-3.5 text-neutral-400 transition-transform ${
                  pinOpen ? "rotate-180" : ""
                }`}
              />
            </span>
          </button>

          {/* Search bar (tablet + desktop) */}
          <div className="hidden md:flex flex-1 items-stretch max-w-2xl mx-auto">
            <SearchBox />
          </div>

          <div className="flex-1 lg:hidden" />

          {/* Mobile search shortcut */}
          <button
            className="md:hidden p-2"
            aria-label="Search"
            onClick={() => setSearchOpen(true)}
          >
            <Search className="w-[18px] h-[18px]" />
          </button>

          {/* Right icons */}
          <div className="flex items-center gap-1 sm:gap-2">
            {/* Auth: Sign in or User menu */}
            {user ? (
              <div className="relative hidden lg:block">
                <button
                  onClick={() => setUserMenuOpen((v) => !v)}
                  className="flex items-center gap-2 p-2 hover:bg-neutral-100 rounded-full"
                  aria-label="Account menu"
                  aria-expanded={userMenuOpen}
                >
                  <div className="w-7 h-7 rounded-full bg-neutral-950 text-white grid place-items-center text-xs font-bold">
                    {(displayName?.[0] || "U").toUpperCase()}
                  </div>
                  <span className="text-sm flex flex-col leading-tight">
                    <span className="text-[11px] text-neutral-500">Hello,</span>
                    <span className="font-medium max-w-[80px] truncate">{displayName}</span>
                  </span>
                  <ChevronDown
                    className={`w-3.5 h-3.5 text-neutral-400 transition-transform ${
                      userMenuOpen ? "rotate-180" : ""
                    }`}
                  />
                </button>
                {userMenuOpen && (
                  <>
                    <div className="fixed inset-0 z-30" onClick={() => setUserMenuOpen(false)} />
                    <div className="absolute right-0 top-full mt-2 z-40 w-52 rounded-2xl border border-neutral-200 bg-white shadow-xl overflow-hidden">
                      <div className="px-4 py-3 border-b border-neutral-100">
                        <p className="text-xs text-neutral-500">Signed in as</p>
                        <p className="text-sm font-semibold truncate">
                          {user.email?.toLowerCase().endsWith("@users.elektrix.in")
                            ? user.phone || displayName
                            : user.email}
                        </p>
                      </div>
                      <nav className="p-2">
                        <Link
                          href="/account"
                          onClick={() => setUserMenuOpen(false)}
                          className="flex items-center gap-2 px-3 py-2 rounded-xl text-sm hover:bg-neutral-50"
                        >
                          <User className="w-4 h-4" /> My Account
                        </Link>
                        <Link
                          href="/account/orders"
                          onClick={() => setUserMenuOpen(false)}
                          className="flex items-center gap-2 px-3 py-2 rounded-xl text-sm hover:bg-neutral-50"
                        >
                          <ShoppingBag className="w-4 h-4" /> My Orders
                        </Link>
                        <button
                          onClick={handleLogout}
                          className="w-full flex items-center gap-2 px-3 py-2 rounded-xl text-sm hover:bg-red-50 text-red-600"
                        >
                          <LogOut className="w-4 h-4" /> Sign Out
                        </button>
                      </nav>
                    </div>
                  </>
                )}
              </div>
            ) : (
              <Link
                href="/login"
                className="hidden lg:flex items-center gap-2 p-2 hover:bg-neutral-100 rounded-full"
              >
                <User className="w-5 h-5" />
                <span className="text-sm flex flex-col leading-tight">
                  <span className="text-[11px] text-neutral-500">Hello,</span>
                  <span className="font-medium">Sign in</span>
                </span>
              </Link>
            )}

            {/* Notifications (logged in only) */}
            <NotificationsBell />

            {/* Compare */}
            <Link
              href="/compare"
              className="relative p-2 hover:bg-neutral-100 rounded-full hidden sm:block"
              aria-label={`Compare (${compareIds.length} products)`}
            >
              <Scale className="w-5 h-5" />
              {compareIds.length > 0 && (
                <span className="absolute -top-0.5 -right-0.5 w-4 h-4 rounded-full bg-neutral-950 text-white text-[10px] grid place-items-center">
                  {compareIds.length}
                </span>
              )}
            </Link>

            {/* Wishlist */}
            <Link
              href="/account/wishlist"
              className="relative p-2 hover:bg-neutral-100 rounded-full "
              aria-label={`Wishlist (${wishlist.count} items)`}
            >
              <Heart className="w-[18px] h-[18px]" />
              {wishlist.count > 0 && (
                <span className="absolute -top-0.5 -right-0.5 w-4 h-4 rounded-full bg-neutral-950 text-white text-[10px] grid place-items-center">
                  {wishlist.count}
                </span>
              )}
            </Link>

            {/* Cart — one single cart: the /cart page (owner directive) */}
            <Link
              href="/cart"
              className="relative p-2 hover:bg-neutral-100 rounded-full hidden lg:block"
              aria-label={`Cart (${count} items)`}
            >
              <ShoppingBag className="w-5 h-5" />
              {count > 0 && (
                <span className="absolute -top-0.5 -right-0.5 w-4 h-4 rounded-full bg-neutral-950 text-white text-[10px] grid place-items-center">
                  {count}
                </span>
              )}
            </Link>
          </div>
        </div>

        {/* Mobile pincode strip */}
        <button
          onClick={() => setPinOpen((v) => !v)}
          className="lg:hidden w-full flex items-center gap-2 border-t border-neutral-100 px-4 py-1.5 text-xs text-neutral-600"
          aria-label="Change delivery pincode"
        >
          <MapPin className="w-3.5 h-3.5 text-neutral-400 shrink-0" />
          Delivering to <span className="font-semibold text-neutral-900">{pincode}</span>
          <ChevronDown
            className={`w-4 h-4 ml-auto text-neutral-400 transition-transform ${
              pinOpen ? "rotate-180" : ""
            }`}
          />
        </button>

        {/* Desktop category nav */}
        <nav aria-label="Primary" className="hidden lg:block border-t border-neutral-100">
          <div className="max-w-[1400px] mx-auto px-4 h-11 flex items-center gap-7 text-sm">
            {navLinks.map((l) => (
              <Link
                key={l.label}
                href={l.href}
                className="text-neutral-700 hover:text-neutral-950 font-medium"
              >
                {l.label}
              </Link>
            ))}
          </div>
        </nav>

        {/* Pincode dropdown */}
        {pinOpen && (
          <>
            <div className="fixed inset-0 z-30" onClick={() => setPinOpen(false)} />
            <div className="absolute right-4 top-full mt-2 z-40 w-72 rounded-2xl border border-neutral-200 bg-white p-4 shadow-xl">
              <p className="text-sm font-semibold">Deliver to</p>
              <p className="text-xs text-neutral-500 mt-1">Currently delivering to {pincode}</p>
              <div className="flex gap-2 mt-3">
                <input
                  value={pincodeDraft}
                  onChange={(e) => {
                    setPincodeDraft(e.target.value.replace(/\D/g, "").slice(0, 6));
                    if (pinError) setPinError("");
                  }}
                  onKeyDown={(e) => e.key === "Enter" && applyPincode()}
                  inputMode="numeric"
                  maxLength={6}
                  placeholder="Enter 6-digit pincode"
                  aria-label="Pincode"
                  aria-invalid={!!pinError || undefined}
                  aria-describedby={pinError ? "header-pincode-error" : undefined}
                  className={`flex-1 min-w-0 h-10 rounded-lg border px-3 text-sm outline-none focus:border-neutral-950 ${
                    pinError ? "border-red-400" : "border-neutral-300"
                  }`}
                />
                <button
                  onClick={applyPincode}
                  className="h-10 px-4 rounded-lg bg-neutral-950 text-white text-sm font-medium hover:bg-neutral-800"
                >
                  Apply
                </button>
              </div>
              {pinError ? (
                <p id="header-pincode-error" role="alert" className="text-[11px] text-red-600 mt-2">
                  {pinError}
                </p>
              ) : (
                <p className="text-[11px] text-neutral-600 mt-2">
                  Enter pincode to check delivery options
                </p>
              )}
            </div>
          </>
        )}
      </header>

      {missingRealEmail && !emailBannerDismissed && pathname !== "/account/profile" && (
        <div className="border-b border-neutral-200 bg-neutral-50 text-neutral-900">
          <div className="max-w-[1400px] mx-auto px-4 py-2 flex items-center justify-between gap-3 text-xs sm:text-sm">
            <div className="flex items-center gap-2 min-w-0">
              <Mail className="w-4 h-4 text-neutral-700 shrink-0" />
              <span className="truncate sm:whitespace-normal">
                Add your email address for order receipts, GST invoices, and back-in-stock alerts.
              </span>
            </div>
            <div className="flex items-center gap-3 shrink-0">
              <Link
                href="/account/profile?setup=email"
                className="font-semibold text-neutral-950 underline underline-offset-2 hover:text-neutral-700"
              >
                Add email
              </Link>
              <button
                type="button"
                onClick={() => setEmailBannerDismissed(true)}
                aria-label="Dismiss email reminder"
                className="p-1 text-neutral-600 hover:text-neutral-950"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Mobile Drawer Overlay */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          {/* Backdrop */}
          <div 
            className="absolute inset-0 bg-neutral-950/20 backdrop-blur-sm"
            onClick={() => setMobileOpen(false)}
          />
          
          {/* Drawer */}
          <div className="absolute inset-y-0 left-0 w-4/5 max-w-sm bg-white shadow-xl drawer-in flex flex-col">
            <div className="p-4 border-b border-neutral-100 flex items-center justify-between shrink-0">
              <span className="font-bold text-lg tracking-tight">MENU</span>
              <button onClick={() => setMobileOpen(false)} className="p-2 -mr-2 text-neutral-500 hover:text-neutral-900">
                <X className="w-5 h-5" />
              </button>
            </div>
            <nav aria-label="Mobile menu" className="flex-1 flex flex-col p-4 gap-4 text-[15px] font-medium overflow-y-auto">
              
              {navLinks.map((l) => (
                <Link key={l.label} href={l.href} onClick={() => setMobileOpen(false)}>
                  {l.label}
                </Link>
              ))}
              <div className="border-t border-neutral-100 pt-4 mt-2">
                <Link href="/account/orders" onClick={() => setMobileOpen(false)} className="flex items-center gap-3 text-neutral-600 mb-4">
                  <Package className="w-5 h-5" /> Orders
                </Link>
                <Link href="/compare" onClick={() => setMobileOpen(false)} className="flex items-center gap-3 text-neutral-600 mb-4">
                  <Scale className="w-5 h-5" /> Compare{compareIds.length > 0 ? ` (${compareIds.length})` : ""}
                </Link>
                <Link
                  href="/notifications"
                  onClick={() => setMobileOpen(false)}
                  className="flex items-center gap-3 text-neutral-600 mb-4"
                >
                  <Bell className="w-5 h-5" /> Notifications
                </Link>
                {user ? (
                  <>
                    <Link href="/account" onClick={() => setMobileOpen(false)} className="flex items-center gap-3 text-neutral-600 mb-4">
                      <User className="w-5 h-5" /> Account
                    </Link>
                    <button
                      onClick={handleLogout}
                      className="flex items-center gap-3 text-red-600 w-full"
                    >
                      <LogOut className="w-5 h-5" /> Sign Out
                    </button>
                  </>
                ) : (
                  <Link href="/login" onClick={() => setMobileOpen(false)} className="flex items-center gap-3 text-neutral-900 font-semibold">
                    <User className="w-5 h-5" /> Sign In
                  </Link>
                )}
              </div>
            </nav>
          </div>
        </div>
      )}

      {/* Mobile search sheet — same suggestions as the desktop bar */}
      {searchOpen && (
        <div className="fixed inset-0 z-50 md:hidden bg-white">
          <div className="flex items-center gap-2 p-4 border-b border-neutral-100">
            <SearchBox autoFocus onNavigate={() => setSearchOpen(false)} />
            <button
              onClick={() => setSearchOpen(false)}
              aria-label="Close search"
              className="p-2 shrink-0"
            >
              <X className="w-6 h-6" />
            </button>
          </div>
        </div>
      )}
    </>
  );
}
