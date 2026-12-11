import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api";
import type { Account, Checkin, Classroom, LessonsResponse } from "../types";
import { AccountAvatar } from "../components/AccountAvatar";
import { Disclaimer } from "../components/Disclaimer";
import { useToast } from "../components/Toast";
import { Modal } from "../components/Modal";
import {
  AlertIcon,
  BookIcon,
  ExternalLinkIcon,
  RefreshIcon,
} from "../components/Icons";
import { formatDateTime, shortId } from "../lib/format";

function resultBadge(record?: Checkin) {
  if (!record) return <span className="badge badge-muted">未签到</span>;
  if (!record.request_ok) return <span className="badge badge-danger">签到失败</span>;
  if (record.attend_status === true) return <span className="badge badge-success">考勤已计入</span>;
  if (record.attend_status === false) return <span className="badge badge-warning">待考勤确认</span>;
  return <span className="badge badge-info">已提交待确认</span>;
}

function checkinKey(accountId: number, lessonId: string) {
  return `${accountId}:${lessonId}`;
}

function classroomPath(accountId: number, classroom: Classroom) {
  if (classroom.lessonId === null || classroom.lessonId === undefined) return "";
  const params = new URLSearchParams({
    classroom_id: String(classroom.classroomId ?? ""),
    course_name: classroom.courseName || "",
    classroom_name: classroom.classroomName || "",
  });
  return `/classroom/${accountId}/${String(classroom.lessonId)}?${params.toString()}`;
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
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [dynamicPrompt, setDynamicPrompt] = useState<Classroom | null>(null);

  const lessonsRequestId = useRef(0);
  const selectedIdRef = useRef<number | null>(null);
  const sessionErrorRef = useRef("");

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

  const loadRecords = useCallback(async () => {
    try {
      const history = await api.get<Checkin[]>("/api/checkins?limit=200");
      const map: Record<string, Checkin> = {};
      for (const record of history) {
        const key = checkinKey(record.account_id, record.lesson_id);
        const previous = map[key];
        if (
          !previous ||
          new Date(record.updated_at).getTime() >= new Date(previous.updated_at).getTime()
        ) {
          map[key] = record;
        }
      }
      setRecords(map);
    } catch {
      // 历史记录加载失败不影响课堂列表和签到。
    }
  }, []);

  const loadLessons = useCallback(
    async (accountId: number, silent = false) => {
      const requestId = ++lessonsRequestId.current;
      if (!silent) {
        setLoadingLessons(true);
        setError("");
      }
      try {
        const response = await api.get<LessonsResponse>(
          `/api/accounts/${accountId}/lessons`,
        );
        if (
          requestId !== lessonsRequestId.current ||
          selectedIdRef.current !== accountId
        ) {
          return;
        }
        setClassrooms(response.classrooms || []);
        setLastUpdated(new Date());
        setError("");
        sessionErrorRef.current = "";
      } catch (err) {
        if (
          requestId !== lessonsRequestId.current ||
          selectedIdRef.current !== accountId
        ) {
          return;
        }
        if (err instanceof ApiError) {
          const expired =
            err.code === "YKT_SESSION_EXPIRED" || err.code === "COOKIE_INVALID";
          if (!silent) setError(err.message);
          if (expired) {
            if (sessionErrorRef.current !== err.message) {
              sessionErrorRef.current = err.message;
              toast(err.message, "error");
            }
            loadAccounts();
          }
        } else if (!silent) {
          setError("获取进行中课堂失败");
        }
      } finally {
        if (requestId === lessonsRequestId.current) {
          setLoadingLessons(false);
        }
      }
    },
    [loadAccounts, toast],
  );

  useEffect(() => {
    loadAccounts();
    loadRecords();
  }, [loadAccounts, loadRecords]);

  useEffect(() => {
    selectedIdRef.current = selectedId;
    if (selectedAccount && !selectedAccount.authorized) {
      setClassrooms([]);
      return;
    }
    if (selectedId) loadLessons(selectedId);
    else setClassrooms([]);
  }, [selectedId, selectedAccount, loadLessons]);

  useEffect(() => {
    if (
      !selectedId ||
      !selectedAccount ||
      selectedAccount.status !== "active" ||
      !selectedAccount.authorized
    ) {
      return;
    }
    const tick = () => {
      if (document.visibilityState === "visible") {
        loadLessons(selectedId, true);
        // 后台自动回读考勤后，无需手动刷新即可更新卡片状态。
        void loadRecords();
      }
    };
    const timer = window.setInterval(tick, 30_000);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [selectedId, selectedAccount, loadLessons, loadRecords]);

  async function refreshCurrent() {
    if (selectedId) {
      await loadLessons(selectedId);
    } else {
      await loadAccounts();
    }
    await loadRecords();
  }

  async function handleCheckin(classroom: Classroom, source: 21 | 46 = 21) {
    if (!selectedAccount || classroom.lessonId === null) return;
    const lessonId = String(classroom.lessonId);
    const key = checkinKey(selectedAccount.id, lessonId);
    setPendingKey(key);
    try {
      const record = await api.post<Checkin>("/api/checkins", {
        account_id: selectedAccount.id,
        classroom_id: String(classroom.classroomId ?? ""),
        lesson_id: lessonId,
        course_name: classroom.courseName || "",
        classroom_name: classroom.classroomName || "",
        source,
      });
      setRecords((current) => ({ ...current, [key]: record }));
      const kind = record.attend_status === true ? "success" : "info";
      toast(record.message, kind);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "YKT_DYNAMIC_QR_REQUIRED" && source !== 46) {
          // 普通入口被拒，先让用户确认，再用 source=46 重试。
          setDynamicPrompt(classroom);
          toast("该课程为动态二维码，请确认是否签到", "info");
          await loadRecords();
          return;
        }
        toast(err.message, "error");
        if (err.code === "YKT_SESSION_EXPIRED" || err.code === "COOKIE_INVALID") {
          loadAccounts();
        }
        // 失败记录可能已落库，同步一次让卡片显示真实原因。
        await loadRecords();
      } else {
        toast("签到请求失败，请重试", "error");
      }
    } finally {
      setPendingKey(null);
    }
  }

  return (
    <div className="stack-lg">
      <section className="page-head dashboard-head">
        <div>
          <p className="eyebrow">Dashboard</p>
          <h1>进行中的课堂</h1>
          <p className="muted">
            想更方便？
            <Link className="inline-link" to="/settings#install">安装为 App</Link>
          </p>
        </div>
        <div className="head-actions">
          {lastUpdated ? (
            <span className="muted small">更新于 {lastUpdated.toLocaleTimeString("zh-CN")}</span>
          ) : null}
          <button
            className="btn btn-ghost"
            onClick={refreshCurrent}
            disabled={loadingLessons || loadingAccounts}
          >
            <RefreshIcon size={16} />
            刷新
          </button>
        </div>
      </section>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      <section className="card deprecation-notice" aria-label="动态码签到功能公告">
        <span className="deprecation-icon">
          <AlertIcon size={20} />
        </span>
        <div className="deprecation-copy">
          <div className="deprecation-head">
            <h2>动态码签到功能已不再可用</h2>
            <span className="badge badge-warning">2026-12-11 更新</span>
          </div>
          <p>
            受雨课堂 12 月 11 日更新影响，基于动态二维码的签到方案已失效，相关入口不再保证可用。
            相关代码已开源，可供学习研究；相关技术报告将更新至博客。
          </p>
          <div className="deprecation-links">
            <a
              className="btn btn-ghost btn-small"
              href="https://github.com/ZHFlame/cjRainClass"
              target="_blank"
              rel="noopener noreferrer"
            >
              查看开源代码
              <ExternalLinkIcon size={13} />
            </a>
            <a
              className="btn btn-ghost btn-small"
              href="https://www.fxdev.cn"
              target="_blank"
              rel="noopener noreferrer"
            >
              阅读技术报告
              <ExternalLinkIcon size={13} />
            </a>
          </div>
        </div>
      </section>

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
                  <span
                    className={`status-dot ${
                      account.authorized ? account.status : "unauthorized"
                    }`}
                  />
                  <AccountAvatar account={account} />
                  <span>{account.name}</span>
                  {account.school_number ? <small>{account.school_number}</small> : null}
                </button>
              ))}
            </div>
          </section>

          {selectedAccount && !selectedAccount.authorized ? (
            <div className="alert alert-danger">
              该雨课堂账号未授权：{selectedAccount.authorization_message || "学号与当前登录账号不匹配"}。
              请到
              <Link to="/accounts"> 账号页 </Link>
              删除后重新扫码，或校验账号信息。
            </div>
          ) : selectedAccount && selectedAccount.status !== "active" ? (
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
              <span className="muted small">
                {selectedAccount
                  ? `${selectedAccount.name} · 每 30 秒自动刷新`
                  : ""}
              </span>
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
                <p className="muted">老师开始上课后会自动出现，也可以点右上角刷新。</p>
              </div>
            ) : (
              <div className="lesson-grid">
                {classrooms.map((classroom) => {
                  const lessonId = String(classroom.lessonId ?? "");
                  const key = selectedAccount
                    ? checkinKey(selectedAccount.id, lessonId)
                    : lessonId;
                  const record = records[key];
                  const done = record?.request_ok === true;
                  const enterPath = selectedAccount
                    ? classroomPath(selectedAccount.id, classroom)
                    : "";
                  const busy = pendingKey === key;
                  return (
                    <article className="card lesson-card" key={lessonId || `${classroom.classroomId}`}>
                      <div className="lesson-top">
                        <span className="lesson-icon">
                          <BookIcon size={20} />
                        </span>
                        <div className="lesson-title">
                          <h3>
                            {enterPath ? (
                              <Link className="lesson-title-link" to={enterPath}>
                                {classroom.courseName || "未知课程"}
                              </Link>
                            ) : (
                              classroom.courseName || "未知课程"
                            )}
                          </h3>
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
                        {!done ? (
                          <button
                            className="btn btn-primary"
                            onClick={() => handleCheckin(classroom)}
                            disabled={
                              busy ||
                              !classroom.lessonId ||
                              classroom.classroomId === null ||
                              classroom.classroomId === undefined
                            }
                          >
                            {busy ? <span className="spinner small" /> : null}
                            {busy ? "签到中…" : "签到"}
                          </button>
                        ) : null}

                        {enterPath ? (
                          <Link
                            className={`btn ${done ? "btn-primary" : "btn-ghost"}`}
                            to={enterPath}
                            title={done ? "进入课堂" : "进入课堂时会自动签到"}
                          >
                            {done ? "进入课堂" : "签到并进入"}
                          </Link>
                        ) : null}

                        {record?.request_ok && record.attend_status !== true ? (
                          <p className="checkin-time muted small">
                            {record.next_readback_at
                              ? "考勤由系统自动回读，无需手动操作"
                              : "考勤暂未确认"}
                          </p>
                        ) : null}

                        {record ? (
                          <p className="checkin-time muted small">
                            最近检查 {formatDateTime(record.updated_at)}
                          </p>
                        ) : null}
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

      <Disclaimer />

      <Modal
        open={dynamicPrompt !== null}
        title="动态二维码签到"
        onClose={() => setDynamicPrompt(null)}
        width={440}
      >
        <div className="dynamic-qr-prompt">
          <p className="dynamic-qr-text">该课程为动态二维码，是否进行签到？</p>
          <p className="muted small">
            确认后将使用 source=46 重新提交签到；取消则保留本次失败记录。
          </p>
          <div className="modal-actions">
            <button
              className="btn btn-ghost"
              onClick={() => {
                setDynamicPrompt(null);
                toast("已取消动态二维码签到", "info");
              }}
            >
              取消
            </button>
            <button
              className="btn btn-primary"
              onClick={async () => {
                const prompt = dynamicPrompt;
                setDynamicPrompt(null);
                if (prompt) await handleCheckin(prompt, 46);
              }}
            >
              使用 source=46 签到
            </button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
