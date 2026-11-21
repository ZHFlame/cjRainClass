import { api } from "../api";
import type { PushPublicKey } from "../types";

interface PushSubscriptionJson {
  endpoint?: string;
  keys?: {
    p256dh?: string;
    auth?: string;
  };
}

export function isPushSupported() {
  return (
    typeof window !== "undefined" &&
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    "Notification" in window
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

async function registrationForPush(): Promise<ServiceWorkerRegistration | null> {
  if (!("serviceWorker" in navigator)) return null;
  const existing = await navigator.serviceWorker.getRegistration();
  if (existing) return existing;
  return Promise.race([
    navigator.serviceWorker.ready,
    new Promise<null>((resolve) => window.setTimeout(() => resolve(null), 4000)),
  ]);
}

export async function getPushState(): Promise<{
  supported: boolean;
  permission: NotificationPermission;
  subscribed: boolean;
}> {
  if (!isPushSupported()) {
    return { supported: false, permission: "default", subscribed: false };
  }
  const registration = await navigator.serviceWorker.getRegistration();
  const subscription = registration
    ? await registration.pushManager.getSubscription()
    : null;
  return {
    supported: true,
    permission: Notification.permission,
    subscribed: Boolean(subscription),
  };
}

async function saveSubscription(subscription: PushSubscription) {
  const json = subscription.toJSON() as PushSubscriptionJson;
  if (!json.endpoint || !json.keys?.p256dh || !json.keys?.auth) {
    throw new Error("浏览器返回的推送订阅信息不完整");
  }
  await api.post("/api/push/subscribe", {
    endpoint: json.endpoint,
    keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
    user_agent: navigator.userAgent,
  });
}

export async function enablePush(): Promise<void> {
  if (!isPushSupported()) {
    throw new Error("当前浏览器不支持 Web Push");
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
    return;
  }

  const { public_key } = await api.get<PushPublicKey>("/api/push/public-key");
  const subscription = await Promise.race([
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
  await saveSubscription(subscription);
}

export async function disablePush(): Promise<void> {
  if (!isPushSupported()) return;
  const registration = await navigator.serviceWorker.getRegistration();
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
