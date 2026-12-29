"use client";

import { useState } from "react";
import { Lock, ShieldCheck } from "lucide-react";
import { apiFetch } from "@/lib/api";

interface AuthGateProps {
  onAuthenticated: () => void;
}

export function AuthGate({ onAuthenticated }: AuthGateProps) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!password.trim()) {
      setError("请输入访问密码");
      return;
    }
    setLoading(true);
    setError("");
    try {
      await apiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      onAuthenticated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "密码校验失败");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-terminal-bg flex items-center justify-center p-4">
      <div className="panel w-full max-w-md p-6 shadow-2xl">
        <div className="flex items-center gap-3 mb-5">
          <div className="w-10 h-10 rounded-lg bg-sky-500/15 border border-sky-500/30 flex items-center justify-center text-sky-400">
            <Lock className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-lg font-semibold text-terminal-text">DINGPAN 量化研判终端</h1>
            <p className="text-xs text-terminal-muted">已启用公网访问门禁，请输入访问密码解锁</p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label htmlFor="access-password" className="block text-xs text-slate-300 mb-1.5">
              访问密码
            </label>
            <input
              id="access-password"
              type="password"
              autoFocus
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="输入 APP_ACCESS_PASSWORD"
              className="w-full rounded-md bg-terminal-bg border border-terminal-border px-3 py-2 text-sm text-terminal-text focus:outline-none focus:border-sky-400"
            />
          </div>
          {error && (
            <p role="alert" className="text-xs text-rose-400 bg-rose-500/10 border border-rose-500/30 rounded px-3 py-2">
              {error}
            </p>
          )}
          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 rounded-md bg-sky-600 hover:bg-sky-500 disabled:opacity-50 text-white text-sm font-medium flex items-center justify-center gap-2 transition"
          >
            <ShieldCheck className="w-4 h-4" />
            {loading ? "校验中..." : "解锁进入终端"}
          </button>
        </form>
      </div>
    </div>
  );
}
