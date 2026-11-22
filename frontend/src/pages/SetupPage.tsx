import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { Disclaimer } from "../components/Disclaimer";
import type { Me } from "../types";
import { ShieldIcon } from "../components/Icons";

interface SetupPageProps {
  onDone: (me: Me) => void;
}

export function SetupPage({ onDone }: SetupPageProps) {
  const [name, setName] = useState("");
  const [studentNumber, setStudentNumber] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError("");
    if (!name.trim() || !studentNumber.trim()) {
      setError("姓名和学号不能为空");
      return;
    }
    if (password.length < 8) {
      setError("密码至少 8 位");
      return;
    }
    if (password !== confirm) {
      setError("两次输入的密码不一致");
      return;
    }
    setBusy(true);
    try {
      const me = await api.post<Me>("/api/setup", {
        name: name.trim(),
        student_number: studentNumber.trim(),
        password,
      });
      onDone(me);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "初始化失败，请重试");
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
            <p>个人自托管 · 首次初始化</p>
          </div>
        </div>

        <div className="auth-intro">
          <ShieldIcon size={20} />
          <p>
            这是首次启动。创建一个管理员账号（姓名、学号/账号、密码），之后由管理员在“用户”页添加其他用户。
            这不是雨课堂密码。
          </p>
        </div>

        <form onSubmit={handleSubmit} className="stack">
          <label className="field">
            <span>姓名</span>
            <input
              className="input"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="管理员姓名"
              autoComplete="name"
              required
            />
          </label>
          <label className="field">
            <span>学号 / 账号</span>
            <input
              className="input"
              value={studentNumber}
              onChange={(event) => setStudentNumber(event.target.value)}
              placeholder="用于登录本应用的账号"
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
              placeholder="至少 8 位"
              autoComplete="new-password"
              required
            />
          </label>
          <label className="field">
            <span>确认密码</span>
            <input
              className="input"
              type="password"
              value={confirm}
              onChange={(event) => setConfirm(event.target.value)}
              autoComplete="new-password"
              required
            />
          </label>

          {error ? <div className="form-error">{error}</div> : null}

          <button className="btn btn-primary btn-block" disabled={busy}>
            {busy ? "正在初始化…" : "完成初始化"}
          </button>
        </form>

        <p className="muted small center">
          数据保存在本机 data/ 目录；雨课堂 Cookie 使用 Fernet 加密后落库。
        </p>

        <Disclaimer compact />
      </div>
    </div>
  );
}
