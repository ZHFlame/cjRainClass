import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api";
import type { Account, Checkin, Classroom, LessonsResponse } from "../types";
import { useToast } from "../components/Toast";
import { BookIcon, RefreshIcon } from "../components/Icons";
import { formatDateTime, shortId } from "../lib/format";

function resultBadge(record?: Checkin) {
  if (!record) return <span className="badge badge-muted">未签到</span>;
  if (!record.request_ok) return <span className="badge badge-danger">签到失败</span>;
  if (record.attend_status === true) return <span className="badge badge-success">考勤已计入</span>;
  if (record.attend_status === false) return <span className="badge badge-warning">待考勤确认</span>;
  return <span className="badge badge-info">已提交待确认</span>;
}

export function DashboardPage() {
  const toast = useToast();
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [classrooms, setClassrooms] = useState<Classroom[]>([]);
  const [loadingAccounts, setLoadingAccounts] = useState(true);
  const [loadingLessons, setLoadingLessons] = useState(false);
  const [error, setError] = useState("");
  const [records, setRecords] = useState<Record<string, Checkin>>({});
  const [pendingKey, setPendingKey] = useState<string | null>(null);

  const selectedAccount = useMemo(
    () => accounts.find((account) => account.id === selectedId) ?? null,
    [accounts, selectedId],
  );

  const loadAccounts = useCallback(async () => {
    setLoadingAccounts(true);
    try {
      const list = await api.get<Account[]>("/api/accounts");
      setAccounts(list);
      setSelectedId((current) => {
        if (current && list.some((account) => account.id === current)) return current;
        return list[0]?.id ?? null;
      });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载账号失败");
    } finally {
      setLoadingAccounts(false);
    }
  }, []);

  const loadLessons = useCallback(
    async (accountId: number) => {
      setLoadingLessons(true);
      setError("");
      try {
        const response = await api.get<LessonsResponse>(`/api/accounts/${accountId}/lessons`);
        setClassrooms(response.classrooms || []);
      } catch (err) {
        setClassrooms([]);
        if (err instanceof ApiError) {
          setError(err.message);
          if (err.code === "YKT_SESSION_EXPIRED" || err.code === "COOKIE_INVALID") {
            toast(err.message, "error");
            loadAccounts();
          }
        } else {
          setError("获取进行中课堂失败");
        }
      } finally {
        setLoadingLessons(false);
      }
    },
    [loadAccounts, toast],
  );

  useEffect(() => {
    loadAccounts();
  }, [loadAccounts]);

  useEffect(() => {
    if (selectedId) loadLessons(selectedId);
    else setClassrooms([]);
  }, [selectedId, loadLessons]);

  async function handleCheckin(classroom: Classroom) {
    if (!selectedAccount || classroom.lessonId === null) return;
    const lessonId = String(classroom.lessonId);
    const key = `${selectedAccount.id}:${lessonId}`;
    setPendingKey(key);
    setError("");
    try {
      const record = await api.post<Checkin>("/api/checkins", {
        account_id: selectedAccount.id,
        classroom_id: String(classroom.classroomId ?? ""),
        lesson_id: lessonId,
        course_name: classroom.courseName || "",
        classroom_name: classroom.classroomName || "",
      });
      setRecords((current) => ({ ...current, [key]: record }));
      const kind = record.request_ok
        ? record.attend_status === true
          ? "success"
          : "info"
        : "error";
      toast(record.message, kind);
      if (!record.request_ok) setError(record.message);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
        toast(err.message, "error");
        if (err.code === "YKT_SESSION_EXPIRED" || err.code === "COOKIE_INVALID") {
          loadAccounts();
        }
      } else {
        setError("签到请求失败，请重试");
      }
    } finally {
      setPendingKey(null);
    }
  }

  return (
    <div className="stack-lg">
      <section className="page-head">
        <div>
          <p className="eyebrow">Dashboard</p>
          <h1>进行中的课堂</h1>
          <p className="muted">选择一个账号，查看当前正在上课的课堂，逐个手动签到。</p>
        </div>
        <button
          className="btn btn-ghost"
          onClick={() => (selectedId ? loadLessons(selectedId) : loadAccounts())}
          disabled={loadingLessons || loadingAccounts}
        >
          <RefreshIcon size={16} />
          刷新
        </button>
      </section>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      {loadingAccounts ? (
        <div className="card empty-card">
          <span className="spinner" />
          <p className="muted">正在加载账号…</p>
        </div>
      ) : accounts.length === 0 ? (
        <div className="card empty-card">
          <span className="empty-icon">
            <BookIcon size={26} />
          </span>
          <h2>还没有绑定雨课堂账号</h2>
          <p className="muted">先添加一个账号，之后这里会显示正在进行的课堂。</p>
          <Link className="btn btn-primary" to="/accounts">
            去添加账号
          </Link>
        </div>
      ) : (
        <>
          <section className="account-switcher card">
            <div className="switcher-label">当前账号</div>
            <div className="switcher-list">
              {accounts.map((account) => (
                <button
                  key={account.id}
                  className={`account-chip${account.id === selectedId ? " active" : ""}`}
                  onClick={() => setSelectedId(account.id)}
                >
                  <span className={`status-dot ${account.status}`} />
                  <span>{account.name}</span>
                  {account.school_number ? <small>{account.school_number}</small> : null}
                </button>
              ))}
            </div>
          </section>

          {selectedAccount && selectedAccount.status !== "active" ? (
            <div className="alert alert-warning">
              该账号的雨课堂登录态已失效，请到
              <Link to="/accounts"> 账号页 </Link>
              重新扫码或校验。
            </div>
          ) : null}

          <section className="section">
            <div className="section-head">
              <h2>
                正在上课
                {classrooms.length > 0 ? <span className="count-pill">{classrooms.length}</span> : null}
              </h2>
              {selectedAccount ? (
                <span className="muted small">
                  {selectedAccount.name} · 上次校验 {formatDateTime(selectedAccount.last_verified_at)}
                </span>
              ) : null}
            </div>

            {loadingLessons ? (
              <div className="lesson-grid">
                {[0, 1].map((item) => (
                  <div className="card lesson-card skeleton" key={item}>
                    <div className="skeleton-line wide" />
                    <div className="skeleton-line" />
                    <div className="skeleton-line short" />
                  </div>
                ))}
              </div>
            ) : classrooms.length === 0 ? (
              <div className="card empty-card">
                <span className="empty-icon">
                  <BookIcon size={24} />
                </span>
                <h3>当前没有进行中的课堂</h3>
                <p className="muted">老师开始上课后，点刷新即可看到课堂并在下方逐个签到。</p>
              </div>
            ) : (
              <div className="lesson-grid">
                {classrooms.map((classroom) => {
                  const lessonId = String(classroom.lessonId ?? "");
                  const key = `${selectedAccount?.id}:${lessonId}`;
                  const record = records[key];
                  const done = record?.request_ok === true;
                  const busy = pendingKey === key;
                  return (
                    <article className="card lesson-card" key={lessonId || `${classroom.classroomId}`}>
                      <div className="lesson-top">
                        <span className="lesson-icon">
                          <BookIcon size={20} />
                        </span>
                        <div className="lesson-title">
                          <h3>{classroom.courseName || "未知课程"}</h3>
                          <p className="muted">{classroom.classroomName || "未命名班级"}</p>
                        </div>
                        {resultBadge(record)}
                      </div>

                      <dl className="lesson-meta">
                        <div>
                          <dt>课堂 ID</dt>
                          <dd>{shortId(classroom.classroomId, 8)}</dd>
                        </div>
                        <div>
                          <dt>课节 ID</dt>
                          <dd className="mono">{shortId(classroom.lessonId, 12)}</dd>
                        </div>
                      </dl>

                      <div className="lesson-actions">
                        <button
                          className={`btn ${done ? "btn-disabled" : "btn-primary"}`}
                          onClick={() => handleCheckin(classroom)}
                          disabled={
                            busy ||
                            done ||
                            !classroom.lessonId ||
                            classroom.classroomId === null ||
                            classroom.classroomId === undefined
                          }
                        >
                          {busy ? <span className="spinner small" /> : null}
                          {busy ? "签到中…" : done ? "已签到" : "签到"}
                        </button>
                        {record && !record.request_ok ? (
                          <p className="inline-error">{record.error_message || record.message}</p>
                        ) : null}
                      </div>
                    </article>
                  );
                })}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
