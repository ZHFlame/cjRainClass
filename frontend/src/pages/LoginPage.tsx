import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import type { Me } from "../types";

interface LoginPageProps {
  onDone: (me: Me) => void;
}

export function LoginPage({ onDone }: LoginPageProps) {
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const me = await api.post<Me>("/api/auth/login", { username, password });
      onDone(me);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "登录失败，请重试");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-orb orb-a" />
      <div className="auth-orb orb-b" />
      <div className="auth-card">
        <div className="auth-brand">
          <span className="brand-mark large">雨</span>
          <div>
            <h1>雨课堂签到台</h1>
            <p>个人自托管 · 管理员登录</p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="stack">
          <label className="field">
            <span>用户名</span>
            <input
              className="input"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              autoComplete="username"
              required
            />
          </label>
          <label className="field">
            <span>密码</span>
            <input
              className="input"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
              required
            />
          </label>

          {error ? <div className="form-error">{error}</div> : null}

          <button className="btn btn-primary btn-block" disabled={busy}>
            {busy ? "正在登录…" : "登录"}
          </button>
        </form>

        <p className="muted small center">
          这是本应用的管理员账号，不是雨课堂账号。雨课堂账号在登录后扫码添加。
        </p>
      </div>
    </div>
  );
}
