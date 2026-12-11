"use client";

import { useState, useEffect, useCallback } from "react";
import { CreditCard, Save, Loader2, RefreshCw, AlertCircle, Check, X, ChevronRight } from "lucide-react";
import { toast } from "sonner";
import { apiClient, ApiError } from "@/lib/api-client";

interface CategoryNode {
  id: string;
  name: string;
  slug: string;
  parent_id: string | null;
  product_count: number;
  children?: CategoryNode[];
}

interface StoreSettingsGatewayData {
  default_gateway?: string | null;
  category_gateways?: Record<string, string> | null;
}

interface StoreConfigStatus {
  cashfree_available?: boolean;
  easebuzz_available?: boolean;
  cashfree_sandbox?: boolean;
  default_gateway?: string | null;
  category_gateways?: Record<string, string> | null;
}

type GatewayChoice = "cashfree" | "easebuzz";

function GatewayLabel(gw: string) {
  return gw === "easebuzz" ? "Easebuzz" : "Cashfree";
}

export default function PaymentGatewaysPage() {
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const [defaultGateway, setDefaultGateway] = useState<GatewayChoice>("cashfree");
  const [categoryGateways, setCategoryGateways] = useState<Record<string, GatewayChoice>>({
    fashion: "easebuzz",
  });
  const [categories, setCategories] = useState<CategoryNode[]>([]);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [gwStatus, setGwStatus] = useState<{
    cashfree?: boolean;
    easebuzz?: boolean;
    cashfreeSandbox?: boolean;
  }>({});

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [settingsRes, configRes, catsRes] = await Promise.all([
        apiClient.get<StoreSettingsGatewayData>("/admin/store-settings"),
        apiClient.get<StoreConfigStatus>("/store/config"),
        apiClient.get<CategoryNode[]>("/store/categories"),
      ]);

      const resolvedDefault = (
        settingsRes.default_gateway ||
        configRes.default_gateway ||
        "cashfree"
      ).toLowerCase();
      setDefaultGateway(resolvedDefault === "easebuzz" ? "easebuzz" : "cashfree");

      const rawMap = settingsRes.category_gateways ?? configRes.category_gateways ?? { fashion: "easebuzz" };
      const cleaned: Record<string, GatewayChoice> = {};
      for (const [slug, gw] of Object.entries(rawMap || {})) {
        const normSlug = slug.trim().toLowerCase();
        const normGw = String(gw || "").trim().toLowerCase();
        if (normSlug && (normGw === "cashfree" || normGw === "easebuzz")) {
          cleaned[normSlug] = normGw;
        }
      }
      setCategoryGateways(cleaned);
      setCategories(Array.isArray(catsRes) ? catsRes : []);
      setGwStatus({
        cashfree: !!configRes.cashfree_available,
        easebuzz: !!configRes.easebuzz_available,
        cashfreeSandbox: !!configRes.cashfree_sandbox,
      });
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.message}${err.code ? ` (${err.code})` : ""}`
          : "Failed to load payment gateway configuration"
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const setCategoryRule = (slug: string, value: string) => {
    const normSlug = slug.trim().toLowerCase();
    setCategoryGateways((prev) => {
      const next = { ...prev };
      if (value === "default") {
        delete next[normSlug];
      } else if (value === "cashfree" || value === "easebuzz") {
        next[normSlug] = value;
      }
      return next;
    });
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const saved = await apiClient.put<StoreSettingsGatewayData>("/admin/store-settings", {
        default_gateway: defaultGateway,
        category_gateways: categoryGateways,
      });
      const updatedMap: Record<string, GatewayChoice> = {};
      for (const [k, v] of Object.entries(saved.category_gateways || {})) {
        if (v === "cashfree" || v === "easebuzz") updatedMap[k.toLowerCase()] = v;
      }
      setCategoryGateways(updatedMap);
      if (saved.default_gateway === "cashfree" || saved.default_gateway === "easebuzz") {
        setDefaultGateway(saved.default_gateway);
      }
      toast.success("Payment gateway rules saved");
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Failed to save payment gateway rules");
    } finally {
      setSaving(false);
    }
  };

  const renderCategoryRow = (cat: CategoryNode, depth = 0, parentEffective?: GatewayChoice) => {
    const slug = cat.slug.trim().toLowerCase();
    const explicit = categoryGateways[slug];
    const effective: GatewayChoice = explicit || parentEffective || defaultGateway;
    const hasChildren = (cat.children?.length || 0) > 0;
    const isExpanded = !!expanded[cat.id];
    const sourceLabel = explicit
      ? "Category rule"
      : parentEffective && parentEffective !== defaultGateway
        ? "Inherited from parent"
        : "Store default";

    return (
      <div key={cat.id}>
        <div
          className={`flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between px-4 py-3.5 border-b border-neutral-100 ${
            depth > 0 ? "bg-neutral-50/70" : "bg-white"
          }`}
        >
          <div className="flex items-center gap-2 min-w-0" style={{ paddingLeft: depth * 20 }}>
            {hasChildren ? (
              <button
                type="button"
                onClick={() => setExpanded((p) => ({ ...p, [cat.id]: !p[cat.id] }))}
                className="p-1 -ml-1 rounded text-neutral-500 hover:bg-neutral-100 hover:text-neutral-900"
                aria-label={isExpanded ? `Collapse ${cat.name}` : `Expand ${cat.name}`}
              >
                <ChevronRight className={`h-4 w-4 transition-transform ${isExpanded ? "rotate-90" : ""}`} />
              </button>
            ) : (
              <span className="w-4 inline-block shrink-0" />
            )}
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <span className={`text-sm ${depth === 0 ? "font-semibold text-neutral-900" : "font-medium text-neutral-800"}`}>
                  {cat.name}
                </span>
                <span className="font-mono text-xs text-neutral-400">/{cat.slug}</span>
                {hasChildren && (
                  <span className="text-xs text-neutral-500">
                    ({cat.children!.length} {cat.children!.length === 1 ? "subcategory" : "subcategories"})
                  </span>
                )}
              </div>
              <p className="text-xs text-neutral-500 mt-0.5">
                Active at checkout: <span className="font-semibold text-neutral-800">{GatewayLabel(effective)}</span> · {sourceLabel}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3 shrink-0 sm:ml-4">
            <span
              className={`inline-flex items-center rounded-md border px-2.5 py-1 text-xs font-semibold ${
                effective === "easebuzz"
                  ? "border-amber-200 bg-amber-50 text-amber-800"
                  : "border-neutral-200 bg-neutral-100 text-neutral-800"
              }`}
            >
              {GatewayLabel(effective)}
            </span>
            <select
              aria-label={`Payment gateway for ${cat.name}`}
              value={explicit || "default"}
              onChange={(e) => setCategoryRule(slug, e.target.value)}
              className="h-9 rounded-md border border-neutral-200 bg-white px-3 text-sm text-neutral-900 focus:border-neutral-900 focus:outline-none"
            >
              <option value="default">
                {parentEffective
                  ? `Inherit (${GatewayLabel(parentEffective)})`
                  : `Store Default (${GatewayLabel(defaultGateway)})`}
              </option>
              <option value="cashfree">Cashfree</option>
              <option value="easebuzz">Easebuzz</option>
            </select>
          </div>
        </div>

        {hasChildren &&
          isExpanded &&
          cat.children!.map((child) => renderCategoryRow(child, depth + 1, effective))}
      </div>
    );
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-neutral-900">Payment Gateways</h1>
          <p className="mt-1 text-sm text-neutral-500">
            Configure the default checkout gateway and override gateways per product category.
          </p>
        </div>
        <button
          type="button"
          onClick={loadAll}
          disabled={loading}
          className="inline-flex h-9 items-center gap-2 rounded-md border border-neutral-200 bg-white px-3 text-sm font-medium text-neutral-700 hover:bg-neutral-50 disabled:opacity-50"
        >
          <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="flex items-start gap-2.5 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
          <span>{error}</span>
        </div>
      )}

      {loading ? (
        <div className="rounded-md border border-neutral-200 bg-white p-10 text-center text-sm text-neutral-500">
          <Loader2 className="mx-auto h-5 w-5 animate-spin text-neutral-400 mb-2" />
          Loading payment gateway settings...
        </div>
      ) : (
        <form onSubmit={handleSave} className="space-y-6">
          {/* Default Gateway */}
          <section className="rounded-md border border-neutral-200 bg-white p-6 space-y-4">
            <div>
              <h2 className="text-base font-semibold text-neutral-900">Store Default Gateway</h2>
              <p className="text-xs text-neutral-500 mt-1">
                Used automatically for every category that does not have a specific override below.
              </p>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              {(
                [
                  { id: "cashfree", name: "Cashfree", subtitle: "Default gateway for general marketplace orders" },
                  { id: "easebuzz", name: "Easebuzz", subtitle: "Hosted / modal checkout gateway" },
                ] as const
              ).map((g) => {
                const active = defaultGateway === g.id;
                const available = g.id === "cashfree" ? gwStatus.cashfree : gwStatus.easebuzz;
                const sandbox = g.id === "cashfree" ? gwStatus.cashfreeSandbox : false;
                return (
                  <label
                    key={g.id}
                    className={`flex flex-col gap-1.5 rounded-md border-2 p-4 cursor-pointer transition-colors ${
                      active ? "border-neutral-900 bg-neutral-50/40" : "border-neutral-200 bg-white hover:border-neutral-400"
                    }`}
                  >
                    <span className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-2">
                        <input
                          type="radio"
                          name="default_gateway"
                          value={g.id}
                          checked={active}
                          onChange={() => setDefaultGateway(g.id)}
                          className="h-4 w-4 accent-neutral-900"
                        />
                        <CreditCard className={`h-4 w-4 ${active ? "text-neutral-900" : "text-neutral-400"}`} />
                        <span className="text-sm font-semibold text-neutral-900">{g.name}</span>
                      </span>
                      <span className="flex items-center gap-1.5 text-xs">
                        {available ? (
                          <span className="inline-flex items-center gap-1 text-emerald-700 font-medium">
                            <Check className="h-3.5 w-3.5" /> Configured
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-red-600 font-medium">
                            <X className="h-3.5 w-3.5" /> Not configured
                          </span>
                        )}
                        {available && sandbox && (
                          <span className="rounded bg-amber-50 border border-amber-200 text-amber-800 px-1.5 py-0.5 text-[11px] font-medium">
                            Sandbox
                          </span>
                        )}
                      </span>
                    </span>
                    <span className="ml-6 text-xs text-neutral-500">{g.subtitle}</span>
                  </label>
                );
              })}
            </div>
          </section>

          {/* Per-Category Gateway Rules */}
          <section className="rounded-md border border-neutral-200 bg-white overflow-hidden">
            <div className="px-6 py-4 border-b border-neutral-200 flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <h2 className="text-base font-semibold text-neutral-900">Category Payment Gateway Routing</h2>
                <p className="text-xs text-neutral-500 mt-0.5">
                  Subcategories automatically inherit their parent category&apos;s gateway unless overridden.
                </p>
              </div>
              <span className="text-xs font-medium text-neutral-600">
                {Object.keys(categoryGateways).length} category {Object.keys(categoryGateways).length === 1 ? "override" : "overrides"}
              </span>
            </div>

            {categories.length === 0 ? (
              <div className="p-8 text-center text-sm text-neutral-500">
                No categories found. Add categories first under Commerce &rarr; Categories.
              </div>
            ) : (
              <div>{categories.map((cat) => renderCategoryRow(cat, 0))}</div>
            )}
          </section>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={saving}
              className="inline-flex h-10 items-center gap-2 rounded-md bg-neutral-900 px-5 text-sm font-semibold text-white hover:bg-neutral-800 disabled:opacity-50"
            >
              {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
              Save Payment Gateways
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
