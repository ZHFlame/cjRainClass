import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../api";
import type { ClassroomSnapshot, ClassroomSlide } from "../types";
import { Modal } from "../components/Modal";
import { useToast } from "../components/Toast";
import {
  ArrowLeftIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  DownloadIcon,
  ExpandIcon,
  RefreshIcon,
  TimerIcon,
} from "../components/Icons";

const TYPE_LABELS: Record<number, string> = {
  1: "单选题",
  2: "多选题",
  3: "投票题",
  4: "填空题",
  5: "简答题",
};

function typeLabel(type: number) {
  return TYPE_LABELS[type] || "题目";
}

function formatCountdown(ms: number) {
  const total = Math.ceil(Math.max(0, ms) / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) return `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
  return `${minutes}:${String(seconds).padStart(2, "0")}`;
}

function errorMessage(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

function splitCourseName(value: string | null) {
  return value || "";
}

export function ClassroomPage() {
  const { accountId, lessonId } = useParams();
  const [searchParams] = useSearchParams();
  const toast = useToast();
  const account = Number(accountId);
  const lesson = lessonId || "";
  const classroomId = searchParams.get("classroom_id") || "";
  const queryCourse = splitCourseName(searchParams.get("course_name"));
  const queryClassroom = splitCourseName(searchParams.get("classroom_name"));

  const [snapshot, setSnapshot] = useState<ClassroomSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [joining, setJoining] = useState(false);
  const [error, setError] = useState("");
  const [source, setSource] = useState<21 | 46>(21);
  const [dynamicPrompt, setDynamicPrompt] = useState(false);
  const [connectionMode, setConnectionMode] = useState<"joining" | "sse" | "polling" | "offline">("joining");
  const [viewIndex, setViewIndex] = useState(1);
  const [follow, setFollow] = useState(true);
  const [answer, setAnswer] = useState<string[]>([]);
  const [textAnswer, setTextAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [latePrompt, setLatePrompt] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [imageError, setImageError] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [focusedProblemId, setFocusedProblemId] = useState<string | null>(null);

  const followRef = useRef(true);
  const snapshotRef = useRef<ClassroomSnapshot | null>(null);
  const serverOffsetRef = useRef(0);
  const stageRef = useRef<HTMLDivElement | null>(null);

  const stateUrl = `/api/accounts/${account}/lessons/${lesson}/classroom/state`;
  const eventsUrl = `/api/accounts/${account}/lessons/${lesson}/classroom/events`;
  const pdfUrl = `/api/accounts/${account}/lessons/${lesson}/classroom/export.pdf`;

  const applySnapshot = useCallback((data: ClassroomSnapshot) => {
    const previous = snapshotRef.current;
    if (
      previous &&
      data.instance_id === previous.instance_id &&
      data.version < previous.version
    ) {
      return;
    }
    snapshotRef.current = data;
    setSnapshot(data);
    serverOffsetRef.current = data.server_time_ms - Date.now();
    if (data.slide_index > 0) {
      if (followRef.current) {
        setViewIndex(data.slide_index);
      } else {
        setViewIndex((current) => (current > 0 ? current : data.slide_index));
      }
    }
  }, []);

  const join = useCallback(
    async (nextSource: 21 | 46 = 21, refresh = false) => {
      if (!Number.isFinite(account) || !lesson) {
        setError("课堂地址不完整");
        setLoading(false);
        return;
      }
      setJoining(true);
      setError("");
      try {
        const data = await api.post<ClassroomSnapshot>(
          `/api/accounts/${account}/lessons/${lesson}/classroom`,
          {
            classroom_id: classroomId,
            course_name: queryCourse,
            classroom_name: queryClassroom,
            source: nextSource,
            refresh,
          },
        );
        applySnapshot(data);
        setSource(nextSource);
        setLoading(false);
        // 先按轮询展示，SSE 一旦连上会立即切到实时同步。
        setConnectionMode("polling");
      } catch (err) {
        if (err instanceof ApiError && err.code === "YKT_DYNAMIC_QR_REQUIRED" && nextSource !== 46) {
          setDynamicPrompt(true);
          setLoading(false);
          return;
        }
        setError(errorMessage(err, "进入课堂失败"));
        setLoading(false);
      } finally {
        setJoining(false);
      }
    },
    [account, applySnapshot, classroomId, lesson, queryClassroom, queryCourse],
  );

  useEffect(() => {
    setFollow(true);
    followRef.current = true;
    setViewIndex(1);
    setSnapshot(null);
    snapshotRef.current = null;
    setLoading(true);
    join(21);
  }, [join]);

  const fetchState = useCallback(async () => {
    try {
      const data = await api.get<ClassroomSnapshot>(stateUrl);
      applySnapshot(data);
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return false;
      setConnectionMode("offline");
      return false;
    }
  }, [applySnapshot, stateUrl]);

  useEffect(() => {
    if (!snapshot) return;
    let cancelled = false;
    let eventSource: EventSource | null = null;
    let pollTimer = 0;
    let retryTimer = 0;
    let fallbackTimer = 0;

    const stopPolling = () => {
      if (pollTimer) {
        window.clearInterval(pollTimer);
        pollTimer = 0;
      }
    };

    const startPolling = () => {
      if (cancelled || pollTimer) return;
      setConnectionMode("polling");
      const poll = async () => {
        if (cancelled) return;
        await fetchState();
      };
      poll();
      pollTimer = window.setInterval(poll, 1500);
    };

    const connect = () => {
      if (cancelled) return;
      if (!("EventSource" in window)) {
        startPolling();
        return;
      }
      eventSource = new EventSource(eventsUrl);
      // SSE 被代理/网络静默挂起时，4 秒后自动降级到轮询。
      window.clearTimeout(fallbackTimer);
      fallbackTimer = window.setTimeout(startPolling, 4000);
      eventSource.onopen = () => {
        if (cancelled) return;
        window.clearTimeout(fallbackTimer);
        stopPolling();
        setConnectionMode("sse");
      };
      eventSource.onmessage = (event) => {
        if (cancelled) return;
        try {
          applySnapshot(JSON.parse(event.data) as ClassroomSnapshot);
          setConnectionMode("sse");
        } catch {
          // 忽略格式异常的心跳/事件，下一次推送会覆盖。
        }
      };
      eventSource.onerror = () => {
        if (cancelled) return;
        eventSource?.close();
        eventSource = null;
        startPolling();
        window.clearTimeout(retryTimer);
        retryTimer = window.setTimeout(connect, 20_000);
      };
    };

    connect();
    return () => {
      cancelled = true;
      eventSource?.close();
      stopPolling();
      window.clearTimeout(retryTimer);
      window.clearTimeout(fallbackTimer);
    };
  }, [applySnapshot, eventsUrl, fetchState, snapshot !== null]);

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible") fetchState();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [fetchState]);

  useEffect(() => {
    const onFullscreen = () => setImageError(false);
    document.addEventListener("fullscreenchange", onFullscreen);
    return () => document.removeEventListener("fullscreenchange", onFullscreen);
  }, []);

  const slides = snapshot?.slides ?? [];
  const currentSlide = slides.find((slide) => slide.index === viewIndex) ?? slides[0] ?? null;
  const unlockedProblems = snapshot?.unlocked_problems ?? [];
  const focusedProblem = focusedProblemId
    ? unlockedProblems.find((problem) => problem.problemId === focusedProblemId) ?? null
    : null;
  const active = focusedProblem ?? snapshot?.active_problem ?? null;
  const remainingMs = active?.deadline_ms
    ? Math.max(0, active.deadline_ms - (now + serverOffsetRef.current))
    : null;
  const isLate = remainingMs !== null && remainingMs <= 0;
  const currentIndex = slides.findIndex((slide) => slide.index === currentSlide?.index);
  const teacherIndex = snapshot?.slide_index ?? 0;
  const notFollowing = !follow && teacherIndex > 0 && currentSlide?.index !== teacherIndex;

  useEffect(() => {
    setImageError(false);
  }, [currentSlide?.image_url]);

  useEffect(() => {
    if (focusedProblemId && !unlockedProblems.some((problem) => problem.problemId === focusedProblemId)) {
      setFocusedProblemId(null);
    }
  }, [focusedProblemId, unlockedProblems]);

  useEffect(() => {
    if (!snapshot) return;
    if (currentSlide?.index) return;
    if (slides.length > 0) setViewIndex(slides[0].index);
  }, [currentSlide?.index, slides, snapshot]);

  useEffect(() => {
    if (!active) {
      setAnswer([]);
      setTextAnswer("");
      return;
    }
    if (active.problemType === 4) {
      setAnswer(Array(Math.max(1, active.blanks.length)).fill(""));
    } else {
      setAnswer([]);
    }
    setTextAnswer("");
  }, [active?.problemId, active?.problemType, active?.blanks.length]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement) {
        return;
      }
      if (event.key === "ArrowLeft") moveSlide(-1);
      if (event.key === "ArrowRight") moveSlide(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  function setFollowing(next: boolean) {
    setFollow(next);
    followRef.current = next;
  }

  function moveSlide(delta: number) {
    if (slides.length === 0) return;
    const base = currentIndex >= 0 ? currentIndex : 0;
    const next = Math.min(slides.length - 1, Math.max(0, base + delta));
    setFollowing(false);
    setViewIndex(slides[next].index);
  }

  function goToSlide(slide: ClassroomSlide) {
    setFollowing(false);
    setViewIndex(slide.index);
  }

  function followTeacher() {
    setFollowing(true);
    if (teacherIndex > 0) setViewIndex(teacherIndex);
  }

  function toggleChoice(key: string) {
    if (!active) return;
    if (active.problemType === 2) {
      setAnswer((current) =>
        current.includes(key) ? current.filter((item) => item !== key) : [...current, key],
      );
      return;
    }
    setAnswer([key]);
  }

  function readyAnswer(): string | string[] {
    if (!active) return "";
    if (active.problemType === 5) return textAnswer.trim();
    if (active.problemType === 4) return answer.map((item) => item);
    return answer;
  }

  async function doSubmit() {
    if (!active) return;
    const result = readyAnswer();
    if (
      (typeof result === "string" && !result) ||
      (Array.isArray(result) && (!result.length || result.every((item) => !item.trim())))
    ) {
      toast("请先填写或选择答案", "info");
      return;
    }
    setBusy(true);
    setLatePrompt(false);
    try {
      const response = await api.post<{ message: string; late: boolean }>(
        `/api/accounts/${account}/lessons/${lesson}/classroom/answers`,
        {
          problem_id: active.problemId,
          problem_type: active.problemType,
          result,
        },
      );
      toast(response.message, response.late ? "info" : "success");
      await fetchState();
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "CLASSROOM_SESSION_EXPIRED") {
          toast("课堂凭证已失效，正在重新进入…", "info");
          await join(source, true);
        } else if (err.code === "PROBLEM_CHANGED") {
          toast("题目已变化，已刷新课堂状态", "info");
          await fetchState();
        } else {
          toast(err.message, "error");
        }
      } else {
        toast("提交失败，请稍后重试", "error");
      }
    } finally {
      setBusy(false);
    }
  }

  function requestSubmit() {
    if (!active) return;
    if (isLate) {
      setLatePrompt(true);
      return;
    }
    void doSubmit();
  }

  async function handleExport() {
    setExporting(true);
    try {
      const response = await fetch(pdfUrl, { credentials: "include" });
      if (!response.ok) {
        let message = "导出 PDF 失败";
        try {
          const data = await response.json();
          message = typeof data.detail === "string" ? data.detail : data.detail?.message || message;
        } catch {
          // 使用默认提示
        }
        throw new Error(message);
      }
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${snapshot?.course_name || "课堂"}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      toast(err instanceof Error ? err.message : "导出 PDF 失败", "error");
    } finally {
      setExporting(false);
    }
  }

  async function toggleFullscreen() {
    if (document.fullscreenElement) {
      await document.exitFullscreen();
      return;
    }
    try {
      await stageRef.current?.requestFullscreen();
    } catch {
      toast("当前浏览器不支持全屏", "info");
    }
  }

  const statusLabel = snapshot?.lesson_finished
    ? "课堂已结束"
    : connectionMode === "sse"
      ? "实时同步"
      : connectionMode === "polling"
        ? "轮询同步"
        : connectionMode === "offline"
          ? "连接中断"
          : "连接中";

  const courseName = snapshot?.course_name || queryCourse || "课堂";
  const classroomName = snapshot?.classroom_name || queryClassroom || "";

  return (
    <div className="classroom-page">
      <div className="classroom-head">
        <div className="classroom-head-main">
          <Link className="btn btn-ghost btn-small" to="/">
            <ArrowLeftIcon size={16} />
            返回
          </Link>
          <div>
            <p className="eyebrow">Classroom</p>
            <h1>{courseName}</h1>
            <p className="muted">{classroomName || "雨课堂课堂"}</p>
          </div>
        </div>
        <div className="classroom-head-actions">
          <span className={`badge ${snapshot?.lesson_finished ? "badge-danger" : connectionMode === "offline" ? "badge-warning" : "badge-success"}`}>
            {statusLabel}
          </span>
          <button
            className="btn btn-ghost btn-small"
            onClick={() => fetchState()}
            disabled={joining}
          >
            <RefreshIcon size={15} />
            刷新状态
          </button>
          <button
            className="btn btn-ghost btn-small"
            onClick={handleExport}
            disabled={exporting || slides.length === 0}
          >
            <DownloadIcon size={15} />
            {exporting ? "导出中…" : "导出 PDF"}
          </button>
        </div>
      </div>

      {snapshot?.error ? (
        <div className="alert alert-warning classroom-error">
          <span>{snapshot.error}</span>
          <button className="btn btn-ghost btn-small" onClick={() => join(source, true)}>
            重新进入
          </button>
        </div>
      ) : null}
      {error ? (
        <div className="alert alert-danger classroom-error">
          <span>{error}</span>
          <button className="btn btn-ghost btn-small" onClick={() => join(21)}>
            重试
          </button>
        </div>
      ) : null}

      {loading && !snapshot ? (
        <div className="card empty-card">
          <span className="spinner" />
          <p className="muted">{joining ? "正在进入课堂并自动签到…" : "正在加载课堂…"}</p>
        </div>
      ) : (
        <div className="classroom-grid">
          <section className="card ppt-card">
            <div className="ppt-card-head">
              <div>
                <h2>{snapshot?.presentation_title || "课堂 PPT"}</h2>
                <p className="muted small">
                  {slides.length > 0 ? `${currentIndex + 1} / ${slides.length}` : "等待 PPT 数据"}
                </p>
              </div>
              <div className="ppt-head-actions">
                {notFollowing ? (
                  <button className="btn btn-ghost btn-small" onClick={followTeacher}>
                    跟随课堂
                  </button>
                ) : null}
                <button className="icon-btn" onClick={toggleFullscreen} title="全屏" aria-label="全屏">
                  <ExpandIcon size={18} />
                </button>
              </div>
            </div>

            <div className="ppt-stage" ref={stageRef}>
              {currentSlide && !imageError ? (
                <img
                  className="ppt-image"
                  src={currentSlide.image_url}
                  alt={`第 ${currentSlide.index} 页`}
                  onError={() => setImageError(true)}
                  draggable={false}
                />
              ) : (
                <div className="ppt-placeholder">
                  <span className="spinner" />
                  <p>{imageError ? "PPT 图片加载失败" : "等待 PPT 加载…"}</p>
                </div>
              )}
              <button
                className="ppt-nav ppt-nav-prev"
                onClick={() => moveSlide(-1)}
                disabled={currentIndex <= 0}
                aria-label="上一页"
              >
                <ChevronLeftIcon size={22} />
              </button>
              <button
                className="ppt-nav ppt-nav-next"
                onClick={() => moveSlide(1)}
                disabled={currentIndex < 0 || currentIndex >= slides.length - 1}
                aria-label="下一页"
              >
                <ChevronRightIcon size={22} />
              </button>
            </div>

            {slides.length > 1 ? (
              <div className="ppt-thumbs" aria-label="PPT 页面">
                {slides.map((slide) => (
                  <button
                    key={slide.index}
                    className={`ppt-thumb${slide.index === currentSlide?.index ? " active" : ""}`}
                    onClick={() => goToSlide(slide)}
                    aria-label={`第 ${slide.index} 页`}
                  >
                    <img src={slide.thumbnail_url} alt="" loading="lazy" />
                    {slide.has_problem ? <span className="ppt-thumb-dot" /> : null}
                  </button>
                ))}
              </div>
            ) : null}
          </section>

          <aside className="card problem-card">
            <div className="problem-card-head">
              <div>
                <h2>课堂题目</h2>
                <p className="muted small">
                  {active ? `${typeLabel(active.problemType)} · ${active.score > 0 ? `${active.score} 分` : "进行中"}` : "等待老师发布"}
                </p>
              </div>
              <div className="problem-head-actions">
                {focusedProblemId && snapshot?.active_problem && focusedProblemId !== snapshot.active_problem.problemId ? (
                  <button
                    className="btn btn-ghost btn-small"
                    onClick={() => setFocusedProblemId(null)}
                  >
                    返回当前题
                  </button>
                ) : null}
                {active && remainingMs !== null ? (
                  <span className={`countdown${isLate ? " late" : ""}`}>
                    <TimerIcon size={15} />
                    {isLate ? "已超时" : formatCountdown(remainingMs)}
                  </span>
                ) : null}
              </div>
            </div>

            {!active ? (
              <div className="problem-empty">
                <p className="muted">老师发布题目后，这里会出现答题面板。</p>
              </div>
            ) : (
              <div className="problem-content">
                {active.submitted ? (
                  <span className={`badge ${active.submitted.late ? "badge-warning" : "badge-success"}`}>
                    {active.submitted.late ? "已补交" : "已提交"}
                  </span>
                ) : null}
                <p className="problem-body">{active.body}</p>

                {active.problemType === 1 || active.problemType === 3 || active.problemType === 2 ? (
                  <div className="problem-options">
                    {active.options.map((option) => {
                      const selected = answer.includes(option.key);
                      return (
                        <button
                          key={option.key}
                          type="button"
                          className={`problem-option${selected ? " selected" : ""}`}
                          onClick={() => toggleChoice(option.key)}
                        >
                          <span className={`option-marker${active.problemType === 2 ? " square" : ""}`}>
                            {selected ? "✓" : option.key}
                          </span>
                          <span>{option.value}</span>
                        </button>
                      );
                    })}
                  </div>
                ) : null}

                {active.problemType === 4 ? (
                  <div className="problem-blanks">
                    {(active.blanks.length > 0 ? active.blanks : [{ num: 1, score: 0 }]).map((blank, index) => (
                      <label className="field" key={blank.num}>
                        <span>第 {blank.num} 空</span>
                        <input
                          className="input"
                          value={answer[index] || ""}
                          onChange={(event) => {
                            const next = [...answer];
                            next[index] = event.target.value;
                            setAnswer(next);
                          }}
                          placeholder={`请输入第 ${blank.num} 空的答案`}
                        />
                      </label>
                    ))}
                  </div>
                ) : null}

                {active.problemType === 5 ? (
                  <label className="field">
                    <span>你的答案</span>
                    <textarea
                      className="input answer-textarea"
                      value={textAnswer}
                      onChange={(event) => setTextAnswer(event.target.value)}
                      placeholder="请输入答案"
                      rows={6}
                    />
                  </label>
                ) : null}

                {isLate ? (
                  <div className="alert alert-warning problem-late">
                    倒计时已结束，可在课堂结束前继续提交；提交将通过补交接口发送。
                  </div>
                ) : remainingMs === null ? (
                  <p className="muted small">本题未设置倒计时。</p>
                ) : null}

                <button
                  className={`btn btn-primary btn-block${isLate ? " late-submit" : ""}`}
                  onClick={requestSubmit}
                  disabled={busy || snapshot?.lesson_finished}
                >
                  {busy ? <span className="spinner small" /> : null}
                  {busy
                    ? "提交中…"
                    : isLate
                      ? active.submitted
                        ? "再次补交"
                        : "超时补交"
                      : active.submitted
                        ? "再次提交"
                        : "提交答案"}
                </button>
              </div>
            )}
          </aside>
        </div>
      )}

      {snapshot && snapshot.timeline.length > 0 ? (
        <section className="card classroom-timeline">
          <div className="card-head">
            <h2>课堂动态</h2>
            <span className="muted small">最近 {Math.min(8, snapshot.timeline.length)} 条</span>
          </div>
          <div className="timeline-list">
            {snapshot.timeline
              .slice(-8)
              .reverse()
              .map((event, index) => (
                <button
                  key={`${event.dt}-${event.type}-${index}`}
                  className={`timeline-item${event.si ? " clickable" : ""}`}
                  onClick={() => {
                    if (event.problemId) setFocusedProblemId(event.problemId);
                    if (event.si) {
                      setFollowing(false);
                      setViewIndex(event.si);
                    }
                  }}
                >
                  <span className="timeline-dot" />
                  <span>{event.title || (event.type === "problem" ? "题目发布" : event.type)}</span>
                  {event.si ? <span className="muted small">第 {event.si} 页</span> : null}
                </button>
              ))}
          </div>
        </section>
      ) : null}

      <Modal
        open={dynamicPrompt}
        title="动态二维码签到"
        onClose={() => {
          setDynamicPrompt(false);
          setError("已取消动态二维码签到");
        }}
        footer={
          <>
            <button
              className="btn btn-ghost"
              onClick={() => {
                setDynamicPrompt(false);
                setError("已取消动态二维码签到");
              }}
            >
              取消
            </button>
            <button
              className="btn btn-primary"
              onClick={() => {
                setDynamicPrompt(false);
                void join(46, true);
              }}
            >
              使用 source=46 签到
            </button>
          </>
        }
      >
        <p className="dynamic-qr-text">该课程为动态二维码，是否进行签到？</p>
        <p className="muted small">确认后将使用 source=46 重新签到，并自动进入课堂。</p>
      </Modal>

      <Modal
        open={latePrompt}
        title="倒计时已结束"
        onClose={() => setLatePrompt(false)}
        footer={
          <>
            <button className="btn btn-ghost" onClick={() => setLatePrompt(false)}>
              取消
            </button>
            <button className="btn btn-primary" onClick={() => void doSubmit()} disabled={busy}>
              {busy ? "提交中…" : "确认补交"}
            </button>
          </>
        }
      >
        <p className="dynamic-qr-text">将使用补交接口提交答案，是否继续？</p>
        <p className="muted small">课堂结束后将不能再补交。</p>
      </Modal>
    </div>
  );
}
