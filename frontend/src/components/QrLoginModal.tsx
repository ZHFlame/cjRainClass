import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { QrSession, QrStatus } from "../types";
import { Modal } from "./Modal";
import { RefreshIcon } from "./Icons";
import { useToast } from "./Toast";

interface QrLoginModalProps {
  open: boolean;
  onClose: () => void;
  onSuccess: () => void;
}

type Stage = "loading" | "pending" | "success" | "expired" | "failed" | "error";

export function QrLoginModal({ open, onClose, onSuccess }: QrLoginModalProps) {
  const toast = useToast();
  const [stage, setStage] = useState<Stage>("loading");
  const [imageUrl, setImageUrl] = useState("");
  const [error, setError] = useState("");
  const [remaining, setRemaining] = useState(0);
  const [expiresAt, setExpiresAt] = useState(0);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (!open) return;
    let stopped = false;
    let timer: number | undefined;

    setStage("loading");
    setError("");
    setImageUrl("");
    setRemaining(0);

    async function poll(loginId: string) {
      if (stopped) return;
      try {
        const status = await api.get<QrStatus>(`/api/accounts/qr/${loginId}`);
        if (stopped) return;

        if (status.status === "success") {
          setStage("success");
          toast("账号添加成功", "success");
          onSuccess();
          window.setTimeout(() => {
            if (!stopped) onClose();
          }, 900);
          return;
        }
        if (status.status === "expired" || status.status === "failed") {
          setStage(status.status);
          setError(status.error || "二维码已失效，请刷新");
          return;
        }
        timer = window.setTimeout(() => poll(loginId), 1500);
      } catch (err) {
        if (stopped) return;
        setStage("error");
        setError(err instanceof ApiError ? err.message : "查询扫码状态失败");
      }
    }

    async function start() {
      try {
        const session = await api.post<QrSession>("/api/accounts/qr");
        if (stopped) return;
        setImageUrl(`${session.image_url}?t=${Date.now()}`);
        setExpiresAt(new Date(session.expires_at).getTime());
        setStage("pending");
        poll(session.login_id);
      } catch (err) {
        if (stopped) return;
        setStage("error");
        setError(err instanceof ApiError ? err.message : "获取登录二维码失败");
      }
    }

    start();

    return () => {
      stopped = true;
      if (timer) window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, retry]);

  useEffect(() => {
    if (stage !== "pending" || !expiresAt) return;
    const tick = () => {
      setRemaining(Math.max(0, Math.ceil((expiresAt - Date.now()) / 1000)));
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [stage, expiresAt]);

  const busy = stage === "loading" || stage === "pending";

  return (
    <Modal open={open} title="扫码添加雨课堂账号" onClose={onClose} width={420}>
      <div className="qr-panel">
        {busy ? (
          <div className="qr-frame qr-placeholder">
            {stage === "loading" ? (
              <>
                <span className="spinner" />
                <p>正在获取二维码…</p>
              </>
            ) : (
              <>
                <img className="qr-image" src={imageUrl} alt="雨课堂登录二维码" />
                <p className="qr-hint">
                  请用微信扫码授权登录
                  {remaining > 0 ? ` · ${remaining}s 后过期` : ""}
                </p>
              </>
            )}
          </div>
        ) : null}

        {stage === "success" ? (
          <div className="qr-frame qr-result success">
            <span className="result-icon">✓</span>
            <p>账号已保存，正在刷新列表…</p>
          </div>
        ) : null}

        {stage === "expired" || stage === "failed" || stage === "error" ? (
          <div className="qr-frame qr-result">
            <span className="result-icon warning">!</span>
            <p>{error || "二维码已失效"}</p>
            <button className="btn btn-primary" onClick={() => setRetry((value) => value + 1)}>
              <RefreshIcon size={16} />
              刷新二维码
            </button>
          </div>
        ) : null}

        {busy ? (
          <p className="muted small">
            二维码由雨课堂服务端下发，本应用不会获取你的微信密码；登录成功后 Cookie 会加密保存。
          </p>
        ) : null}
      </div>
    </Modal>
  );
}
