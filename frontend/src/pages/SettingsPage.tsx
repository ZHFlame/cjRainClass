import { useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import type { AppSettings, Me } from "../types";
import { useToast } from "../components/Toast";
import { ShieldIcon } from "../components/Icons";
import { PwaInstallGuide } from "../components/PwaInstallGuide";
import { useTheme, type Theme } from "../lib/theme";
import { CHANGELOG } from "../lib/changelog";
import {
  disablePush,
  enablePush,
  getPushState,
  isIosDevice,
  isPushSupported,
  isStandalonePwa,
  sendTestPush,
  syncPushSubscription,
} from "../lib/push";

interface SettingsPageProps {
  me: Me;
}

export function SettingsPage({ me }: SettingsPageProps) {
  const toast = useToast();
  const { theme, resolved, setTheme } = useTheme();
  const [pushState, setPushState] = useState({
    supported: false,
    permission: "default" as NotificationPermission,
    subscribed: false,
    standalone: false,
  });
  const [pushBusy, setPushBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    if (!isPushSupported()) return;
    void syncPushSubscription()
      .then(() => getPushState())
      .then((state) => {
        if (!cancelled) setPushState(state);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function refreshPushState() {
    setPushState(await getPushState());
  }

  async function handleEnablePush() {
    setPushBusy(true);
    try {
      await enablePush();
      await refreshPushState();
      toast("推送已开启", "success");
    } catch (err) {
      toast(err instanceof Error ? err.message : "开启推送失败", "error");
      await refreshPushState();
    } finally {
      setPushBusy(false);
    }
  }

  async function handleDisablePush() {
    setPushBusy(true);
    try {
      await disablePush();
      await refreshPushState();
      toast("推送已关闭", "success");
    } catch (err) {
      toast(err instanceof Error ? err.message : "关闭推送失败", "error");
    } finally {
      setPushBusy(false);
    }
  }

  async function handleTestPush() {
    setPushBusy(true);
    try {
      const sent = await sendTestPush();
      toast(`测试通知已发送（${sent} 个订阅）`, "success");
    } catch (err) {
      toast(err instanceof Error ? err.message : "发送测试通知失败", "error");
    } finally {
      setPushBusy(false);
    }
  }
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [error, setError] = useState("");
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (window.location.hash === "#install") {
      window.requestAnimationFrame(() => {
        document.getElementById("install")?.scrollIntoView({ block: "start" });
      });
    }
  }, []);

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
              <dt>普通签到 source</dt>
              <dd className="mono">{settings?.checkin_source ?? "—"}</dd>
            </div>
            <div>
              <dt>动态码 source</dt>
              <dd className="mono">{settings?.dynamic_checkin_source ?? "—"}</dd>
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
            <h2>外观</h2>
            <span className="badge badge-info">
              {theme === "system" ? `跟随系统（${resolved === "dark" ? "深色" : "浅色"}）` : resolved === "dark" ? "深色" : "浅色"}
            </span>
          </div>
          <div className="theme-options">
            {([
              ["system", "跟随系统"],
              ["light", "浅色"],
              ["dark", "深色"],
            ] as [Theme, string][]).map(([value, label]) => (
              <button
                key={value}
                className={`theme-option${theme === value ? " active" : ""}`}
                onClick={() => setTheme(value)}
              >
                {label}
              </button>
            ))}
          </div>
        </section>

        <PwaInstallGuide />

        <section className="card settings-card full">
          <div className="card-head">
            <h2>推送通知</h2>
            <span className={`badge ${pushState.subscribed ? "badge-success" : "badge-muted"}`}>
              {pushState.subscribed ? "已开启" : "未开启"}
            </span>
          </div>
          {!pushState.supported ? (
            <p className="muted small">当前浏览器不支持 Web Push。请使用 Chrome/Edge 或已安装到桌面的 iPhone Safari。</p>
          ) : pushState.permission === "denied" ? (
            <p className="muted small">通知权限已被拒绝，请在浏览器站点设置中允许通知后刷新页面。</p>
          ) : (
            <div className="push-row">
              {isIosDevice() && !isStandalonePwa() ? (
                <div className="alert alert-warning">
                  iPhone/iPad 必须先把 RainClass 添加到主屏幕，再从桌面图标打开；Safari 标签页关闭后无法接收推送。
                </div>
              ) : null}
              <p className="muted small">
                开启后，巡课结果、账号失效、课堂新题等事件会推送提醒。巡课和账号通知可在应用关闭后送达；课堂新题需要进入课堂并保持监听。PWA 重启或订阅轮换后会自动恢复，无需反复开启。
              </p>
              <div className="push-actions">
                {pushState.subscribed ? (
                  <>
                    <button className="btn btn-ghost" onClick={handleTestPush} disabled={pushBusy}>
                      发送测试通知
                    </button>
                    <button className="btn btn-danger-ghost" onClick={handleDisablePush} disabled={pushBusy}>
                      关闭推送
                    </button>
                  </>
                ) : (
                  <button className="btn btn-primary" onClick={handleEnablePush} disabled={pushBusy}>
                    {pushBusy ? "正在开启…" : "开启推送"}
                  </button>
                )}
              </div>
            </div>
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
            <li>雨课堂 Cookie 使用 Fernet 加密后存入数据库，接口不会返回 Cookie。</li>
            <li>巡课计划需要主动加入，只处理本人绑定的账号；无法进行位置签到。</li>
            <li>请自行确认使用方式符合学校规定与雨课堂用户协议；账号风险由使用者承担。</li>
          </ul>
        </section>

        <section className="card settings-card full">
          <div className="card-head">
            <h2>更新日志</h2>
            <span className="badge badge-info">最近更新</span>
          </div>
          <div className="stack">
            {CHANGELOG.map((entry) => (
              <div key={`${entry.date}-${entry.title}`}>
                <p className="small muted">
                  <span className="mono">{entry.date}</span>
                  {" · "}
                  {entry.title}
                </p>
                <ul className="plain-list">
                  {entry.items.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
