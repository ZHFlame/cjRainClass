import { useState } from "react";
import { useInstallPrompt } from "../lib/pwa";
import { DownloadIcon } from "./Icons";

type Platform = "android" | "ios" | "desktop";

function detectPlatform(): Platform {
  if (typeof navigator === "undefined") return "desktop";
  const ua = navigator.userAgent;
  if (/iPhone|iPad|iPod/i.test(ua)) return "ios";
  // iPadOS 13+ 的 Safari 默认发送 Macintosh UA，用触控点数量区分。
  if (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1) return "ios";
  if (/Android/i.test(ua)) return "android";
  return "desktop";
}

function isIosSafari() {
  if (typeof navigator === "undefined") return true;
  const ua = navigator.userAgent;
  return !/(CriOS|FxiOS|EdgiOS|OPiOS|MicroMessenger)/i.test(ua);
}

const PLATFORM_LABELS: Record<Platform, string> = {
  android: "Android",
  ios: "iPhone / iPad",
  desktop: "电脑",
};

const STEPS: Record<Platform, string[]> = {
  android: [
    "用 Chrome、Edge 或系统浏览器打开本页面，不要使用微信/QQ 内置浏览器。",
    "点击浏览器右上角菜单（⋮ 或 ≡）。",
    "选择“安装应用”或“添加到主屏幕”。",
    "确认安装后，RainClass 会出现在手机桌面。",
  ],
  ios: [
    "必须使用 Safari 打开本页面；微信、QQ 和第三方浏览器无法添加到主屏幕。",
    "点击底部工具栏的“分享”按钮（方框向上箭头）。",
    "在菜单中向下滑动，选择“添加到主屏幕”。",
    "可以修改名称，最后点右上角“添加”。",
  ],
  desktop: [
    "用 Chrome 或 Edge 打开本页面。",
    "点击地址栏右侧的“安装”图标；也可以打开浏览器菜单选择“安装 RainClass”。",
    "在弹窗中确认安装。",
    "安装后会以独立窗口打开，并出现在桌面/开始菜单。",
  ],
};

export function PwaInstallGuide() {
  const { canInstall, installed, install } = useInstallPrompt();
  const [platform, setPlatform] = useState<Platform>(() => detectPlatform());
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const isWeChat =
    typeof navigator !== "undefined" && /MicroMessenger/i.test(navigator.userAgent);
  const iosNeedsSafari = platform === "ios" && !isIosSafari();

  async function handleInstall() {
    setBusy(true);
    setMessage("");
    try {
      const accepted = await install();
      if (!accepted) setMessage("安装已取消。你也可以按照下面的步骤手动添加。");
    } catch {
      setMessage("浏览器没有弹出安装提示，请按照下面的步骤手动添加。");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card settings-card full" id="install">
      <div className="card-head">
        <h2>安装 RainClass 到桌面</h2>
        <span className={`badge ${installed ? "badge-success" : "badge-info"}`}>
          {installed ? "已安装" : "PWA"}
        </span>
      </div>

      <p className="muted small install-lead">
        安装后可从桌面图标直接打开，获得接近原生 App 的体验；离线时仍能打开应用外壳，
        签到、课堂和账号刷新需要联网。
      </p>

      {isWeChat ? (
        <div className="alert alert-warning install-warning">
          当前在微信内置浏览器中，无法直接安装。请点击右上角“…”选择“在浏览器打开”，再按下方步骤操作。
        </div>
      ) : null}

      {installed ? (
        <div className="install-installed">
          <DownloadIcon size={20} />
          <p>当前已以独立应用方式运行。需要重新安装时，先从桌面删除旧图标，再按下方步骤添加。</p>
        </div>
      ) : null}

      {!installed && canInstall ? (
        <div className="install-actions">
          <button className="btn btn-primary" onClick={handleInstall} disabled={busy}>
            <DownloadIcon size={16} />
            {busy ? "正在调起安装…" : "一键安装"}
          </button>
          <span className="muted small">没有弹出提示也可以按下方步骤手动添加。</span>
        </div>
      ) : null}

      {message ? <p className="muted small">{message}</p> : null}

      <div className="install-tabs" role="tablist" aria-label="选择设备">
        {(Object.keys(PLATFORM_LABELS) as Platform[]).map((value) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={platform === value}
            aria-controls="install-steps"
            className={`install-tab${platform === value ? " active" : ""}`}
            onClick={() => setPlatform(value)}
          >
            {PLATFORM_LABELS[value]}
          </button>
        ))}
      </div>

      {iosNeedsSafari ? (
        <div className="alert alert-warning install-warning">
          iOS 只能通过 Safari 添加到主屏幕。请复制当前网址，在 Safari 中重新打开。
        </div>
      ) : null}

      <ol
        className="install-step-list"
        id="install-steps"
        role="tabpanel"
        aria-label={`${PLATFORM_LABELS[platform]} 安装步骤`}
      >
        {STEPS[platform].map((step, index) => (
          <li key={step}>
            <span aria-hidden="true">{index + 1}</span>
            <p>{step}</p>
          </li>
        ))}
      </ol>

      <p className="install-note">
        小提示：必须使用 HTTPS 访问（本站已启用）。iPhone 安装后，Web Push 需要 iOS 16.4+，
        并且必须从主屏幕图标打开；Safari 标签页关闭后无法接收推送。
        如果桌面已经有旧图标，建议先删除再重新添加，确保名称和图标是最新版本。
      </p>
    </section>
  );
}
