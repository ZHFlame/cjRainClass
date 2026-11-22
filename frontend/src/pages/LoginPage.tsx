import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { Disclaimer } from "../components/Disclaimer";
import type { Me } from "../types";

interface LoginPageProps {
  onDone: (me: Me) => void;
}

export function LoginPage({ onDone }: LoginPageProps) {
  const [studentNumber, setStudentNumber] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const me = await api.post<Me>("/api/auth/login", {
        student_number: studentNumber,
        password,
      });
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
          <span className="brand-mark large">R</span>
          <div>
            <h1>RainClass</h1>
            <p>个人自托管 · 用户登录</p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="stack">
          <label className="field">
            <span>学号 / 账号</span>
            <input
              className="input"
              value={studentNumber}
              onChange={(event) => setStudentNumber(event.target.value)}
              placeholder="请输入学号"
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
          本应用不开放注册。账号由管理员创建；登录后可在“账号”页扫码添加自己的雨课堂账号。
        </p>

        <Disclaimer compact />
      </div>
    </div>
  );
}
