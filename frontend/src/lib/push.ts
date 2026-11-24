import { api } from "../api";
import type { PushPublicKey } from "../types";

interface PushSubscriptionJson {
  endpoint?: string;
  keys?: {
    p256dh?: string;
    auth?: string;
  };
}

interface CachedSubscription {
  subscription?: PushSubscriptionJson;
  saved_at?: number;
}

export function isPushSupported() {
  return (
    typeof window !== "undefined" &&
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    "Notification" in window
  );
}

export function isStandalonePwa() {
  if (typeof window === "undefined") return false;
  return (
    window.matchMedia("(display-mode: standalone)").matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  );
}

export function isIosDevice() {
  if (typeof navigator === "undefined") return false;
  return (
    /iPhone|iPad|iPod/i.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)
  );
}

function urlBase64ToUint8Array(base64String: string): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = window.atob(base64);
  const output = new Uint8Array(new ArrayBuffer(raw.length));
  for (let index = 0; index < raw.length; index += 1) {
    output[index] = raw.charCodeAt(index);
  }
  return output;
}

const PUSH_PREF_KEY = "rainclass:push-preference";
const PUSH_CACHE = "rainclass-push-v1";
const PUSH_SUBSCRIPTION_KEY = "/__rainclass_push_subscription__";

function pushPreference(): "on" | "off" | null {
  try {
    const value = window.localStorage.getItem(PUSH_PREF_KEY);
    return value === "on" || value === "off" ? value : null;
  } catch {
    return null;
  }
}

function setPushPreference(value: "on" | "off") {
  try {
    window.localStorage.setItem(PUSH_PREF_KEY, value);
  } catch {
    // 隐私模式下 localStorage 不可用时忽略，订阅本身仍然有效。
  }
}

async function registrationForPush(): Promise<ServiceWorkerRegistration | null> {
  if (!("serviceWorker" in navigator)) return null;
  try {
    let existing: ServiceWorkerRegistration | undefined =
      await navigator.serviceWorker.getRegistration();
    if (!existing) {
      // PWA 冷启动时 register 可能还没执行，主动注册一次（重复调用是幂等的）。
      try {
        existing = await navigator.serviceWorker.register("/sw.js");
      } catch {
        existing = undefined;
      }
    }
    if (existing?.active) return existing;
    return await Promise.race([
      navigator.serviceWorker.ready,
      new Promise<null>((resolve) => window.setTimeout(() => resolve(null), 10000)),
    ]);
  } catch {
    return null;
  }
}

async function readCachedSubscription(): Promise<PushSubscriptionJson | null> {
  if (typeof caches === "undefined") return null;
  try {
    const cache = await caches.open(PUSH_CACHE);
    const response = await cache.match(PUSH_SUBSCRIPTION_KEY);
    if (!response) return null;
    const data = (await response.json()) as CachedSubscription;
    if (!data.subscription?.endpoint || !data.subscription.keys?.p256dh) return null;
    return data.subscription;
  } catch {
    return null;
  }
}

async function clearCachedSubscription(): Promise<void> {
  if (typeof caches === "undefined") return;
  try {
    const cache = await caches.open(PUSH_CACHE);
    await cache.delete(PUSH_SUBSCRIPTION_KEY);
  } catch {
    // Cache Storage 不可用时忽略。
  }
}

async function saveSubscriptionJson(subscription: PushSubscriptionJson) {
  if (
    !subscription.endpoint ||
    !subscription.keys?.p256dh ||
    !subscription.keys?.auth
  ) {
    throw new Error("浏览器返回的推送订阅信息不完整");
  }
  await api.post("/api/push/subscribe", {
    endpoint: subscription.endpoint,
    keys: {
      p256dh: subscription.keys.p256dh,
      auth: subscription.keys.auth,
    },
    user_agent: navigator.userAgent,
  });
}

async function saveSubscription(subscription: PushSubscription) {
  await saveSubscriptionJson(subscription.toJSON() as PushSubscriptionJson);
  await clearCachedSubscription();
}

export async function getPushState(): Promise<{
  supported: boolean;
  permission: NotificationPermission;
  subscribed: boolean;
  standalone: boolean;
}> {
  if (!isPushSupported()) {
    return {
      supported: false,
      permission: "default",
      subscribed: false,
      standalone: isStandalonePwa(),
    };
  }
  const registration = await registrationForPush();
  let subscription: PushSubscription | null = null;
  try {
    subscription = registration
      ? await registration.pushManager.getSubscription()
      : null;
  } catch {
    subscription = null;
  }
  const permission = Notification.permission;
  if (subscription && permission === "granted" && pushPreference() !== "off") {
    setPushPreference("on");
  }
  return {
    supported: true,
    permission,
    subscribed:
      permission === "granted" &&
      Boolean(subscription || (await readCachedSubscription())),
    standalone: isStandalonePwa(),
  };
}

export async function enablePush(): Promise<void> {
  if (!isPushSupported()) {
    throw new Error("当前浏览器不支持 Web Push");
  }
  if (isIosDevice() && !isStandalonePwa()) {
    throw new Error(
      "iPhone/iPad 请先添加到主屏幕，再从桌面图标打开 RainClass 并开启推送；Safari 标签页关闭后无法接收通知",
    );
  }
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    throw new Error("通知权限未开启，请在浏览器设置中允许通知");
  }

  const registration = await registrationForPush();
  if (!registration) {
    throw new Error("Service Worker 未注册，请使用 HTTPS 生产构建访问");
  }

  const existing = await registration.pushManager.getSubscription();
  if (existing) {
    await saveSubscription(existing);
    setPushPreference("on");
    lastSyncAt = Date.now();
    return;
  }

  const { public_key } = await api.get<PushPublicKey>("/api/push/public-key");
  let subscription: PushSubscription;
  try {
    subscription = await Promise.race([
      registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(public_key),
      }),
      new Promise<never>((_, reject) =>
        window.setTimeout(
          () => reject(new Error("推送订阅超时，请检查浏览器通知权限和网络")),
          15000,
        ),
      ),
    ]);
  } catch (err) {
    // Safari 偶发在已有订阅时抛错，重新取一次再保存。
    const retry = await registration.pushManager.getSubscription();
    if (!retry) throw err;
    subscription = retry;
  }
  await saveSubscription(subscription);
  setPushPreference("on");
  lastSyncAt = Date.now();
}

/**
 * 启动/回到前台/首次触摸时自愈：
 * - 浏览器订阅对象还在但服务端被清理：重新上报；
 * - Service Worker 轮换订阅后把新订阅暂存在 Cache Storage：补报；
 * - 订阅丢失：权限仍为 granted 时尝试静默重建（iOS 若要求手势，会在首次触摸时重试）。
 */
let syncTask: Promise<boolean> | null = null;
let lastSyncAt = 0;

async function doSyncPushSubscription(): Promise<boolean> {
  if (!isPushSupported() || Notification.permission !== "granted") return false;
  if (pushPreference() === "off") return false;
  if (Date.now() - lastSyncAt < 60_000) return true;
  try {
    const registration = await registrationForPush();
    if (!registration) return false;
    let subscription = await registration.pushManager.getSubscription();
    if (!subscription) {
      const cached = await readCachedSubscription();
      if (cached) {
        await saveSubscriptionJson(cached);
        setPushPreference("on");
        lastSyncAt = Date.now();
        return true;
      }
      const { public_key } = await api.get<PushPublicKey>("/api/push/public-key");
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(public_key),
      });
    }
    await saveSubscription(subscription);
    setPushPreference("on");
    lastSyncAt = Date.now();
    return true;
  } catch {
    // 启动自愈失败不阻塞主界面；用户仍可在设置页手动开启，首次触摸时也会重试。
    lastSyncAt = 0;
    return false;
  }
}

export function syncPushSubscription(force = false): Promise<boolean> {
  if (force) lastSyncAt = 0;
  if (syncTask) return syncTask;
  syncTask = doSyncPushSubscription().finally(() => {
    syncTask = null;
  });
  return syncTask;
}

export async function disablePush(): Promise<void> {
  setPushPreference("off");
  lastSyncAt = 0;
  await clearCachedSubscription();
  if (!isPushSupported()) return;
  const registration = await registrationForPush();
  const subscription = registration
    ? await registration.pushManager.getSubscription()
    : null;
  if (!subscription) return;
  try {
    await api.post("/api/push/unsubscribe", { endpoint: subscription.endpoint });
  } finally {
    await subscription.unsubscribe();
  }
}

export async function sendTestPush(): Promise<number> {
  const result = await api.post<{ sent: number }>("/api/push/test");
  return result.sent;
}

export async function detachPush(): Promise<void> {
  try {
    await disablePush();
  } catch {
    // 退出登录时推送清理失败不应阻塞退出。
  }
}
