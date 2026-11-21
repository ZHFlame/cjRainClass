import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import type { AppSettings, Me } from "../types";
import { useToast } from "../components/Toast";
import { ShieldIcon } from "../components/Icons";
import { useInstallPrompt } from "../lib/pwa";

interface SettingsPageProps {
  me: Me;
}

export function SettingsPage({ me }: SettingsPageProps) {
  const toast = useToast();
  const { canInstall, installed, install } = useInstallPrompt();
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [error, setError] = useState("");
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .get<AppSettings>("/api/settings")
      .then((data) => {
        if (!cancelled) setSettings(data);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof ApiError ? err.message : "加载设置失败");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function handlePassword(event: FormEvent) {
    event.preventDefault();
    if (newPassword.length < 8) {
      toast("新密码至少 8 位", "error");
      return;
    }
    if (newPassword !== confirm) {
      toast("两次输入的新密码不一致", "error");
      return;
    }
    setBusy(true);
    try {
      await api.post("/api/auth/password", {
        old_password: oldPassword,
        new_password: newPassword,
      });
      toast("密码已更新", "success");
      setOldPassword("");
      setNewPassword("");
      setConfirm("");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "修改密码失败", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack-lg">
      <section className="page-head">
        <div>
          <p className="eyebrow">Settings</p>
          <h1>设置</h1>
          <p className="muted">查看账号与运行参数，并修改登录密码。</p>
        </div>
      </section>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      <div className="settings-grid">
        <section className="card settings-card">
          <div className="card-head">
            <h2>我的账号</h2>
            <span className={`badge ${me.role === "admin" ? "badge-warning" : "badge-info"}`}>
              {me.role === "admin" ? "管理员" : "普通用户"}
            </span>
          </div>
          <dl className="settings-list">
            <div>
              <dt>姓名</dt>
              <dd>{me.name}</dd>
            </div>
            <div>
              <dt>学号 / 登录账号</dt>
              <dd className="mono">{me.student_number}</dd>
            </div>
            <div>
              <dt>角色</dt>
              <dd>{me.role === "admin" ? "管理员" : "普通用户"}</dd>
            </div>
          </dl>
        </section>

        <section className="card settings-card">
          <div className="card-head">
            <h2>运行参数</h2>
            <span className="badge badge-info">只读</span>
          </div>
          <dl className="settings-list">
            <div>
              <dt>签到来源 source</dt>
              <dd className="mono">{settings?.checkin_source ?? "—"}</dd>
            </div>
            <div>
              <dt>上游地址</dt>
              <dd className="mono break">{settings?.upstream_base_url ?? "—"}</dd>
            </div>
            <div>
              <dt>二维码有效期</dt>
              <dd>{settings ? `${settings.qr_ttl_seconds} 秒` : "—"}</dd>
            </div>
            <div>
              <dt>版本</dt>
              <dd>{settings?.version ?? "—"}</dd>
            </div>
          </dl>
        </section>

        <section className="card settings-card full">
          <div className="card-head">
            <h2>安装到桌面</h2>
            <span className={`badge ${installed ? "badge-success" : "badge-info"}`}>
              {installed ? "已安装" : "PWA"}
            </span>
          </div>
          {installed ? (
            <p className="muted small">当前已以独立应用方式运行。签到功能在桌面图标中同样可用。</p>
          ) : canInstall ? (
            <div className="install-row">
              <p className="muted small">
                安装到桌面后可以像普通 App 一样打开，离线时也能显示应用外壳。
              </p>
              <button className="btn btn-primary" onClick={install}>
                安装到桌面
              </button>
            </div>
          ) : (
            <p className="muted small">
              在浏览器菜单中选择“添加到主屏幕 / 安装应用”。iPhone 请使用 Safari 的分享菜单 → “添加到主屏幕”。
              需要 HTTPS（本机 127.0.0.1 也可以）。
            </p>
          )}
        </section>

        <section className="card settings-card full">
          <div className="card-head">
            <h2>修改登录密码</h2>
          </div>
          <form className="stack" onSubmit={handlePassword}>
            <label className="field">
              <span>原密码</span>
              <input
                className="input"
                type="password"
                value={oldPassword}
                onChange={(event) => setOldPassword(event.target.value)}
                autoComplete="current-password"
                required
              />
            </label>
            <label className="field">
              <span>新密码</span>
              <input
                className="input"
                type="password"
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
                placeholder="至少 8 位"
                autoComplete="new-password"
                required
              />
            </label>
            <label className="field">
              <span>确认新密码</span>
              <input
                className="input"
                type="password"
                value={confirm}
                onChange={(event) => setConfirm(event.target.value)}
                autoComplete="new-password"
                required
              />
            </label>
            <button className="btn btn-primary" disabled={busy}>
              {busy ? "保存中…" : "更新密码"}
            </button>
          </form>
        </section>

        <section className="card settings-card full">
          <div className="card-head">
            <h2>安全说明</h2>
            <ShieldIcon size={18} />
          </div>
          <ul className="plain-list">
            <li>雨课堂 Cookie 使用 Fernet 加密后存入 SQLite，接口不会返回 Cookie。</li>
            <li>管理员密码使用 Argon2id 哈希，登录失败有单进程限流。</li>
            <li>所有修改操作都需要会话内的 CSRF Token；默认只监听 127.0.0.1。</li>
            <li>本应用只做手动逐个签到，不提供定时自动签到或批量签到。</li>
            <li>请自行确认使用方式符合学校规定与雨课堂用户协议；账号风险由使用者承担。</li>
          </ul>
        </section>
      </div>
    </div>
  );
}
