import { useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { api, setCsrfToken } from "./api";
import type { Me, SetupStatus } from "./types";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { syncPushSubscription } from "./lib/push";
import { Layout } from "./components/Layout";
import { ToastProvider } from "./components/Toast";
import { SetupPage } from "./pages/SetupPage";
import { LoginPage } from "./pages/LoginPage";
import { ClassroomPage } from "./pages/ClassroomPage";
import { DashboardPage } from "./pages/DashboardPage";
import { AccountsPage } from "./pages/AccountsPage";
import { HistoryPage } from "./pages/HistoryPage";
import { LogsPage } from "./pages/LogsPage";
import { PlansPage } from "./pages/PlansPage";
import { SettingsPage } from "./pages/SettingsPage";
import { UsersPage } from "./pages/UsersPage";

interface BootState {
  loading: boolean;
  initialized: boolean;
  me: Me | null;
}

function App() {
  const [boot, setBoot] = useState<BootState>({
    loading: true,
    initialized: false,
    me: null,
  });

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const status = await api.get<SetupStatus>("/api/setup/status");
        if (cancelled) return;
        if (!status.initialized) {
          setBoot({ loading: false, initialized: false, me: null });
          return;
        }
        try {
          const me = await api.get<Me>("/api/auth/me");
          if (cancelled) return;
          setCsrfToken(me.csrf_token);
          setBoot({ loading: false, initialized: true, me });
        } catch {
          if (!cancelled) setBoot({ loading: false, initialized: true, me: null });
        }
      } catch {
        if (!cancelled) setBoot({ loading: false, initialized: true, me: null });
      }
    }

    load();

    function onUnauthorized() {
      setCsrfToken("");
      setBoot((current) => ({ ...current, me: null }));
    }
    window.addEventListener("auth:unauthorized", onUnauthorized);
    return () => {
      cancelled = true;
      window.removeEventListener("auth:unauthorized", onUnauthorized);
    };
  }, []);

  useEffect(() => {
    if (!boot.me) return;
    void syncPushSubscription();

    let lastPointerAttempt = 0;
    const onMessage = (event: MessageEvent) => {
      if (event.data?.type === "push-subscription-change") {
        void syncPushSubscription(true);
      }
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") void syncPushSubscription();
    };
    const onPointer = () => {
      const now = Date.now();
      if (now - lastPointerAttempt < 60_000) return;
      lastPointerAttempt = now;
      // iOS 有时要求用户手势才能重建丢失的订阅；触摸后最多每分钟重试一次。
      void syncPushSubscription(true);
    };

    navigator.serviceWorker?.addEventListener("message", onMessage);
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("pageshow", onVisible);
    window.addEventListener("focus", onVisible);
    window.addEventListener("online", onVisible);
    window.addEventListener("pointerdown", onPointer);
    return () => {
      navigator.serviceWorker?.removeEventListener("message", onMessage);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("pageshow", onVisible);
      window.removeEventListener("focus", onVisible);
      window.removeEventListener("online", onVisible);
      window.removeEventListener("pointerdown", onPointer);
    };
  }, [boot.me]);

  function handleAuthed(me: Me) {
    setCsrfToken(me.csrf_token);
    setBoot({ loading: false, initialized: true, me });
  }

  function handleLogout() {
    setCsrfToken("");
    setBoot((current) => ({ ...current, me: null }));
  }

  async function refreshMe() {
    const me = await api.get<Me>("/api/auth/me");
    setCsrfToken(me.csrf_token);
    setBoot({ loading: false, initialized: true, me });
  }

  if (boot.loading) {
    return (
      <div className="boot-screen">
        <span className="spinner" />
        <p>正在启动 RainClass…</p>
      </div>
    );
  }

  if (!boot.initialized) {
    return (
      <ToastProvider>
        <SetupPage onDone={handleAuthed} />
      </ToastProvider>
    );
  }

  if (!boot.me) {
    return (
      <ToastProvider>
        <LoginPage onDone={handleAuthed} />
      </ToastProvider>
    );
  }

  return (
    <ToastProvider>
      <BrowserRouter>
        <ErrorBoundary>
          <Layout me={boot.me} onLogout={handleLogout}>
            <Routes>
              <Route path="/" element={<DashboardPage />} />
              <Route path="/plans" element={<PlansPage />} />
              <Route path="/classroom/:accountId/:lessonId" element={<ClassroomPage />} />
              <Route path="/accounts" element={<AccountsPage />} />
              <Route path="/history" element={<HistoryPage me={boot.me} />} />
              {boot.me.role === "admin" ? (
                <>
                  <Route
                    path="/users"
                    element={<UsersPage me={boot.me} onRefreshMe={refreshMe} />}
                  />
                  <Route path="/logs" element={<LogsPage />} />
                </>
              ) : null}
              <Route path="/settings" element={<SettingsPage me={boot.me} />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Layout>
        </ErrorBoundary>
      </BrowserRouter>
    </ToastProvider>
  );
}

export default App;
