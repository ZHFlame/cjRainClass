import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import type { AppNotification, NotificationsResponse } from "../types";
import { BellIcon } from "./Icons";
import { formatDateTime } from "../lib/format";

export function NotificationBell() {
  const navigate = useNavigate();
  const wrapperRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AppNotification[]>([]);
  const [unread, setUnread] = useState(0);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await api.get<NotificationsResponse>("/api/notifications?limit=20");
      setItems(data.items);
      setUnread(data.unread_count);
    } catch {
      // 通知加载失败不阻塞主界面。
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLoading(true);
    load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, 60_000);
    const onVisible = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [load]);

  useEffect(() => {
    if (!open) return;
    load();
    const onDown = (event: MouseEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open, load]);

  async function markRead(item: AppNotification) {
    if (item.read_at) return;
    try {
      await api.post(`/api/notifications/${item.id}/read`);
      setItems((current) =>
        current.map((entry) =>
          entry.id === item.id ? { ...entry, read_at: new Date().toISOString() } : entry,
        ),
      );
      setUnread((current) => Math.max(0, current - 1));
    } catch {
      // 标记失败时保留未读状态。
    }
  }

  async function handleItem(item: AppNotification) {
    await markRead(item);
    setOpen(false);
    if (item.url) navigate(item.url);
  }

  async function markAll() {
    if (unread === 0) return;
    try {
      await api.post("/api/notifications/read-all");
      setItems((current) =>
        current.map((entry) => ({ ...entry, read_at: entry.read_at || new Date().toISOString() })),
      );
      setUnread(0);
    } catch {
      // ignore
    }
  }

  return (
    <div className="notification-wrap" ref={wrapperRef}>
      <button
        className="icon-btn notification-btn"
        onClick={() => setOpen((current) => !current)}
        aria-label={`通知${unread > 0 ? `，${unread} 条未读` : ""}`}
        aria-expanded={open}
      >
        <BellIcon size={19} />
        {unread > 0 ? <span className="notification-badge">{unread > 9 ? "9+" : unread}</span> : null}
      </button>

      {open ? (
        <div className="notification-panel card" role="dialog" aria-label="通知">
          <div className="notification-head">
            <div>
              <h3>通知</h3>
              <span className="muted small">{unread > 0 ? `${unread} 条未读` : "全部已读"}</span>
            </div>
            <button
              className="btn btn-ghost btn-small"
              onClick={markAll}
              disabled={unread === 0}
            >
              全部已读
            </button>
          </div>
          <div className="notification-list">
            {loading ? (
              <div className="notification-empty">
                <span className="spinner" />
              </div>
            ) : items.length === 0 ? (
              <div className="notification-empty">
                <BellIcon size={26} />
                <p className="muted">暂时没有通知</p>
              </div>
            ) : (
              items.map((item) => (
                <button
                  key={item.id}
                  className={`notification-item${item.read_at ? "" : " unread"}`}
                  onClick={() => handleItem(item)}
                >
                  <span className="notification-title">
                    {item.title}
                    {!item.read_at ? <span className="unread-dot" /> : null}
                  </span>
                  <span className="notification-body">{item.body}</span>
                  <span className="notification-time">{formatDateTime(item.created_at)}</span>
                </button>
              ))
            )}
          </div>
        </div>
      ) : null}
    </div>
  );
}
