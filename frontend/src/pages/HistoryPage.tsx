import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api";
import type { Account, Checkin, Me } from "../types";
import { formatDateTime, shortId } from "../lib/format";
import { ClockIcon } from "../components/Icons";
import { useToast } from "../components/Toast";

function statusOf(record: Checkin) {
  if (!record.request_ok) return <span className="badge badge-danger">失败</span>;
  if (record.attend_status === true) return <span className="badge badge-success">已计入</span>;
  if (record.attend_status === false) return <span className="badge badge-warning">未确认</span>;
  return <span className="badge badge-info">已提交</span>;
}

interface HistoryPageProps {
  me: Me;
}

export function HistoryPage({ me }: HistoryPageProps) {
  const toast = useToast();
  const [records, setRecords] = useState<Checkin[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [accountFilter, setAccountFilter] = useState<number | "all">("all");
  const [refreshingId, setRefreshingId] = useState<number | null>(null);

  const accountNames = useMemo(() => {
    const map = new Map<number, string>();
    accounts.forEach((account) => map.set(account.id, account.name));
    return map;
  }, [accounts]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [history, accountList] = await Promise.all([
        api.get<Checkin[]>("/api/checkins?limit=100"),
        api.get<Account[]>("/api/accounts"),
      ]);
      setRecords(history);
      setAccounts(accountList);
      setError("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载签到历史失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const filtered = accountFilter === "all"
    ? records
    : records.filter((record) => record.account_id === accountFilter);

  async function handleRefresh(record: Checkin) {
    setRefreshingId(record.id);
    try {
      const updated = await api.post<Checkin>(`/api/checkins/${record.id}/refresh`);
      setRecords((current) =>
        current.map((item) => (item.id === updated.id ? updated : item)),
      );
      toast(
        updated.message,
        updated.attend_status === true ? "success" : "info",
      );
    } catch (err) {
      if (err instanceof ApiError) {
        toast(err.message, "error");
        await load();
      } else {
        toast("考勤回读失败，请稍后重试", "error");
      }
    } finally {
      setRefreshingId(null);
    }
  }

  return (
    <div className="stack-lg">
      <section className="page-head">
        <div>
          <p className="eyebrow">History</p>
          <h1>签到记录</h1>
          <p className="muted">
            最近 100 条记录，包含签到请求结果与考勤回读状态。
            {me.role === "admin" ? " 所有用户的操作记录可在“日志”页查看。" : ""}
          </p>
        </div>
        <div className="head-actions">
          {me.role === "admin" ? (
            <Link className="btn btn-ghost" to="/logs">
              查看全部用户日志
            </Link>
          ) : null}
          <select
            className="input select"
            value={accountFilter}
            onChange={(event) =>
              setAccountFilter(event.target.value === "all" ? "all" : Number(event.target.value))
            }
          >
            <option value="all">全部账号</option>
            {accounts.map((account) => (
              <option key={account.id} value={account.id}>
                {account.name}
              </option>
            ))}
          </select>
        </div>
      </section>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      {loading ? (
        <div className="card empty-card">
          <span className="spinner" />
          <p className="muted">正在加载记录…</p>
        </div>
      ) : filtered.length === 0 ? (
        <div className="card empty-card">
          <span className="empty-icon">
            <ClockIcon size={26} />
          </span>
          <h2>还没有签到记录</h2>
          <p className="muted">去仪表盘对进行中的课堂逐个签到，结果会自动记录在这里。</p>
        </div>
      ) : (
        <div className="history-list">
          {filtered.map((record) => (
            <article className="card history-card" key={record.id}>
              <div className="history-main">
                <div className="history-title">
                  <h3>{record.course_name || "未知课程"}</h3>
                  {statusOf(record)}
                </div>
                <p className="muted">
                  {record.classroom_name || "未命名班级"} · {accountNames.get(record.account_id) || `账号 ${record.account_id}`}
                </p>
                <div className="history-meta">
                  <span>{formatDateTime(record.created_at)}</span>
                  <span className="mono">lesson {shortId(record.lesson_id, 10)}</span>
                  <span className="mono">classroom {shortId(record.classroom_id, 8)}</span>
                </div>
                {record.message ? <p className="history-message">{record.message}</p> : null}
                {record.error_message && record.request_ok ? (
                  <p className="inline-error">{record.error_message}</p>
                ) : null}
                <div className="history-actions">
                  {record.request_ok ? (
                    <button
                      className="btn btn-ghost"
                      onClick={() => handleRefresh(record)}
                      disabled={refreshingId === record.id}
                    >
                      {refreshingId === record.id ? (
                        <span className="spinner small dark" />
                      ) : null}
                      {refreshingId === record.id ? "回读中…" : "重新回读考勤"}
                    </button>
                  ) : null}
                  <span className="muted small">
                    最近检查 {formatDateTime(record.updated_at)}
                  </span>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
