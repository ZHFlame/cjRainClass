import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../api";
import type {
  ClassroomPresentation,
  ClassroomProblem,
  ClassroomSlide,
  ClassroomSnapshot,
} from "../types";
import { Modal } from "../components/Modal";
import { RichText } from "../components/RichText";
import { useToast } from "../components/Toast";
import {
  ArrowLeftIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  DownloadIcon,
  ExpandIcon,
  RefreshIcon,
  TimerIcon,
  ZoomInIcon,
  ZoomOutIcon,
} from "../components/Icons";
import {
  loadDrafts,
  removeDraft,
  saveDraft,
  type ProblemDraft,
} from "../lib/classroomDraft";
import { ClassroomTelemetry } from "../lib/classroomTelemetry";
import {
  isTwoColumnLayout,
  optionText,
  orderOptionsByPosition,
} from "../lib/classroomOptions";

const TYPE_LABELS: Record<number, string> = {
  1: "单选题",
  2: "多选题",
  3: "投票题",
  4: "填空题",
  5: "简答题",
};

interface PendingSubmission {
  problemId: string;
  problemType: number;
  result: string | string[];
  late: boolean;
}

function typeLabel(type: number) {
  return TYPE_LABELS[type] || "未知题型";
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

function friendlyClassroomError(message: string) {
  if (message.includes("PPT 加载失败")) return "课件加载失败，可以点击“重载课件”重试。";
  if (message.includes("课堂连接中断")) return "课堂连接中断，正在自动重连。";
  return message;
}

function playNewProblemAlert() {
  try {
    const AudioContextClass =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (AudioContextClass) {
      const context = new AudioContextClass();
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      oscillator.type = "sine";
      oscillator.frequency.value = 880;
      gain.gain.setValueAtTime(0.0001, context.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.12, context.currentTime + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, context.currentTime + 0.24);
      oscillator.connect(gain).connect(context.destination);
      oscillator.start();
      oscillator.stop(context.currentTime + 0.26);
      void context.close();
    }
  } catch {
    // 浏览器阻止自动播放时静默失败。
  }
  try {
    navigator.vibrate?.(120);
  } catch {
    // ignore
  }
}

function answerFromAttempt(
  problem: ClassroomProblem,
  local?: { answer: string | string[] } | null,
): string | string[] | null {
  return (
    problem.submitted?.answer ??
    problem.last_attempt?.answer ??
    local?.answer ??
    null
  );
}

function attemptStatus(problem: ClassroomProblem, now: number, offset: number) {
  if (problem.published === false) return { label: "未发布", tone: "muted" };
  if (problem.submitted) {
    return { label: problem.submitted.late ? "已补交" : "已提交", tone: "success" };
  }
  if (problem.last_attempt && !problem.last_attempt.success) {
    return { label: "上次失败", tone: "danger" };
  }
  if (problem.deadline_ms && problem.deadline_ms <= now + offset) {
    return { label: "可补交", tone: "warning" };
  }
  return { label: "未作答", tone: "info" };
}

const SlideThumbs = memo(function SlideThumbs({
  slides,
  currentIndex,
  onSelect,
}: {
  slides: ClassroomSlide[];
  currentIndex: number;
  onSelect: (slide: ClassroomSlide) => void;
}) {
  return (
    <div className="ppt-thumbs" aria-label="PPT 页面">
      {slides.map((slide, index) => (
        <button
          key={slide.index}
          className={`ppt-thumb${index === currentIndex ? " active" : ""}`}
          onClick={() => onSelect(slide)}
          aria-label={`第 ${slide.index} 页`}
          aria-current={index === currentIndex ? "page" : undefined}
        >
          <img
            src={slide.thumbnail_url}
            alt=""
            loading="lazy"
            decoding="async"
            onError={(event) => {
              event.currentTarget.style.visibility = "hidden";
            }}
          />
          {slide.has_problem ? <span className="ppt-thumb-dot" /> : null}
        </button>
      ))}
    </div>
  );
});

export function ClassroomPage() {
  const { accountId, lessonId } = useParams();
  const [searchParams] = useSearchParams();
  const toast = useToast();
  const account = Number(accountId);
  const lesson = lessonId || "";
  const classroomId = searchParams.get("classroom_id") || "";
  const queryCourse = searchParams.get("course_name") || "";
  const queryClassroom = searchParams.get("classroom_name") || "";

  const [snapshot, setSnapshot] = useState<ClassroomSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [joining, setJoining] = useState(false);
  const [error, setError] = useState("");
  const [source, setSource] = useState<21 | 46>(21);
  const [dynamicPrompt, setDynamicPrompt] = useState(false);
  const [connectionMode, setConnectionMode] = useState<"joining" | "sse" | "polling" | "offline">("joining");
  const [sseKey, setSseKey] = useState(0);
  const [viewIndex, setViewIndex] = useState(1);
  const [follow, setFollow] = useState(true);
  const [zoom, setZoom] = useState(1);
  const [imageError, setImageError] = useState(false);
  const [imageRetry, setImageRetry] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [refreshingPpt, setRefreshingPpt] = useState(false);
  const [viewMode, setViewMode] = useState<"slides" | "answer">("slides");
  const [previewImage, setPreviewImage] = useState<string | null>(null);
  const [activePresentationId, setActivePresentationId] = useState("");
  const [extraPresentations, setExtraPresentations] = useState<
    Record<string, ClassroomPresentation>
  >({});
  const [loadingPresentation, setLoadingPresentation] = useState(false);

  const [drafts, setDrafts] = useState<Record<string, ProblemDraft>>(() =>
    loadDrafts(Number(accountId), lessonId || ""),
  );
  const [focusedProblemId, setFocusedProblemId] = useState<string | null>(null);
  const [lastActiveProblemId, setLastActiveProblemId] = useState<string | null>(null);
  const [answer, setAnswer] = useState<string[]>([]);
  const [textAnswer, setTextAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [latePrompt, setLatePrompt] = useState(false);
  const [pendingSubmission, setPendingSubmission] = useState<PendingSubmission | null>(null);
  const [localSubmitted, setLocalSubmitted] = useState<Record<string, { late: boolean; success: boolean; at: string; attempt: number; answer: string | string[]; message?: string }>>({});
  const [newProblemId, setNewProblemId] = useState<string | null>(null);
  const [inboxOpen, setInboxOpen] = useState(true);
  const [pageJump, setPageJump] = useState("");
  const [now, setNow] = useState(Date.now());

  const followRef = useRef(true);
  const snapshotRef = useRef<ClassroomSnapshot | null>(null);
  const serverOffsetRef = useRef(0);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const draftsRef = useRef(drafts);
  const activeProblemIdRef = useRef<string | null>(null);
  const busyRef = useRef(false);
  const initializedRef = useRef(false);
  const knownPublishedRef = useRef<Set<string>>(new Set());
  const lastActiveProblemRef = useRef<string | null>(null);
  const telemetryRef = useRef<ClassroomTelemetry | null>(null);

  const logTrace = useCallback(
    (event: string, data: Record<string, unknown> = {}) => {
      telemetryRef.current?.log(event, data);
    },
    [],
  );

  const stateUrl = `/api/accounts/${account}/lessons/${lesson}/classroom/state`;
  const eventsUrl = `/api/accounts/${account}/lessons/${lesson}/classroom/events`;
  const refreshUrl = `/api/accounts/${account}/lessons/${lesson}/classroom/refresh`;
  const pdfUrl = `/api/accounts/${account}/lessons/${lesson}/classroom/export.pdf`;

  useEffect(() => {
    draftsRef.current = drafts;
  }, [drafts, logTrace]);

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
    if (data.presentation_id) {
      setActivePresentationId((current) =>
        followRef.current || !current ? data.presentation_id : current,
      );
    }
    if (data.slide_index > 0) {
      if (followRef.current) {
        setViewIndex(data.slide_index);
      } else {
        setViewIndex((current) => (current > 0 ? current : data.slide_index));
      }
    }
  }, []);

  const join = useCallback(
    async (nextSource: 21 | 46 = 21, refresh = false, restart = false) => {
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
            restart,
          },
        );
        applySnapshot(data);
        setSource((data.source as 21 | 46) || nextSource);
        setLoading(false);
        setConnectionMode("polling");
        logTrace("join_success", {
          source: data.source,
          slides: data.slides.length,
          published: data.unlocked_problems.length,
          preview: data.preview_problems.length,
          restart,
        });
      } catch (err) {
        if (err instanceof ApiError && err.code === "YKT_DYNAMIC_QR_REQUIRED" && nextSource !== 46) {
          setDynamicPrompt(true);
          setLoading(false);
          logTrace("join_dynamic_qr", { source: nextSource });
          return;
        }
        setError(errorMessage(err, "进入课堂失败"));
        setLoading(false);
        logTrace("join_error", {
          code: err instanceof ApiError ? err.code : undefined,
          status: err instanceof ApiError ? err.status : undefined,
          message: errorMessage(err, "进入课堂失败"),
          source: nextSource,
        });
      } finally {
        setJoining(false);
      }
    },
    [account, applySnapshot, classroomId, lesson, queryClassroom, queryCourse, logTrace],
  );

  useEffect(() => {
    initializedRef.current = false;
    knownPublishedRef.current = new Set();
    activeProblemIdRef.current = null;
    lastActiveProblemRef.current = null;
    setFollow(true);
    followRef.current = true;
    setViewIndex(1);
    setZoom(1);
    setSnapshot(null);
    snapshotRef.current = null;
    setFocusedProblemId(null);
    setLastActiveProblemId(null);
    setDrafts(loadDrafts(account, lesson));
    setAnswer([]);
    setTextAnswer("");
    setLocalSubmitted({});
    setNewProblemId(null);
    setViewMode("slides");
    setPreviewImage(null);
    setPendingSubmission(null);
    setActivePresentationId("");
    setExtraPresentations({});
    setConnectionMode("joining");
    setLoading(true);
    void join(21);
  }, [account, join, lesson]);

  useEffect(() => {
    document.body.classList.add("classroom-immersive");
    return () => document.body.classList.remove("classroom-immersive");
  }, []);

  useEffect(() => {
    const telemetry = new ClassroomTelemetry(account, lesson);
    telemetryRef.current = telemetry;
    return () => {
      telemetry.log("page_close", {});
      telemetry.close();
      telemetryRef.current = null;
    };
  }, [account, lesson]);

  useEffect(() => {
    if (!snapshot?.trace_enabled) return;
    const telemetry = telemetryRef.current;
    if (!telemetry || telemetry.isEnabled()) return;
    telemetry.enable();
    telemetry.log("page_open", {
      account_id: account,
      lesson_id: lesson,
      user_agent: navigator.userAgent,
      viewport: `${window.innerWidth}x${window.innerHeight}`,
    });
    if (snapshot.error) telemetry.log("snapshot_error", { error: snapshot.error });
  }, [account, lesson, snapshot?.error, snapshot?.trace_enabled]);

  useEffect(() => {
    if (!snapshot?.trace_enabled || !telemetryRef.current) return;
    telemetryRef.current.log("snapshot", {
      version: snapshot.version,
      connection: snapshot.connection,
      channel: connectionMode,
      lesson_finished: snapshot.lesson_finished,
      slide_index: snapshot.slide_index,
      active_problem: snapshot.active_problem?.problemId ?? null,
      published_count: snapshot.unlocked_problems.length,
      preview_count: snapshot.preview_problems.length,
      error: snapshot.error || null,
    });
  }, [
    connectionMode,
    snapshot?.connection,
    snapshot?.error,
    snapshot?.lesson_finished,
    snapshot?.preview_problems.length,
    snapshot?.slide_index,
    snapshot?.trace_enabled,
    snapshot?.unlocked_problems.length,
    snapshot?.version,
    snapshot?.active_problem?.problemId,
  ]);

  const fetchState = useCallback(async () => {
    try {
      const data = await api.get<ClassroomSnapshot>(stateUrl);
      applySnapshot(data);
      setConnectionMode((current) => (current === "sse" ? "sse" : "polling"));
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return false;
      setConnectionMode((current) => (current === "sse" ? current : "offline"));
      logTrace("sync_error", {
        code: err instanceof ApiError ? err.code : undefined,
        status: err instanceof ApiError ? err.status : undefined,
      });
      return false;
    }
  }, [applySnapshot, logTrace, stateUrl]);

  useEffect(() => {
    if (!snapshot) return;
    let cancelled = false;
    let eventSource: EventSource | null = null;
    let pollTimer = 0;
    let retryTimer = 0;
    let fallbackTimer = 0;
    let pollBusy = false;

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
        if (cancelled || pollBusy) return;
        pollBusy = true;
        try {
          await fetchState();
        } finally {
          pollBusy = false;
        }
      };
      void poll();
      pollTimer = window.setInterval(poll, 1500);
    };

    const connect = () => {
      if (cancelled) return;
      if (!("EventSource" in window)) {
        startPolling();
        return;
      }
      eventSource = new EventSource(eventsUrl);
      window.clearTimeout(fallbackTimer);
      fallbackTimer = window.setTimeout(() => {
        logTrace("sse_fallback_polling", {});
        startPolling();
      }, 4000);
      eventSource.onopen = () => {
        if (cancelled) return;
        window.clearTimeout(fallbackTimer);
        stopPolling();
        setConnectionMode("sse");
        logTrace("sse_open", {});
      };
      eventSource.onmessage = (event) => {
        if (cancelled) return;
        try {
          applySnapshot(JSON.parse(event.data) as ClassroomSnapshot);
          stopPolling();
          setConnectionMode("sse");
        } catch {
          // 忽略格式异常的心跳/事件，下一次推送会覆盖。
        }
      };
      eventSource.onerror = () => {
        if (cancelled) return;
        eventSource?.close();
        eventSource = null;
        logTrace("sse_error", {});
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
  }, [applySnapshot, eventsUrl, fetchState, logTrace, snapshot !== null, sseKey]);

  useEffect(() => {
    const onVisible = () => {
      const state = document.visibilityState;
      logTrace("visibility", { state, channel: connectionMode });
      if (state !== "visible") return;
      void fetchState();
      if (connectionMode !== "sse") setSseKey((value) => value + 1);
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [connectionMode, fetchState, logTrace]);

  const presentations = useMemo(() => {
    const merged = new Map<string, ClassroomPresentation>();
    for (const presentation of snapshot?.presentations ?? []) {
      merged.set(presentation.id, presentation);
    }
    for (const [id, presentation] of Object.entries(extraPresentations)) {
      merged.set(id, presentation);
    }
    return [...merged.values()];
  }, [extraPresentations, snapshot?.presentations]);

  const activePresentation = presentations.find(
    (presentation) => presentation.id === activePresentationId,
  ) ?? presentations.find((presentation) => presentation.active)
    ?? presentations[0]
    ?? null;
  const slides = activePresentation?.slides?.length
    ? activePresentation.slides
    : activePresentation?.id === snapshot?.presentation_id
      ? snapshot?.slides ?? []
      : [];
  const currentSlide = slides.find((slide) => slide.index === viewIndex) ?? slides[0] ?? null;
  const currentIndex = slides.findIndex((slide) => slide.index === currentSlide?.index);
  const teacherIndex = activePresentation?.id === snapshot?.presentation_id
    ? snapshot?.slide_index ?? 0
    : 0;
  const viewingOtherPresentation = Boolean(
    snapshot?.presentation_id
      && activePresentation?.id
      && activePresentation.id !== snapshot.presentation_id,
  );
  const notFollowing = !follow && teacherIndex > 0 && currentSlide?.index !== teacherIndex;

  useEffect(() => {
    if (!snapshot || !activePresentationId) return;
    const presentation = presentations.find(
      (item) => item.id === activePresentationId,
    );
    if (!presentation || presentation.loaded) return;
    let cancelled = false;
    setLoadingPresentation(true);
    api
      .get<ClassroomPresentation>(
        `/api/accounts/${account}/lessons/${lesson}/classroom/presentations/${encodeURIComponent(activePresentationId)}`,
      )
      .then((data) => {
        if (cancelled) return;
        setExtraPresentations((current) => ({
          ...current,
          [data.id]: { ...data, active: false },
        }));
        if (data.slides.length > 0) setViewIndex(data.slides[0].index);
      })
      .catch((err) => {
        if (cancelled) return;
        toast(errorMessage(err, "加载课件失败"), "error");
      })
      .finally(() => {
        if (!cancelled) setLoadingPresentation(false);
      });
    return () => {
      cancelled = true;
    };
  }, [account, activePresentationId, lesson, presentations, snapshot, toast]);

  useEffect(() => {
    if (!activePresentationId) return;
    if (
      activePresentationId === snapshot?.presentation_id
      && followRef.current
      && (snapshot?.slide_index ?? 0) > 0
    ) {
      setViewIndex(snapshot?.slide_index ?? 1);
      return;
    }
    if (slides.length > 0 && !slides.some((slide) => slide.index === viewIndex)) {
      setViewIndex(slides[0].index);
    }
  }, [
    activePresentationId,
    slides,
    snapshot?.presentation_id,
    snapshot?.slide_index,
    viewIndex,
  ]);

  const goToSlide = useCallback((slide: ClassroomSlide) => {
    setFollowing(false);
    setViewIndex(slide.index);
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (
        event.target instanceof HTMLInputElement ||
        event.target instanceof HTMLTextAreaElement ||
        latePrompt ||
        dynamicPrompt ||
        previewImage
      ) {
        return;
      }
      if (event.key === "ArrowLeft") moveSlide(-1);
      if (event.key === "ArrowRight") moveSlide(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [currentSlide?.index, dynamicPrompt, latePrompt, previewImage, slides.length]);

  const problemMap = useMemo(() => {
    const map = new Map<string, ClassroomProblem>();
    for (const problem of snapshot?.preview_problems ?? []) {
      map.set(problem.problemId, problem);
    }
    for (const problem of snapshot?.unlocked_problems ?? []) {
      map.set(problem.problemId, problem);
    }
    return map;
  }, [snapshot?.preview_problems, snapshot?.unlocked_problems]);

  const allProblems = useMemo(() => {
    return Array.from(problemMap.values()).sort((left, right) => {
      const leftPage = left.slide_index ?? Number.MAX_SAFE_INTEGER;
      const rightPage = right.slide_index ?? Number.MAX_SAFE_INTEGER;
      if (leftPage !== rightPage) return leftPage - rightPage;
      return left.problemId.localeCompare(right.problemId);
    });
  }, [problemMap]);

  const publishedProblems = useMemo(
    () => allProblems.filter((problem) => problem.published !== false),
    [allProblems],
  );

  useEffect(() => {
    if (!allProblems.some((problem) => problem.deadline_ms && problem.deadline_ms > Date.now())) {
      return;
    }
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [allProblems]);

  const previewProblems = useMemo(
    () => allProblems.filter((problem) => problem.published === false),
    [allProblems],
  );

  const focusedProblem = focusedProblemId ? problemMap.get(focusedProblemId) ?? null : null;
  const lastActiveProblem = lastActiveProblemId
    ? problemMap.get(lastActiveProblemId) ?? null
    : null;
  const active = focusedProblem ?? snapshot?.active_problem ?? lastActiveProblem;
  const currentPresentation = presentations.find(
    (presentation) => presentation.id === snapshot?.presentation_id,
  ) ?? activePresentation;
  const answerPresentation = active?.presentation_id
    ? presentations.find((presentation) => presentation.id === active.presentation_id) ?? null
    : currentPresentation;
  const answerSlide = active?.slide_index
    ? answerPresentation?.slides.find((slide) => slide.index === active.slide_index) ?? null
    : null;
  const activeSubmitted = active
    ? localSubmitted[active.problemId] ?? active.submitted ?? null
    : null;
  const activeDraft = active ? drafts[active.problemId] : undefined;
  const remainingMs = active?.deadline_ms
    ? Math.max(0, active.deadline_ms - (now + serverOffsetRef.current))
    : null;
  const isLate = remainingMs !== null && remainingMs <= 0;
  const canAnswer =
    Boolean(active) &&
    active?.published !== false &&
    [1, 2, 3, 4, 5].includes(active?.problemType ?? 0);
  const orderedOptions = useMemo(
    () => orderOptionsByPosition(active?.options ?? []),
    [active?.options],
  );
  const twoColumnOptions = useMemo(
    () => isTwoColumnLayout(active?.options ?? []),
    [active?.options],
  );
  const optionsReordered = useMemo(
    () =>
      active?.options != null
      && orderedOptions.length === active.options.length
      && orderedOptions.some((option, index) => option.key !== active.options[index]?.key),
    [active?.options, orderedOptions],
  );
  const selectedAnswerSummary = useMemo(() => {
    if (!active || ![1, 2, 3].includes(active.problemType)) return "";
    return orderedOptions
      .filter((option) => answer.includes(option.key))
      .map((option) => `${option.key}. ${optionText(option)}`)
      .join("；");
  }, [active, answer, orderedOptions]);
  const formLocked =
    !canAnswer || busy || Boolean(snapshot?.lesson_finished) || Boolean(activeSubmitted);
  // 同一道题只允许提交一次：提交成功后隐藏所有修改/再次提交入口。
  const showSubmit = canAnswer && !activeSubmitted;

  useEffect(() => {
    if (focusedProblemId && !problemMap.has(focusedProblemId)) {
      setFocusedProblemId(null);
    }
  }, [focusedProblemId, problemMap]);

  useEffect(() => {
    const currentId = snapshot?.active_problem?.problemId;
    if (!currentId) return;
    const previous = lastActiveProblemRef.current;
    if (!focusedProblemId && previous && previous !== currentId && draftsRef.current[previous]) {
      setFocusedProblemId(previous);
    }
    lastActiveProblemRef.current = currentId;
    setLastActiveProblemId(currentId);
  }, [focusedProblemId, snapshot?.active_problem?.problemId]);

  useEffect(() => {
    if (!active) {
      activeProblemIdRef.current = null;
      setAnswer([]);
      setTextAnswer("");
      return;
    }
    if (activeProblemIdRef.current === active.problemId) return;
    activeProblemIdRef.current = active.problemId;
    const submittedAnswer = answerFromAttempt(active, localSubmitted[active.problemId]);
    // 已提交的题目以服务端答案为准，不再恢复本地草稿，避免展示成可修改状态。
    const draft = submittedAnswer ? undefined : draftsRef.current[active.problemId];
    if (draft) {
      setAnswer(draft.choice);
      setTextAnswer(draft.text);
      logTrace("draft_restore", {
        problem_id: active.problemId,
        problem_type: active.problemType,
        choice_count: draft.choice.length,
        text_len: draft.text.length,
      });
    } else {
      if (Array.isArray(submittedAnswer)) {
        setAnswer(submittedAnswer);
        setTextAnswer("");
      } else if (typeof submittedAnswer === "string" && active.problemType === 5) {
        setAnswer([]);
        setTextAnswer(submittedAnswer);
      } else if (active.problemType === 4) {
        setAnswer(Array(Math.max(1, active.blanks.length)).fill(""));
        setTextAnswer("");
      } else {
        setAnswer([]);
        setTextAnswer("");
      }
    }
  }, [active?.problemId]);

  useEffect(() => {
    if (!snapshot) return;
    const ids = new Set(publishedProblems.map((problem) => problem.problemId));
    if (!initializedRef.current) {
      initializedRef.current = true;
      knownPublishedRef.current = ids;
      return;
    }
    const newIds = [...ids].filter((id) => !knownPublishedRef.current.has(id));
    knownPublishedRef.current = ids;
    if (newIds.length === 0) return;
    const newest =
      snapshot.latest_problem_id && ids.has(snapshot.latest_problem_id)
        ? snapshot.latest_problem_id
        : newIds[newIds.length - 1];
    const newestProblem = problemMap.get(newest);
    const currentDraft = activeProblemIdRef.current
      ? draftsRef.current[activeProblemIdRef.current]
      : undefined;
    if (!currentDraft) setFocusedProblemId(newest);
    setNewProblemId(newest);
    logTrace("new_problem", {
      problem_id: newest,
      problem_type: newestProblem?.problemType,
      slide_index: newestProblem?.slide_index,
    });
    toast(`新题已发布：${typeLabel(newestProblem?.problemType ?? 0)}`, "info");
    playNewProblemAlert();
  }, [logTrace, publishedProblems, problemMap, snapshot, toast]);

  useEffect(() => {
    const base = snapshot?.course_name || queryCourse || "课堂";
    document.title = newProblemId && newProblemId !== active?.problemId
      ? `新题 · ${base}`
      : `${base} · 课堂`;
    return () => {
      document.title = "RainClass";
    };
  }, [active?.problemId, newProblemId, queryCourse, snapshot?.course_name]);

  useEffect(() => {
    const dirty = Object.keys(drafts).length > 0;
    if (!dirty) return;
    const onBeforeUnload = (event: BeforeUnloadEvent) => {
      logTrace("beforeunload_guard", { drafts: Object.keys(drafts).length });
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [drafts, logTrace]);

  useEffect(() => {
    const adjacent = [currentIndex - 1, currentIndex + 1, currentIndex + 2];
    for (const index of adjacent) {
      const slide = slides[index];
      if (!slide) continue;
      const image = new Image();
      image.src = slide.image_url;
    }
  }, [currentIndex, slides]);

  useEffect(() => {
    if (!answerSlide) return;
    const image = new Image();
    image.src = answerSlide.image_url;
  }, [answerSlide?.image_url]);

  useEffect(() => {
    const presentationId = active?.presentation_id;
    if (!presentationId || !snapshot || presentationId === snapshot.presentation_id) {
      return;
    }
    const presentation = presentations.find((item) => item.id === presentationId);
    if (!presentation || presentation.loaded) return;
    let cancelled = false;
    api
      .get<ClassroomPresentation>(
        `/api/accounts/${account}/lessons/${lesson}/classroom/presentations/${encodeURIComponent(presentationId)}`,
      )
      .then((data) => {
        if (cancelled) return;
        setExtraPresentations((current) => ({
          ...current,
          [data.id]: { ...data, active: false },
        }));
      })
      .catch(() => {
        // 题目所在课件加载失败时保留当前界面，用户仍可通过课件选择重试。
      });
    return () => {
      cancelled = true;
    };
  }, [account, active?.presentation_id, lesson, presentations, snapshot]);

  useEffect(() => {
    setImageError(false);
    setImageRetry(0);
  }, [currentSlide?.image_url]);

  useEffect(() => {
    const onFullscreen = () => setImageError(false);
    document.addEventListener("fullscreenchange", onFullscreen);
    return () => document.removeEventListener("fullscreenchange", onFullscreen);
  }, []);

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

  function followTeacher() {
    setFollowing(true);
    if (snapshot?.presentation_id) {
      setActivePresentationId(snapshot.presentation_id);
    }
    if (snapshot?.slide_index) setViewIndex(snapshot.slide_index);
  }

  function selectPresentation(presentationId: string) {
    setActivePresentationId(presentationId);
    const presentation = presentations.find((item) => item.id === presentationId);
    const isCurrent = presentationId === snapshot?.presentation_id;
    setFollowing(isCurrent);
    if (isCurrent && snapshot?.slide_index) {
      setViewIndex(snapshot.slide_index);
      return;
    }
    if (presentation?.slides.length) {
      setViewIndex(presentation.slides[0].index);
    }
  }

  function jumpToPage() {
    const page = Number(pageJump);
    if (!Number.isFinite(page) || page < 1 || page > slides.length) {
      toast(`请输入 1–${slides.length} 之间的页码`, "info");
      return;
    }
    goToSlide(slides[page - 1]);
    setPageJump("");
  }

  function persistDraft(patch: Partial<ProblemDraft>) {
    if (!active) return;
    const next = saveDraft(account, lesson, active.problemId, patch);
    draftsRef.current = next;
    setDrafts(next);
  }

  function updateChoice(next: string[]) {
    setAnswer(next);
    persistDraft({ choice: next, text: textAnswer });
  }

  function updateText(value: string) {
    setTextAnswer(value);
    persistDraft({ choice: answer, text: value });
  }

  function clearActiveDraft() {
    if (!active) return;
    const next = removeDraft(account, lesson, active.problemId);
    draftsRef.current = next;
    setDrafts(next);
    logTrace("draft_clear", { problem_id: active.problemId });
    if (activeSubmitted) {
      const submittedAnswer = answerFromAttempt(active, localSubmitted[active.problemId]);
      if (Array.isArray(submittedAnswer)) {
        setAnswer(submittedAnswer);
        setTextAnswer("");
      } else if (typeof submittedAnswer === "string" && active.problemType === 5) {
        setAnswer([]);
        setTextAnswer(submittedAnswer);
      } else {
        setAnswer(active.problemType === 4 ? Array(Math.max(1, active.blanks.length)).fill("") : []);
        setTextAnswer("");
      }
    } else {
      setAnswer(active.problemType === 4 ? Array(Math.max(1, active.blanks.length)).fill("") : []);
      setTextAnswer("");
    }
  }

  function selectProblem(problem: ClassroomProblem) {
    logTrace("problem_select", {
      problem_id: problem.problemId,
      problem_type: problem.problemType,
      published: problem.published !== false,
      submitted: Boolean(problem.submitted),
    });
    setFocusedProblemId(problem.problemId);
    setNewProblemId(null);
    setViewMode("answer");
  }

  function readyAnswer(): string | string[] | null {
    if (!active) return null;
    if (active.problemType === 5) return textAnswer.trim();
    if (active.problemType === 4) return answer.map((item) => item);
    if ([1, 2, 3].includes(active.problemType)) return answer;
    return null;
  }

  function buildPendingSubmission(): PendingSubmission | null {
    if (!active || !canAnswer) return null;
    const result = readyAnswer();
    if (
      result === null ||
      (typeof result === "string" && !result) ||
      (Array.isArray(result) && (!result.length || result.every((item) => !item.trim())))
    ) {
      toast("请先填写或选择答案", "info");
      return null;
    }
    return {
      problemId: active.problemId,
      problemType: active.problemType,
      result,
      late: isLate,
    };
  }

  async function doSubmit(pending: PendingSubmission) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setLatePrompt(false);
    logTrace("submit_start", {
      problem_id: pending.problemId,
      problem_type: pending.problemType,
      late: pending.late,
      result_type: Array.isArray(pending.result) ? "array" : "string",
      result_len: Array.isArray(pending.result)
        ? pending.result.length
        : pending.result.length,
    });
    try {
      const response = await api.post<{ message: string; late: boolean }>(
        `/api/accounts/${account}/lessons/${lesson}/classroom/answers`,
        {
          problem_id: pending.problemId,
          problem_type: pending.problemType,
          result: pending.result,
        },
      );
      const nowIso = new Date().toISOString();
      setLocalSubmitted((current) => ({
        ...current,
        [pending.problemId]: {
          late: response.late,
          success: true,
          at: nowIso,
          attempt: (current[pending.problemId]?.attempt ?? 0) + 1,
          answer: pending.result,
          message: response.message,
        },
      }));
      const nextDrafts = removeDraft(account, lesson, pending.problemId);
      draftsRef.current = nextDrafts;
      setDrafts(nextDrafts);
      setPendingSubmission(null);
      logTrace("submit_success", {
        problem_id: pending.problemId,
        late: response.late,
        message: response.message,
      });
      toast(response.message, response.late ? "info" : "success");
      await fetchState();
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "CLASSROOM_SESSION_EXPIRED") {
          toast("课堂凭证已失效，正在重新进入…", "info");
          await join(source as 21 | 46, true, true);
        } else if (err.code === "PROBLEM_CHANGED") {
          toast("题目已变化，已刷新课堂状态", "info");
          await fetchState();
        } else {
          logTrace("submit_error", {
            problem_id: pending.problemId,
            code: err.code,
            status: err.status,
            message: err.message,
          });
          toast(err.message, "error");
          await fetchState();
        }
      } else {
        logTrace("submit_error", { problem_id: pending.problemId, message: "network" });
        toast("提交失败，请稍后重试", "error");
      }
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }

  function requestSubmit() {
    if (activeSubmitted) {
      toast("这道题已经提交过，不能修改答案", "info");
      return;
    }
    const pending = buildPendingSubmission();
    if (!pending) return;
    setPendingSubmission(pending);
    if (pending.late) {
      logTrace("late_prompt", { problem_id: pending.problemId });
      setLatePrompt(true);
      return;
    }
    void doSubmit(pending);
  }

  function confirmLate() {
    if (!pendingSubmission) return;
    void doSubmit(pendingSubmission);
  }

  async function refreshPpt() {
    setRefreshingPpt(true);
    try {
      if (viewingOtherPresentation && activePresentationId) {
        const data = await api.get<ClassroomPresentation>(
          `/api/accounts/${account}/lessons/${lesson}/classroom/presentations/${encodeURIComponent(activePresentationId)}`,
        );
        setExtraPresentations((current) => ({
          ...current,
          [data.id]: { ...data, active: false },
        }));
        toast("课件已重新加载", "success");
        return;
      }
      const data = await api.post<ClassroomSnapshot>(refreshUrl);
      applySnapshot(data);
      logTrace("ppt_refresh", { error: Boolean(data.error), slides: data.slides.length });
      toast(data.error ? "课件重载失败，请查看提示" : "课件已重新加载", data.error ? "error" : "success");
    } catch (err) {
      toast(errorMessage(err, "课件重新加载失败"), "error");
    } finally {
      setRefreshingPpt(false);
    }
  }

  async function handleExport() {
    setExporting(true);
    try {
      const url = activePresentationId
        ? `${pdfUrl}?p=${encodeURIComponent(activePresentationId)}`
        : pdfUrl;
      const response = await fetch(url, { credentials: "include" });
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
      const downloadUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = downloadUrl;
      const exportName = activePresentation?.title
        ? `${snapshot?.course_name || "课堂"}-${activePresentation.title}`
        : snapshot?.course_name || "课堂";
      link.download = `${exportName}.pdf`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(downloadUrl), 1000);
    } catch (err) {
      toast(err instanceof Error ? err.message : "导出 PDF 失败", "error");
    } finally {
      setExporting(false);
    }
  }

  async function toggleFullscreen() {
    if (document.fullscreenElement) {
      logTrace("fullscreen_exit", {});
      await document.exitFullscreen();
      return;
    }
    try {
      await stageRef.current?.requestFullscreen();
      logTrace("fullscreen_enter", {});
    } catch {
      toast("当前浏览器不支持全屏", "info");
    }
  }

  const proxyImage = useCallback(
    (url: string) =>
      url.startsWith("data:image/")
        ? url
        : `/api/accounts/${account}/lessons/${lesson}/classroom/image?url=${encodeURIComponent(url)}`,
    [account, lesson],
  );

  const statusLabel = snapshot?.lesson_finished
    ? "课堂已结束"
    : snapshot?.error
      ? "课堂异常"
      : snapshot?.connection === "reconnecting"
      ? "课堂重连中"
      : snapshot?.connection === "connecting"
        ? "课堂连接中"
        : connectionMode === "offline"
        ? "同步中断"
        : connectionMode === "sse"
          ? "实时同步"
          : connectionMode === "polling"
            ? "轮询同步"
            : "连接中";
  const statusTone = snapshot?.lesson_finished
    ? "danger"
    : snapshot?.error ||
        snapshot?.connection === "reconnecting" ||
        snapshot?.connection === "connecting" ||
        connectionMode === "offline"
      ? "warning"
      : "success";

  const courseName = snapshot?.course_name || queryCourse || "课堂";
  const classroomName = snapshot?.classroom_name || queryClassroom || "";
  const checkinLabel = !snapshot?.checkin
    ? "正在确认签到…"
    : !snapshot.checkin.request_ok
      ? "签到未成功"
      : snapshot.checkin.attend_status === true
        ? "已签到 · 考勤已计入"
        : snapshot.checkin.attend_status === false
          ? "已签到 · 待考勤确认（自动重试）"
          : "已签到 · 自动回读中";
  const checkinTone = !snapshot?.checkin
    ? "muted"
    : !snapshot.checkin.request_ok
      ? "danger"
      : snapshot.checkin.attend_status === true
        ? "success"
        : "warning";
  const stageStyle = {
    aspectRatio: `${snapshot?.width || 1280} / ${snapshot?.height || 720}`,
  } as CSSProperties;

  const renderProblemList = (problems: ClassroomProblem[], empty: string) => {
    if (problems.length === 0) return <p className="muted small problem-list-empty">{empty}</p>;
    return (
      <div className="problem-inbox-list">
        {problems.map((problem) => {
          const status = attemptStatus(problem, now, serverOffsetRef.current);
          const presentation = presentations.find(
            (item) => item.id === problem.presentation_id,
          );
          const sourceSlide = presentation?.slides.find(
            (slide) => slide.index === problem.slide_index,
          );
          return (
            <button
              key={problem.problemId}
              type="button"
              className={`problem-inbox-item${problem.problemId === active?.problemId ? " active" : ""}${problem.published === false ? " preview" : ""}`}
              onClick={() => selectProblem(problem)}
            >
              <span className="problem-inbox-main">
                <span className="problem-inbox-title">
                  {typeLabel(problem.problemType)}
                  {problem.slide_index ? ` · 第 ${problem.slide_index} 页` : ""}
                </span>
                <span className="problem-inbox-body">
                  {problem.body.replace(/<[^>]+>/g, " ").slice(0, 52)
                    || (sourceSlide
                      ? `课件第 ${sourceSlide.index} 页 · 点击查看`
                      : "题干在课件中 · 点击查看")}
                </span>
              </span>
              <span className={`badge badge-${status.tone} problem-inbox-status`}>
                {status.label}
              </span>
            </button>
          );
        })}
      </div>
    );
  };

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
            <p className="muted">
              {classroomName || "雨课堂课堂"}
              {snapshot ? ` · ${publishedProblems.length} 道已发布题` : ""}
            </p>
          </div>
        </div>
        <div className="classroom-head-actions">
          <button
            className="btn btn-ghost btn-small"
            onClick={() => void fetchState()}
            disabled={joining}
          >
            <RefreshIcon size={15} />
            刷新状态
          </button>
          <button
            className="btn btn-ghost btn-small"
            onClick={() => void refreshPpt()}
            disabled={refreshingPpt || slides.length === 0}
            title="重新拉取当前课件"
          >
            <RefreshIcon size={15} />
            {refreshingPpt ? "重载中…" : "重载课件"}
          </button>
          <button
            className="btn btn-ghost btn-small"
            onClick={() => void handleExport()}
            disabled={exporting || slides.length === 0}
          >
            <DownloadIcon size={15} />
            {exporting ? "导出中…" : "导出 PDF"}
          </button>
        </div>
      </div>

      {snapshot ? (
        <div className="classroom-status-bar">
          <span
            className={`badge badge-${checkinTone} checkin-note`}
            title={snapshot.checkin?.error_message || ""}
          >
            {checkinLabel}
          </span>
          <span className={`badge badge-${statusTone}`}>{statusLabel}</span>
          <span className="muted small classroom-status-meta">
            {publishedProblems.length} 道已发布 · {slides.length} 页课件
            {viewingOtherPresentation ? " · 正在查看历史课件" : ""}
          </span>
        </div>
      ) : null}

      {snapshot?.error ? (
        <div className="alert alert-warning classroom-error">
          <span>{friendlyClassroomError(snapshot.error)}</span>
          <button className="btn btn-ghost btn-small" onClick={() => void join(source, true, true)}>
            重新进入
          </button>
        </div>
      ) : null}
      {error ? (
        <div className="alert alert-danger classroom-error">
          <span>{error}</span>
          <button className="btn btn-ghost btn-small" onClick={() => void join(source, false, true)}>
            重试
          </button>
        </div>
      ) : null}

      {loading && !snapshot ? (
        <div className="card empty-card">
          <span className="spinner" />
          <p className="muted">{joining ? "正在进入课堂并自动签到…" : "正在加载课堂…"}</p>
        </div>
      ) : !snapshot ? (
        <div className="card empty-card classroom-fatal">
          <h2>暂时无法进入课堂</h2>
          <p className="muted">{error || "课堂凭证尚未建立。"}</p>
          <div className="error-actions">
            <button className="btn btn-primary" onClick={() => void join(source, false, true)}>
              重新进入课堂
            </button>
            <Link className="btn btn-ghost" to="/">
              返回仪表盘
            </Link>
          </div>
        </div>
      ) : (
        <>
          <nav className="classroom-tabs" aria-label="课堂模块">
            <button
              type="button"
              className={`classroom-tab${viewMode === "slides" ? " active" : ""}`}
              onClick={() => setViewMode("slides")}
              aria-current={viewMode === "slides" ? "page" : undefined}
            >
              课件
              <span className="classroom-tab-count">{slides.length}</span>
            </button>
            <button
              type="button"
              className={`classroom-tab${viewMode === "answer" ? " active" : ""}`}
              onClick={() => setViewMode("answer")}
              aria-current={viewMode === "answer" ? "page" : undefined}
            >
              答题
              <span className="classroom-tab-count">{publishedProblems.length}</span>
              {newProblemId ? <span className="classroom-tab-dot" aria-label="有新题" /> : null}
              {active && remainingMs !== null ? (
                <span className={`classroom-tab-timer${isLate ? " late" : ""}`}>
                  {isLate ? "可补交" : formatCountdown(remainingMs)}
                </span>
              ) : null}
            </button>
          </nav>
          <div className={`classroom-grid${viewMode === "answer" ? " answer-mode" : ""}`}>
          <section className="card ppt-card">
            <div className="ppt-card-head">
              <div className="ppt-card-title">
                <h2>{activePresentation?.title || snapshot.presentation_title || "课堂 PPT"}</h2>
                <p className="muted small">
                  {loadingPresentation
                    ? "正在加载课件…"
                    : slides.length > 0
                      ? `第 ${currentSlide?.index ?? 0} 页 · 共 ${slides.length} 页`
                      : "等待 PPT 数据"}
                  {teacherIndex > 0 ? ` · 老师在第 ${teacherIndex} 页` : ""}
                </p>
              </div>
              <div className="ppt-head-actions">
                {presentations.length > 1 ? (
                  <select
                    className="input input-small ppt-select"
                    value={activePresentationId}
                    onChange={(event) => selectPresentation(event.target.value)}
                    aria-label="选择课件"
                  >
                    {presentations.map((presentation, index) => (
                      <option key={presentation.id} value={presentation.id}>
                        {presentation.active
                          ? "当前播放"
                          : `课件 ${index + 1}`}
                        {presentation.title ? ` · ${presentation.title}` : ""}
                      </option>
                    ))}
                  </select>
                ) : null}
                {notFollowing || viewingOtherPresentation ? (
                  <button className="btn btn-ghost btn-small" onClick={followTeacher}>
                    跟随课堂
                  </button>
                ) : null}
                <button
                  className="icon-btn"
                  onClick={() => void toggleFullscreen()}
                  title="全屏"
                  aria-label="全屏"
                >
                  <ExpandIcon size={18} />
                </button>
              </div>
            </div>

            <div
              className={`ppt-stage${zoom > 1 ? " zoomed" : ""}`}
              ref={stageRef}
              style={stageStyle}
              onTouchStart={(event) => {
                const touch = event.touches[0];
                (event.currentTarget as HTMLElement).dataset.touchX = String(touch.clientX);
                (event.currentTarget as HTMLElement).dataset.touchY = String(touch.clientY);
              }}
              onTouchEnd={(event) => {
                const element = event.currentTarget as HTMLElement;
                const startX = Number(element.dataset.touchX || 0);
                const startY = Number(element.dataset.touchY || 0);
                if (!startX && !startY) return;
                const touch = event.changedTouches[0];
                const dx = touch.clientX - startX;
                const dy = touch.clientY - startY;
                if (Math.abs(dx) > 55 && Math.abs(dx) > Math.abs(dy) * 1.4) {
                  moveSlide(dx < 0 ? 1 : -1);
                }
              }}
            >
              {currentSlide && !imageError ? (
                <img
                  key={`${currentSlide.image_url}-${imageRetry}`}
                  className="ppt-image"
                  src={currentSlide.image_url}
                  alt={`第 ${currentSlide.index} 页`}
                  onError={() => {
                    setImageError(true);
                    logTrace("ppt_image_error", {
                      slide_index: currentSlide.index,
                      retry: imageRetry,
                    });
                  }}
                  draggable={false}
                  style={
                    zoom > 1
                      ? {
                          width: `${zoom * 100}%`,
                          maxWidth: "none",
                          maxHeight: "none",
                        }
                      : undefined
                  }
                />
              ) : (
                <div className="ppt-placeholder">
                  <span className="spinner" />
                  <p>{imageError ? "PPT 图片加载失败" : "等待 PPT 加载…"}</p>
                  {imageError ? (
                    <button
                      className="btn btn-ghost btn-small"
                      onClick={() => {
                        setImageError(false);
                        setImageRetry((value) => value + 1);
                        logTrace("ppt_image_retry", {
                          slide_index: currentSlide?.index ?? null,
                        });
                      }}
                    >
                      重试本页
                    </button>
                  ) : null}
                </div>
              )}
              <div className="ppt-stage-tools" aria-label="课件缩放">
                <button
                  className="ppt-tool"
                  onClick={() => setZoom((value) => Math.max(1, Number((value - 0.25).toFixed(2))))}
                  disabled={zoom <= 1}
                  aria-label="缩小"
                >
                  <ZoomOutIcon size={17} />
                </button>
                <button
                  className="ppt-tool"
                  onClick={() => setZoom((value) => Math.min(2.5, Number((value + 0.25).toFixed(2))))}
                  disabled={zoom >= 2.5}
                  aria-label="放大"
                >
                  <ZoomInIcon size={17} />
                </button>
                {zoom > 1 ? (
                  <button className="ppt-tool" onClick={() => setZoom(1)} aria-label="重置缩放">
                    1×
                  </button>
                ) : null}
                <button
                  className="ppt-tool ppt-exit-fullscreen"
                  onClick={() => void toggleFullscreen()}
                  aria-label="退出全屏"
                >
                  ×
                </button>
              </div>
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

            <div className="ppt-toolbar">
              <div className="ppt-jump">
                <input
                  className="input input-small"
                  inputMode="numeric"
                  value={pageJump}
                  onChange={(event) => setPageJump(event.target.value.replace(/[^0-9]/g, ""))}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") jumpToPage();
                  }}
                  placeholder="页码"
                  aria-label="跳转到页码"
                />
                <button className="btn btn-ghost btn-small" onClick={jumpToPage} disabled={slides.length === 0}>
                  跳转
                </button>
              </div>
              <button
                className="btn btn-ghost btn-small"
                onClick={followTeacher}
                disabled={teacherIndex <= 0}
              >
                跟随老师
              </button>
            </div>

            <SlideThumbs slides={slides} currentIndex={currentIndex} onSelect={goToSlide} />
          </section>

          <aside className="card problem-card answer-module">
            <div className="problem-card-head">
              <div>
                <h2>答题</h2>
                <p className="muted small">
                  {active
                    ? `${typeLabel(active.problemType)}${
                        active.score > 0 ? ` · ${active.score} 分` : ""
                      }${active.published === false ? " · 仅预览" : ""}`
                    : "等待老师发布"}
                </p>
              </div>
              <div className="problem-head-actions">
                {focusedProblemId && snapshot?.active_problem && focusedProblemId !== snapshot.active_problem.problemId ? (
                  <button
                    className="btn btn-ghost btn-small"
                    onClick={() => setFocusedProblemId(null)}
                  >
                    回到当前题
                  </button>
                ) : null}
                <button
                  className="btn btn-ghost btn-small"
                  onClick={() => {
                    setViewMode("slides");
                    if (answerSlide) {
                      setFollowing(false);
                      if (active?.presentation_id) {
                        setActivePresentationId(active.presentation_id);
                      }
                      setViewIndex(answerSlide.index);
                    }
                  }}
                >
                  查看课件
                </button>
                {active && remainingMs !== null ? (
                  <span className={`countdown${isLate ? " late" : ""}`}>
                    <TimerIcon size={15} />
                    {isLate ? "已超时" : formatCountdown(remainingMs)}
                  </span>
                ) : null}
              </div>
            </div>

            {newProblemId && newProblemId !== active?.problemId ? (
              <button
                className="new-problem-banner"
                onClick={() => {
                  const problem = problemMap.get(newProblemId);
                  if (problem) selectProblem(problem);
                }}
              >
                有新题发布，点击查看
              </button>
            ) : null}

            <div className="problem-inbox">
              <button
                className="problem-inbox-toggle"
                onClick={() => setInboxOpen((value) => !value)}
                aria-expanded={inboxOpen}
              >
                <span>题目列表 · {allProblems.length}</span>
                <span className="muted small">
                  {publishedProblems.length} 已发布
                  {previewProblems.length > 0 ? ` · ${previewProblems.length} 未发布` : ""}
                </span>
                <ChevronRightIcon
                  size={15}
                  className={inboxOpen ? "problem-inbox-chevron open" : "problem-inbox-chevron"}
                />
              </button>
              {inboxOpen ? (
                <div className="problem-inbox-scroll">
                  {renderProblemList(publishedProblems, "还没有已发布的题目。")}
                  {previewProblems.length > 0 ? (
                    <div className="problem-preview-section">
                      <div className="problem-preview-head">
                        <span>课件题目预览</span>
                        <span className="badge badge-muted">未发布</span>
                      </div>
                      <p className="muted small">
                        这些题附在课件里，老师尚未发布；可以提前看题，发布后才能作答。
                      </p>
                      {renderProblemList(previewProblems, "")}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>

            {!active ? (
              <div className="problem-empty">
                <p className="muted">老师发布题目后，这里会出现答题面板。</p>
              </div>
            ) : (
              <div className="problem-content">
                <div className="problem-status-row">
                  {activeSubmitted ? (
                    <span className={`badge ${activeSubmitted.late ? "badge-warning" : "badge-success"}`}>
                      {activeSubmitted.late ? "已补交" : "已提交"}
                    </span>
                  ) : active.published === false ? (
                    <span className="badge badge-muted">未发布 · 预览</span>
                  ) : (
                    <span className="badge badge-info">待作答</span>
                  )}
                  {activeDraft ? (
                    <span className="draft-indicator">
                      草稿已保存
                      {new Date(activeDraft.updatedAt).toLocaleTimeString("zh-CN", {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </span>
                  ) : null}
                </div>
                {activeSubmitted ? (
                  <p className="muted small problem-submit-meta">
                    {new Date(activeSubmitted.at).toLocaleString("zh-CN")}
                    {activeSubmitted.attempt
                      ? ` · 第 ${activeSubmitted.attempt} 次提交`
                      : ""}
                  </p>
                ) : null}

                {active.last_attempt && !active.last_attempt.success && !activeSubmitted ? (
                  <div className="alert alert-warning problem-attempt-error">
                    上次提交失败：{active.last_attempt.message || "上游未接受答案"}
                  </div>
                ) : null}
                {active.last_attempt && !active.last_attempt.success && activeSubmitted ? (
                  <p className="muted small">上次重试失败，已保留之前成功的提交。</p>
                ) : null}
                {active.published === false ? (
                  <div className="alert alert-info problem-preview-note">
                    本题尚未发布，当前只能预览，不能提交。老师发布后会出现在“已发布”列表并自动解锁作答。
                  </div>
                ) : null}

                {active.body ? (
                  <RichText
                    html={active.body}
                    className="problem-body"
                    imageProxy={proxyImage}
                    onImageClick={setPreviewImage}
                  />
                ) : null}

                {answerSlide ? (
                  <figure
                    className={`answer-slide${active.body ? " compact" : ""}${active.body ? "" : " lead"}`}
                  >
                    <div className="answer-slide-image">
                      <img
                        src={answerSlide.image_url}
                        alt={`第 ${answerSlide.index} 页课件`}
                        loading="eager"
                        decoding="async"
                      />
                      {answerPresentation
                        ? orderedOptions
                            .filter(
                              (option) =>
                                Number.isFinite(option.left)
                                && Number.isFinite(option.top),
                            )
                            .map((option) => (
                              <span
                                key={`marker-${option.key}`}
                                className="answer-option-key"
                                style={{
                                  left: `${Math.max(
                                    0,
                                    (Number(option.left) / (answerPresentation.width || 1)) * 100 - 2.4,
                                  )}%`,
                                  top: `${(Number(option.top) / (answerPresentation.height || 1)) * 100}%`,
                                }}
                              >
                                {option.key}
                              </span>
                            ))
                        : null}
                    </div>
                    <figcaption>
                      <span>题目所在课件 · 第 {answerSlide.index} 页</span>
                      <button
                        type="button"
                        className="btn btn-ghost btn-small"
                        onClick={() => {
                          setViewMode("slides");
                          setFollowing(false);
                          if (active.presentation_id) {
                            setActivePresentationId(active.presentation_id);
                          }
                          setViewIndex(answerSlide.index);
                        }}
                      >
                        去课件看这一页
                      </button>
                    </figcaption>
                  </figure>
                ) : null}

                {active.images && active.images.length > 0 ? (
                  <div className="problem-images">
                    {active.images.map((image) => (
                      <button
                        key={image}
                        type="button"
                        className="problem-image"
                        onClick={() => setPreviewImage(image)}
                        title="查看原图"
                      >
                        <img src={proxyImage(image)} alt="题目配图" loading="lazy" />
                      </button>
                    ))}
                  </div>
                ) : null}

                {[1, 2, 3].includes(active.problemType) ? (
                  <>
                    <div className={`problem-options${twoColumnOptions ? " options-grid" : ""}`}>
                      {orderedOptions.map((option) => {
                      const selected = answer.includes(option.key);
                      return (
                        <button
                          key={option.key}
                          type="button"
                          className={`problem-option${selected ? " selected" : ""}`}
                          onClick={() => updateChoice(
                            active.problemType === 2
                              ? selected
                                ? answer.filter((item) => item !== option.key)
                                : [...answer, option.key]
                              : [option.key],
                          )}
                          disabled={formLocked}
                        >
                          <span className={`option-marker${active.problemType === 2 ? " square" : ""}`}>
                            {selected ? "✓" : option.key}
                          </span>
                          <RichText html={option.value} inline className="option-value" />
                          {option.image ? (
                            <img className="option-image" src={proxyImage(option.image)} alt="" />
                          ) : null}
                        </button>
                        );
                      })}
                    </div>
                    {optionsReordered ? (
                      <p className="muted small options-order-note">
                        选项已按课件中的实际位置排列，请以课件字母为准。
                      </p>
                    ) : null}
                  </>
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
                            persistDraft({ choice: next, text: textAnswer });
                          }}
                          placeholder={`请输入第 ${blank.num} 空的答案`}
                          disabled={formLocked}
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
                      onChange={(event) => updateText(event.target.value)}
                      placeholder="请输入答案"
                      rows={6}
                      disabled={formLocked}
                    />
                  </label>
                ) : null}

                {active.problemType > 5 || active.problemType < 1 ? (
                  <div className="alert alert-warning">
                    当前题型（{active.problemType}）暂不支持在网页端作答，请到雨课堂官方客户端完成。
                  </div>
                ) : null}

                {isLate && active.published !== false ? (
                  <div className="alert alert-warning problem-late">
                    倒计时已结束，可在课堂结束前继续提交；提交将通过补交接口发送。
                  </div>
                ) : remainingMs === null && active.published !== false ? (
                  <p className="muted small">本题未设置倒计时。</p>
                ) : null}

                {selectedAnswerSummary ? (
                  <p className="selected-answer-summary">已选：{selectedAnswerSummary}</p>
                ) : null}

                {activeSubmitted ? (
                  <p className="muted small problem-locked-note">本题答案已提交，不能修改。</p>
                ) : null}

                {showSubmit ? (
                  <button
                    className={`btn btn-primary btn-block${isLate ? " late-submit" : ""}`}
                    onClick={requestSubmit}
                    disabled={formLocked || !showSubmit}
                  >
                    {busy ? <span className="spinner small" /> : null}
                    {busy ? "提交中…" : isLate ? "超时补交" : "提交答案"}
                  </button>
                ) : null}
                {activeDraft ? (
                  <button className="btn btn-ghost btn-block btn-small" onClick={clearActiveDraft}>
                    清除本题草稿
                  </button>
                ) : null}
              </div>
            )}
          </aside>
          </div>
        </>
      )}

      {snapshot && allProblems.length > 0 && viewMode === "slides" ? (
        <div className="mobile-question-bar">
          <button className="mobile-question-main" onClick={() => setViewMode("answer")}>
            <span className="mobile-question-label">
              {active ? typeLabel(active.problemType) : "课堂题目"}
            </span>
            <span className="mobile-question-title">
              {active
                ? active.body.replace(/<[^>]+>/g, " ").slice(0, 34) || "题目在课件第 " + (active.slide_index ?? "?") + " 页"
                : `${allProblems.length} 道题`}
            </span>
          </button>
          {active && remainingMs !== null ? (
            <span className={`countdown${isLate ? " late" : ""}`}>
              <TimerIcon size={15} />
              {isLate ? "已超时" : formatCountdown(remainingMs)}
            </span>
          ) : null}
          <button className="btn btn-primary btn-small" onClick={() => setViewMode("answer")}>
            {active?.published === false ? "预览" : activeSubmitted ? "查看" : "答题"}
          </button>
        </div>
      ) : null}

      {snapshot && viewMode === "slides" && snapshot.timeline.length > 0 ? (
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
                    if (event.problemId) {
                      const problem = problemMap.get(event.problemId);
                      if (problem) selectProblem(problem);
                    }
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

      {previewImage ? (
        <div className="image-lightbox" onClick={() => setPreviewImage(null)}>
          <button
            className="image-lightbox-close"
            onClick={() => setPreviewImage(null)}
            aria-label="关闭原图"
          >
            ×
          </button>
          <img src={proxyImage(previewImage)} alt="题目原图" onClick={(event) => event.stopPropagation()} />
        </div>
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
                void join(46, true, true);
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
        onClose={() => {
          setLatePrompt(false);
          setPendingSubmission(null);
        }}
        footer={
          <>
            <button
              className="btn btn-ghost"
              onClick={() => {
                setLatePrompt(false);
                setPendingSubmission(null);
              }}
            >
              取消
            </button>
            <button className="btn btn-primary" onClick={confirmLate} disabled={busy}>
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
