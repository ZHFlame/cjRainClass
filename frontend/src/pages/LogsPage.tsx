import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../api";
import type { AdminLog, AdminUser } from "../types";
import { formatLogTime } from "../lib/format";
import { BookIcon, RefreshIcon } from "../components/Icons";

const KIND_LABELS: Record<AdminLog["kind"], string> = {
  audit: "账号与登录",
  checkin: "签到",
  answer: "答题",
};

const STATUS_LABELS: Record<string, string> = {
  success: "成功",
  warning: "需关注",
  danger: "失败",
  info: "记录",
};

function statusClass(status: string) {
  if (status === "success" || status === "warning" || status === "danger") {
    return `badge badge-${status}`;
  }
  return "badge badge-muted";
}

export function LogsPage() {
  const [logs, setLogs] = useState<AdminLog[]>([]);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [userId, setUserId] = useState<number | "all">("all");
  const [kind, setKind] = useState<"all" | AdminLog["kind"]>("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadUsers = useCallback(async () => {
    try {
      setUsers(await api.get<AdminUser[]>("/api/admin/users"));
    } catch {
      // 用户过滤是增强功能，失败不影响日志本身。
    }
  }, []);

  const loadLogs = useCallback(async () => {
    setLoading(true);
    const params = new URLSearchParams({ limit: "300" });
    if (userId !== "all") params.set("user_id", String(userId));
    if (kind !== "all") params.set("kind", kind);
    try {
      setLogs(await api.get<AdminLog[]>(`/api/admin/logs?${params.toString()}`));
      setError("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载操作日志失败");
    } finally {
      setLoading(false);
    }
  }, [kind, userId]);

  useEffect(() => {
    void loadUsers();
  }, [loadUsers]);

  useEffect(() => {
    void loadLogs();
  }, [loadLogs]);

  const counts = useMemo(() => {
    const result = { audit: 0, checkin: 0, answer: 0 };
    logs.forEach((log) => {
      result[log.kind] += 1;
    });
    return result;
  }, [logs]);

  return (
    <div className="stack-lg">
      <section className="page-head">
        <div>
          <p className="eyebrow">Audit</p>
          <h1>操作日志</h1>
          <p className="muted">
            管理员视角，汇总所有用户的登录、账号操作、签到和答题记录。
          </p>
        </div>
        <button className="btn btn-ghost" onClick={() => void loadLogs()} disabled={loading}>
          <RefreshIcon size={16} />
          刷新
        </button>
      </section>

      <div className="log-summary">
        <span className="badge badge-info">共 {logs.length} 条</span>
        <span className="badge badge-success">签到 {counts.checkin}</span>
        <span className="badge badge-info">答题 {counts.answer}</span>
        <span className="badge badge-muted">账号与登录 {counts.audit}</span>
      </div>

      <section className="card log-filters">
        <label className="field log-filter-field">
          <span>用户</span>
          <select
            className="input select"
            value={userId}
            onChange={(event) =>
              setUserId(event.target.value === "all" ? "all" : Number(event.target.value))
            }
          >
            <option value="all">全部用户</option>
            {users.map((user) => (
              <option key={user.id} value={user.id}>
                {user.name}（{user.student_number}）
              </option>
            ))}
          </select>
        </label>
        <label className="field log-filter-field">
          <span>类型</span>
          <select
            className="input select"
            value={kind}
            onChange={(event) =>
              setKind(event.target.value as "all" | AdminLog["kind"])
            }
          >
            <option value="all">全部类型</option>
            <option value="checkin">签到</option>
            <option value="answer">答题</option>
            <option value="audit">账号与登录</option>
          </select>
        </label>
        <p className="muted small log-limit-note">最多显示最近 300 条记录。</p>
      </section>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      {loading ? (
        <div className="card empty-card">
          <span className="spinner" />
          <p className="muted">正在加载操作日志…</p>
        </div>
      ) : logs.length === 0 ? (
        <div className="card empty-card">
          <span className="empty-icon">
            <BookIcon size={26} />
          </span>
          <h2>没有匹配的记录</h2>
          <p className="muted">换一个用户或类型筛选试试。</p>
        </div>
      ) : (
        <div className="log-list">
          {logs.map((log) => (
            <article className={`card log-card log-kind-${log.kind}`} key={log.id}>
              <div className="log-kind-mark" aria-hidden="true">
                {log.kind === "checkin" ? "签" : log.kind === "answer" ? "答" : "记"}
              </div>
              <div className="log-main">
                <div className="log-head">
                  <strong>{log.label}</strong>
                  <span className={statusClass(log.status)}>
                    {STATUS_LABELS[log.status] || log.status}
                  </span>
                  <span className="log-kind">{KIND_LABELS[log.kind]}</span>
                  <time className="log-time">{formatLogTime(log.created_at)}</time>
                </div>
                <p className="log-message">{log.message || "—"}</p>
                <div className="log-meta">
                  <span>
                    {log.user_name || "未知用户"}
                    {log.student_number ? ` · ${log.student_number}` : ""}
                  </span>
                  {log.account_name ? <span>雨课堂账号：{log.account_name}</span> : null}
                  {log.account_id ? <span className="mono">account #{log.account_id}</span> : null}
                </div>
                {log.detail && log.detail !== log.message ? (
                  <p className="log-detail">{log.detail}</p>
                ) : null}
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
