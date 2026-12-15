import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiClient } from "@/api/client";
import { extractApiError } from "@/api/errors";

export function ForgotPasswordPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState<"request" | "reset">("request");
  const [email, setEmail] = useState("");
  const [otp, setOtp] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const requestReset = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const res = await apiClient.post("/auth/forgot-password", { email });
      setMessage(res.data.message);
      setStep("reset");
    } catch (err: unknown) {
      setError(extractApiError(err, "Unable to send reset code."));
    }
  };

  const submitReset = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await apiClient.post("/auth/reset-password", {
        email,
        token_or_otp: otp,
        new_password: newPassword,
      });
      navigate("/login");
    } catch (err: unknown) {
      setError(extractApiError(err, "Invalid or expired reset code."));
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-background px-4">
      <div className="w-full max-w-md bg-card border border-border rounded-2xl p-6">
        <h1 className="text-xl font-bold">Password Recovery</h1>
        {message && <div className="mt-3 p-3 rounded-lg bg-emerald-500/10 text-emerald-600 text-xs">{message}</div>}
        {error && <div className="mt-3 p-3 rounded-lg bg-red-500/10 text-red-600 text-xs">{error}</div>}

        {step === "request" ? (
          <form onSubmit={requestReset} className="mt-4 space-y-4">
            <div>
              <label className="block text-sm font-medium mb-1">Registered Email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </div>
            <button className="w-full py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium">
              Send Reset Code
            </button>
          </form>
        ) : (
          <form onSubmit={submitReset} className="mt-4 space-y-4">
            <div>
              <label className="block text-sm font-medium mb-1">6-Digit OTP</label>
              <input
                required
                value={otp}
                onChange={(e) => setOtp(e.target.value)}
                className="w-full px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </div>
            <div>
              <label className="block text-sm font-medium mb-1">New Password</label>
              <input
                type="password"
                required
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                className="w-full px-3 py-2 rounded-lg border border-border bg-background text-sm"
              />
            </div>
            <button className="w-full py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium">
              Reset Password
            </button>
          </form>
        )}
        <div className="mt-4 text-center">
          <Link to="/login" className="text-xs text-primary hover:underline">
            Back to Login
          </Link>
        </div>
      </div>
    </div>
  );
}
