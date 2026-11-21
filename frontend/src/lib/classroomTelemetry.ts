import { getCsrfToken } from "../api";

interface TraceEvent {
  event: string;
  ts: number;
  data: Record<string, unknown>;
}

const SECRET_KEYS = new Set([
  "answer",
  "body",
  "content",
  "draft",
  "text",
  "token",
  "cookie",
  "authorization",
]);

function cleanValue(value: unknown, key = ""): unknown {
  if (SECRET_KEYS.has(key.toLowerCase())) {
    return typeof value === "string" ? `<redacted:text len=${value.length}>` : "<redacted>";
  }
  if (typeof value === "string") return value.slice(0, 300);
  if (typeof value === "number" || typeof value === "boolean" || value === null) {
    return value;
  }
  if (Array.isArray(value)) {
    return value.slice(0, 20).map((item) => cleanValue(item));
  }
  if (value && typeof value === "object") {
    const result: Record<string, unknown> = {};
    for (const [itemKey, item] of Object.entries(value).slice(0, 40)) {
      result[itemKey] = cleanValue(item, itemKey);
    }
    return result;
  }
  return String(value).slice(0, 300);
}

function sessionId() {
  try {
    return crypto.randomUUID();
  } catch {
    return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }
}

export class ClassroomTelemetry {
  private readonly url: string;
  private readonly sessionId = sessionId();
  private queue: TraceEvent[] = [];
  private timer = 0;
  private closed = false;
  private enabled = false;

  constructor(accountId: number, lessonId: string) {
    this.url =
      `/api/accounts/${accountId}/lessons/${encodeURIComponent(lessonId)}/classroom/trace-events`;
  }

  enable() {
    this.enabled = true;
    this.schedule();
  }

  private schedule() {
    if (!this.enabled || this.timer) return;
    this.timer = window.setTimeout(() => {
      this.timer = 0;
      void this.flush();
    }, 1200);
  }

  isEnabled() {
    return this.enabled;
  }

  log(event: string, data: Record<string, unknown> = {}) {
    if (this.closed) return;
    this.queue.push({
      event,
      ts: Date.now(),
      data: cleanValue(data) as Record<string, unknown>,
    });
    if (this.queue.length > 80) this.queue.shift();
    this.schedule();
  }

  async flush(keepalive = false) {
    if (!this.enabled || this.queue.length === 0) return;
    const token = getCsrfToken();
    if (!token) return;
    const events = this.queue.splice(0, this.queue.length);
    try {
      await fetch(this.url, {
        method: "POST",
        credentials: "include",
        keepalive,
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": token,
        },
        body: JSON.stringify({ session_id: this.sessionId, events }),
      });
    } catch {
      // 遥测失败不影响课堂。
    }
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    if (this.timer) {
      window.clearTimeout(this.timer);
      this.timer = 0;
    }
    void this.flush(true);
    this.queue = [];
  }
}
