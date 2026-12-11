"use client";

import { useEffect, useState } from "react";
import { X, Loader2 } from "lucide-react";
import { apiClient, ApiError } from "@/lib/api-client";
import { toast } from "sonner";

export interface SellerCategoryNode {
  id: string;
  name: string;
  slug: string;
  parent_id?: string | null;
  children?: SellerCategoryNode[];
}

interface AddSubcategoryModalProps {
  open: boolean;
  onClose: () => void;
  categories: SellerCategoryNode[];
  defaultParentId?: string;
  onAdded?: (res: { id: string; name: string; parent_id?: string | null; status: string }) => void | Promise<void>;
}

function toTitleCase(str: string): string {
  return str
    .trim()
    .split(/\s+/)
    .map((w) => {
      if (["PC", "PCS", "GPS", "TWS", "ANC", "5G", "4G", "LED", "USB", "&"].includes(w.toUpperCase())) {
        return w.toUpperCase();
      }
      return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase();
    })
    .join(" ");
}

export function AddSubcategoryModal({
  open,
  onClose,
  categories,
  defaultParentId = "",
  onAdded,
}: AddSubcategoryModalProps) {
  const [parentId, setParentId] = useState(defaultParentId);
  const [name, setName] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (open) {
      setParentId(defaultParentId || categories[0]?.id || "");
      setName("");
    }
  }, [open, defaultParentId, categories]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = name.trim();
    if (!clean) {
      toast.error("Please enter a category name");
      return;
    }
    setSubmitting(true);
    try {
      const res = await apiClient.post<{
        id: string;
        name: string;
        slug?: string;
        parent_id?: string | null;
        status: string;
        message: string;
      }>("/seller/categories/suggest", {
        name: toTitleCase(clean),
        parent_id: parentId || null,
      });
      toast.success(res.message || "Category saved");
      if (onAdded) {
        await onAdded({
          id: res.id,
          name: res.name,
          parent_id: parentId || null,
          status: res.status,
        });
      }
      onClose();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not add category");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/50"
      role="dialog"
      aria-modal="true"
      aria-labelledby="add-subcat-title"
    >
      <div className="bg-white rounded-xl max-w-md w-full p-6 border border-neutral-200 space-y-4">
        <div className="flex items-start justify-between border-b border-neutral-200 pb-3">
          <div>
            <h3 id="add-subcat-title" className="text-sm font-semibold text-neutral-900">
              {parentId ? "Add Subcategory" : "Request Main Category"}
            </h3>
            <p className="text-xs text-neutral-600 mt-0.5">
              {parentId
                ? "Subcategories added under approved main categories (like Fashion) are ready to use right away."
                : "New top-level main categories go to Admin review."}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="p-1 text-neutral-600 hover:text-neutral-900 rounded-md"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="subcat-parent" className="block text-xs font-semibold text-neutral-800">
              Main Category
            </label>
            <select
              id="subcat-parent"
              value={parentId}
              onChange={(e) => setParentId(e.target.value)}
              className="ex-input mt-1.5 w-full rounded-lg border border-neutral-300 px-3 py-2 text-xs text-neutral-900 bg-white focus:outline-none focus:ring-2 focus:ring-neutral-900"
            >
              <option value="">-- Request a new top-level category --</option>
              {categories.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="subcat-name" className="block text-xs font-semibold text-neutral-800">
              {parentId ? "Subcategory Name" : "New Category Name"}
            </label>
            <input
              id="subcat-name"
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={parentId ? "e.g. Men's T-Shirts, Ethnic Wear, Footwear" : "e.g. Home Security"}
              className="ex-input mt-1.5 w-full rounded-lg border border-neutral-300 px-3 py-2 text-xs text-neutral-900 placeholder:text-neutral-500 focus:outline-none focus:ring-2 focus:ring-neutral-900"
            />
          </div>

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 rounded-lg text-xs font-medium text-neutral-700 hover:bg-neutral-100"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-neutral-950 text-white text-xs font-semibold hover:bg-neutral-800 disabled:opacity-50"
            >
              {submitting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              {parentId ? "Add Subcategory" : "Submit for Review"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
