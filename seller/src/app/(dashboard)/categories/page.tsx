"use client";

import { useCallback, useEffect, useState } from "react";
import { FolderPlus, FolderTree, Search, RefreshCw } from "lucide-react";
import { apiClient, ApiError } from "@/lib/api-client";
import { AddSubcategoryModal, type SellerCategoryNode } from "@/components/AddSubcategoryModal";
import { toast } from "sonner";

export default function SellerCategoriesPage() {
  const [categories, setCategories] = useState<SellerCategoryNode[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState("");
  const [modalOpen, setModalOpen] = useState(false);
  const [defaultParentId, setDefaultParentId] = useState<string>("");

  const loadCategories = useCallback(async () => {
    try {
      setLoading(true);
      const data = await apiClient.get<SellerCategoryNode[]>("/seller/categories");
      setCategories(Array.isArray(data) ? data : []);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Failed to load categories");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadCategories();
  }, [loadCategories]);

  const filtered = categories.filter((c) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    if (c.name.toLowerCase().includes(q)) return true;
    return (c.children || []).some((sub) => sub.name.toLowerCase().includes(q));
  });

  const openForParent = (parentId = "") => {
    setDefaultParentId(parentId);
    setModalOpen(true);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-neutral-900 flex items-center gap-2.5">
            <FolderTree className="w-5 h-5 text-neutral-700" />
            Categories &amp; Subcategories
          </h1>
          <p className="text-xs sm:text-sm text-neutral-600 mt-1">
            Browse marketplace categories and add subcategories (for example under Fashion) for your listings.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={loadCategories}
            className="inline-flex items-center gap-1.5 h-9 px-3 rounded-lg border border-neutral-300 bg-white text-xs font-medium text-neutral-800 hover:bg-neutral-50"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
          <button
            type="button"
            onClick={() => openForParent(categories.find((c) => c.slug === "fashion")?.id || categories[0]?.id || "")}
            className="inline-flex items-center gap-1.5 h-9 px-4 rounded-lg bg-neutral-950 text-white text-xs font-semibold hover:bg-neutral-800"
          >
            <FolderPlus className="w-4 h-4" /> Add Subcategory
          </button>
        </div>
      </div>

      <div className="relative max-w-sm">
        <Search className="w-4 h-4 text-neutral-600 absolute left-3 top-1/2 -translate-y-1/2" />
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search Fashion, Mobiles, or subcategory..."
          aria-label="Search categories"
          className="w-full h-10 pl-9 pr-3 rounded-lg border border-neutral-300 bg-white text-xs text-neutral-900 placeholder:text-neutral-500 focus:outline-none focus:ring-2 focus:ring-neutral-900"
        />
      </div>

      <div className="rounded-xl border border-neutral-200 bg-white overflow-hidden">
        {loading ? (
          <div className="p-8 text-center text-xs text-neutral-600">Loading categories…</div>
        ) : filtered.length === 0 ? (
          <div className="p-8 text-center text-xs text-neutral-600">
            No matching categories found.
          </div>
        ) : (
          <div className="divide-y divide-neutral-200">
            {filtered.map((cat) => {
              const subs = cat.children || [];
              return (
                <div key={cat.id} className="p-4 sm:p-5 flex flex-col gap-3">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <h2 className="text-sm font-semibold text-neutral-950">{cat.name}</h2>
                      <p className="text-xs text-neutral-600">
                        /{cat.slug} · {subs.length} {subs.length === 1 ? "subcategory" : "subcategories"}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => openForParent(cat.id)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-neutral-300 bg-white text-xs font-semibold text-neutral-900 hover:bg-neutral-50"
                    >
                      <FolderPlus className="w-3.5 h-3.5 text-emerald-700" />
                      Add Subcategory under {cat.name}
                    </button>
                  </div>

                  {subs.length > 0 ? (
                    <div className="flex flex-wrap gap-2">
                      {subs.map((sub) => (
                        <span
                          key={sub.id}
                          className="inline-flex items-center px-2.5 py-1 rounded-md bg-neutral-100 border border-neutral-200 text-xs font-medium text-neutral-800"
                        >
                          {sub.name}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <p className="text-xs text-neutral-600">
                      No subcategories yet — use &ldquo;Add Subcategory under {cat.name}&rdquo; to create one.
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <AddSubcategoryModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        categories={categories}
        defaultParentId={defaultParentId}
        onAdded={async () => {
          await loadCategories();
        }}
      />
    </div>
  );
}
