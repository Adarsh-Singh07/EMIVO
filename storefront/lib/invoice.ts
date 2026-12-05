import { API_URL, getAccessToken, getRefreshToken, removeTokens, setTokens } from "./api-client";

async function tryRefreshAccessToken(): Promise<string | null> {
  const refresh = getRefreshToken();
  if (!refresh) return null;
  try {
    const res = await fetch(`${API_URL}/auth/refresh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refresh }),
    });
    if (!res.ok) {
      removeTokens();
      return null;
    }
    const data = await res.json();
    if (data?.access_token && data?.refresh_token) {
      setTokens(data.access_token, data.refresh_token);
      return data.access_token;
    }
    return null;
  } catch {
    return null;
  }
}

/**
 * Fetch the print-ready GST Tax Invoice HTML with customer Bearer auth
 * (stored in cookies, not localStorage) and open it cleanly in a new tab
 * or file download without leaking tokens in browser URLs.
 */
export async function openOrderInvoice(orderId: string, orderNumber?: string): Promise<void> {
  let token = getAccessToken();
  if (!token) {
    token = (await tryRefreshAccessToken()) ?? undefined;
  }
  if (!token) {
    throw new Error("Please sign in to download your tax invoice.");
  }

  // Open target tab synchronously on click so mobile Chrome/Safari do not block it
  const popup = typeof window !== "undefined" ? window.open("", "_blank") : null;

  const fetchInvoice = (bearer: string) =>
    fetch(`${API_URL}/orders/${orderId}/invoice`, {
      headers: { Authorization: `Bearer ${bearer}` },
    });

  try {
    let res = await fetchInvoice(token);
    if (res.status === 401) {
      const fresh = await tryRefreshAccessToken();
      if (fresh) {
        res = await fetchInvoice(fresh);
      }
    }
    if (!res.ok) {
      const data = await res.json().catch(() => ({}) as Record<string, unknown>);
      const msg =
        (typeof data.error === "string" && data.error) ||
        (typeof data.detail === "string" && data.detail) ||
        `Invoice unavailable (${res.status})`;
      throw new Error(msg);
    }

    const html = await res.text();
    const blob = new Blob([html], { type: "text/html;charset=utf-8" });
    const blobUrl = URL.createObjectURL(blob);
    if (popup) {
      popup.location.href = blobUrl;
    } else {
      const a = document.createElement("a");
      a.href = blobUrl;
      a.download = `Tax-Invoice-${orderNumber || orderId}.html`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }
    setTimeout(() => URL.revokeObjectURL(blobUrl), 60_000);
  } catch (err) {
    if (popup) {
      try {
        popup.close();
      } catch {
        // ignore cross-origin/closed error
      }
    }
    throw err;
  }
}
