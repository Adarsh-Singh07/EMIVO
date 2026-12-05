"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth-context";
import { apiClient } from "@/lib/api-client";
import { toast } from "sonner";
import { ArrowLeft, User, Mail, Lock, Phone, Eye, EyeOff, Loader2, Trash2, AlertTriangle, CheckCircle2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";

export default function ProfilePage() {
  const { user, refreshUser, logout, requestOtp, verifyOtp } = useAuth();
  const router = useRouter();

  /* ── Profile state ── */
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [saving, setSaving] = useState(false);
  const [verifyingEmail, setVerifyingEmail] = useState(false);
  const [emailOtpCode, setEmailOtpCode] = useState("");
  const [sendingEmailOtp, setSendingEmailOtp] = useState(false);
  const [confirmingEmailOtp, setConfirmingEmailOtp] = useState(false);

  /* ── Password state ── */
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [changingPw, setChangingPw] = useState(false);

  /* ── Delete account state ── */
  const [confirmText, setConfirmText] = useState("");
  const [deleting, setDeleting] = useState(false);

  const needsEmailSetup = Boolean(
    user && (!user.email || user.email.trim().toLowerCase().endsWith("@users.elektrix.in"))
  );

  useEffect(() => {
    if (user) {
      setFirstName(user.first_name || "");
      setLastName(user.last_name || "");
      const rawEmail = (user.email || "").trim();
      setEmail(rawEmail.toLowerCase().endsWith("@users.elektrix.in") ? "" : rawEmail);
      setPhone(String((user as any).phone || "").replace(/\D/g, "").slice(-10));
    }
  }, [user]);

  const handleUpdate = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedEmail = email.trim().toLowerCase();
    if (!trimmedEmail || trimmedEmail.endsWith("@users.elektrix.in")) {
      toast.error("Please enter your real email address");
      return;
    }
    if (phone && !/^\d{10}$/.test(phone)) {
      toast.error("Mobile number must be exactly 10 digits");
      return;
    }
    setSaving(true);
    try {
      await apiClient.put("/users/me", {
        first_name: firstName,
        last_name: lastName,
        email: trimmedEmail,
        ...(phone ? { phone } : {}),
      });
      await refreshUser();
      toast.success("Profile updated successfully");
    } catch (err: any) {
      toast.error(err.message || "Failed to update profile");
    } finally {
      setSaving(false);
    }
  };

  const handleRequestEmailOtp = async () => {
    if (!email) return;
    setSendingEmailOtp(true);
    try {
      await requestOtp({ email });
      setVerifyingEmail(true);
      toast.success(`Verification code sent to ${email}`);
    } catch (err: any) {
      toast.error(err.message || "Failed to send code");
    } finally {
      setSendingEmailOtp(false);
    }
  };

  const handleConfirmEmailOtp = async () => {
    if (emailOtpCode.length !== 6) {
      toast.error("Enter the 6-digit code");
      return;
    }
    setConfirmingEmailOtp(true);
    try {
      await verifyOtp({ email }, emailOtpCode);
      await refreshUser();
      setVerifyingEmail(false);
      setEmailOtpCode("");
      toast.success("Email verified successfully!");
    } catch (err: any) {
      toast.error(err.message || "Invalid or expired code");
    } finally {
      setConfirmingEmailOtp(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!currentPassword) {
      toast.error("Enter your current password");
      return;
    }
    if (newPassword.length < 8) {
      toast.error("New password must be at least 8 characters");
      return;
    }
    if (newPassword !== confirmPassword) {
      toast.error("New passwords do not match");
      return;
    }
    setChangingPw(true);
    try {
      await apiClient.post("/auth/change-password", {
        current_password: currentPassword,
        new_password: newPassword,
      });
      toast.success("Password changed successfully");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
    } catch (err: any) {
      toast.error(err.message || "Failed to change password. Check your current password.");
    } finally {
      setChangingPw(false);
    }
  };

  if (!user) return null;

  return (
    <div className="max-w-[800px] mx-auto px-4 sm:px-6 py-8">
      <Link
        href="/account"
        className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-neutral-500 hover:text-neutral-950 mb-8 transition-colors"
      >
        <ArrowLeft className="w-4 h-4" /> Back to Account
      </Link>

      <h1 className="text-2xl font-bold tracking-tight mb-8">Your Profile</h1>

      {needsEmailSetup && (
        <div className="mb-6 rounded-2xl border border-neutral-300 bg-neutral-50 p-4 text-sm text-neutral-900">
          <p className="font-semibold">Add your email address</p>
          <p className="text-neutral-600 mt-0.5">
            Enter your personal email below and save to receive order confirmations, GST invoices, and back-in-stock alerts.
          </p>
        </div>
      )}

      {/* Profile form */}
      <div className="bg-white border border-neutral-200 rounded-3xl p-6 sm:p-8 mb-6">
        <h2 className="text-base font-semibold mb-6 flex items-center gap-2">
          <User className="w-5 h-5 text-neutral-500" /> Personal Information
        </h2>
        <form onSubmit={handleUpdate} className="space-y-5">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-5">
            <div className="space-y-1.5">
              <label className="text-sm font-medium text-neutral-700">First Name</label>
              <input
                type="text"
                value={firstName}
                onChange={(e) => setFirstName(e.target.value)}
                className="block w-full px-4 py-2.5 border border-neutral-300 rounded-xl focus:ring-2 focus:ring-neutral-950 focus:border-neutral-950 outline-none text-sm"
                required
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-sm font-medium text-neutral-700">Last Name</label>
              <input
                type="text"
                value={lastName}
                onChange={(e) => setLastName(e.target.value)}
                className="block w-full px-4 py-2.5 border border-neutral-300 rounded-xl focus:ring-2 focus:ring-neutral-950 focus:border-neutral-950 outline-none text-sm"
                required
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-sm font-medium text-neutral-700 flex items-center">
                Email Address
                {needsEmailSetup ? (
                  <span className="inline-flex items-center gap-1 text-xs text-neutral-700 bg-neutral-100 border border-neutral-300 px-2 py-0.5 rounded-full font-medium ml-2">
                    Required
                  </span>
                ) : user.is_email_verified ? (
                  <span className="inline-flex items-center gap-1 text-xs text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded-full font-medium ml-2">
                    <CheckCircle2 className="w-3 h-3" /> Verified
                  </span>
                ) : (
                  <span className="inline-flex items-center gap-1 text-xs text-neutral-700 bg-neutral-100 px-2 py-0.5 rounded-full font-medium ml-2">
                    Unverified
                  </span>
                )}
              </label>
              {!needsEmailSetup && !user.is_email_verified && !verifyingEmail && (
                <button
                  type="button"
                  onClick={handleRequestEmailOtp}
                  disabled={sendingEmailOtp}
                  className="text-xs text-neutral-900 font-medium hover:underline underline-offset-2 flex items-center gap-1"
                >
                  {sendingEmailOtp ? <Loader2 className="w-3 h-3 animate-spin" /> : null}
                  Verify Email
                </button>
              )}
            </div>
            <div className="relative">
              <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-neutral-600">
                <Mail className="h-4 w-4" />
              </div>
              <input
                id="profile-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="block w-full pl-10 pr-3 py-2.5 border border-neutral-300 rounded-xl focus:ring-2 focus:ring-neutral-950 focus:border-neutral-950 outline-none text-sm"
                required
              />
            </div>
            {verifyingEmail && (
              <div className="mt-2 p-3 bg-neutral-50 border border-neutral-200 rounded-xl flex items-center gap-2">
                <input
                  type="text"
                  maxLength={6}
                  placeholder="Enter 6-digit code"
                  value={emailOtpCode}
                  onChange={(e) => setEmailOtpCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                  className="w-36 px-3 py-1.5 border border-neutral-300 rounded-lg text-sm text-center font-semibold tracking-widest outline-none focus:border-neutral-950"
                />
                <button
                  type="button"
                  onClick={handleConfirmEmailOtp}
                  disabled={confirmingEmailOtp || emailOtpCode.length !== 6}
                  className="px-3 py-1.5 bg-neutral-950 text-white rounded-lg text-xs font-medium hover:bg-neutral-800 disabled:opacity-50"
                >
                  {confirmingEmailOtp ? "Verifying..." : "Confirm"}
                </button>
                <button
                  type="button"
                  onClick={() => setVerifyingEmail(false)}
                  className="text-xs text-neutral-500 hover:text-neutral-700 ml-1"
                >
                  Cancel
                </button>
              </div>
            )}
          </div>

          <div className="space-y-1.5">
            <label className="text-sm font-medium text-neutral-700">
              Mobile Number <span className="text-neutral-400 text-xs font-normal">(optional)</span>
            </label>
            <div className="relative">
              <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-neutral-400">
                <Phone className="h-4 w-4" />
              </div>
              <input
                type="tel"
                value={phone}
                onChange={(e) => setPhone(e.target.value.replace(/\D/g, "").slice(0, 10))}
                placeholder="10-digit mobile number"
                maxLength={10}
                className="block w-full pl-10 pr-3 py-2.5 border border-neutral-300 rounded-xl focus:ring-2 focus:ring-neutral-950 focus:border-neutral-950 outline-none text-sm"
              />
            </div>
            {phone && !/^\d{10}$/.test(phone) && (
              <p className="text-xs text-red-500">Must be exactly 10 digits</p>
            )}
          </div>

          <div className="pt-2 flex justify-end">
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-2 px-6 py-2.5 bg-neutral-950 text-white rounded-full text-sm font-semibold hover:bg-neutral-800 disabled:opacity-50 transition-colors"
            >
              {saving && <Loader2 className="w-4 h-4 animate-spin" />}
              {saving ? "Saving…" : "Save Changes"}
            </button>
          </div>
        </form>
      </div>

      {/* Change password */}
      <div className="bg-white border border-neutral-200 rounded-3xl p-6 sm:p-8">
        <h2 className="text-base font-semibold mb-6 flex items-center gap-2">
          <Lock className="w-5 h-5 text-neutral-500" /> Change Password
        </h2>
        <form onSubmit={handleChangePassword} className="space-y-5">
          <div className="space-y-1.5">
            <label className="text-sm font-medium text-neutral-700">Current Password</label>
            <div className="relative">
              <input
                type={showCurrent ? "text" : "password"}
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                placeholder="Enter current password"
                className="block w-full px-4 pr-10 py-2.5 border border-neutral-300 rounded-xl focus:ring-2 focus:ring-neutral-950 focus:border-neutral-950 outline-none text-sm"
                required
              />
              <button
                type="button"
                onClick={() => setShowCurrent((v) => !v)}
                className="absolute inset-y-0 right-0 pr-3 flex items-center text-neutral-400 hover:text-neutral-700"
              >
                {showCurrent ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="text-sm font-medium text-neutral-700">New Password</label>
            <div className="relative">
              <input
                type={showNew ? "text" : "password"}
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="At least 8 characters"
                minLength={8}
                className="block w-full px-4 pr-10 py-2.5 border border-neutral-300 rounded-xl focus:ring-2 focus:ring-neutral-950 focus:border-neutral-950 outline-none text-sm"
                required
              />
              <button
                type="button"
                onClick={() => setShowNew((v) => !v)}
                className="absolute inset-y-0 right-0 pr-3 flex items-center text-neutral-400 hover:text-neutral-700"
              >
                {showNew ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="text-sm font-medium text-neutral-700">Confirm New Password</label>
            <div className="relative">
              <input
                type={showConfirm ? "text" : "password"}
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                placeholder="Repeat new password"
                className="block w-full px-4 pr-10 py-2.5 border border-neutral-300 rounded-xl focus:ring-2 focus:ring-neutral-950 focus:border-neutral-950 outline-none text-sm"
                required
              />
              <button
                type="button"
                onClick={() => setShowConfirm((v) => !v)}
                className="absolute inset-y-0 right-0 pr-3 flex items-center text-neutral-400 hover:text-neutral-700"
              >
                {showConfirm ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
            {confirmPassword && newPassword !== confirmPassword && (
              <p className="text-xs text-red-500">Passwords do not match</p>
            )}
          </div>

          <div className="pt-2 flex justify-end">
            <button
              type="submit"
              disabled={changingPw}
              className="inline-flex items-center gap-2 px-6 py-2.5 bg-neutral-950 text-white rounded-full text-sm font-semibold hover:bg-neutral-800 disabled:opacity-50 transition-colors"
            >
              {changingPw && <Loader2 className="w-4 h-4 animate-spin" />}
              {changingPw ? "Updating…" : "Change Password"}
            </button>
          </div>
        </form>
      </div>

      {/* Danger zone: self-service account deletion */}
      <div className="rounded-2xl border border-red-200 bg-red-50/60 p-5 sm:p-6">
        <div className="flex items-center gap-2 text-red-700">
          <AlertTriangle className="w-5 h-5" />
          <h2 className="text-base font-bold">Delete your account</h2>
        </div>
        <p className="mt-2 text-sm text-red-700/80 leading-relaxed">
          This permanently removes your personal details and signs you out of every device.
          Your order and payment history is kept for the store&apos;s records, but the account
          can no longer sign in. This cannot be undone.
        </p>
        <div className="mt-4">
          <label className="block text-xs font-semibold text-red-700 mb-1.5">
            Type the word <b>DELETE</b> to confirm
          </label>
          <input
            type="text"
            value={confirmText}
            onChange={(e) => setConfirmText(e.target.value)}
            placeholder="DELETE"
            className="w-full h-10 px-4 rounded-xl border border-red-200 bg-white text-sm outline-none focus:border-red-500 focus:ring-1 focus:ring-red-500 transition-colors"
          />
        </div>
        <div className="mt-4 flex items-center justify-end gap-3">
          <button
            type="button"
            onClick={async () => {
              if (confirmText.trim().toUpperCase() !== "DELETE") return;
              setDeleting(true);
              try {
                await apiClient.delete("/users/me");
                toast.success("Your account has been deleted.");
                await logout();
                router.push("/");
              } catch {
                toast.error("Could not delete your account. Please try again.");
                setDeleting(false);
              }
            }}
            disabled={confirmText.trim().toUpperCase() !== "DELETE" || deleting}
            className="inline-flex items-center gap-2 px-5 py-2.5 bg-red-600 text-white rounded-full text-sm font-semibold hover:bg-red-700 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
          >
            {deleting && <Loader2 className="w-4 h-4 animate-spin" />}
            <Trash2 className="w-4 h-4" />
            {deleting ? "Deleting…" : "Delete my account"}
          </button>
        </div>
      </div>
    </div>
  );
}
