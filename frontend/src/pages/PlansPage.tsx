import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { PlanInfo, PlansResponse } from "../types";
import { BookIcon, CalendarIcon, RefreshIcon } from "../components/Icons";
import { useToast } from "../components/Toast";
import { formatDateTime } from "../lib/format";

const PLAN_NOTES = [
  "每次执行只处理当时仍处于“进行中”的课堂；已经签到成功的课程会跳过。",
  "多个账号之间会自动随机等待数秒，逐个处理，避免同一时间集中请求。",
  "签到成功后会自动回读考勤；若考勤尚未计入，后台会继续重试一段时间，无需手动点击回读。",
  "如果执行时账号登录态失效，会在结果中标记失败，并发送通知提醒重新扫码。",
  "执行结果会显示在本页，同时写入站内通知；开启推送后会同步发送系统通知。",
];

const RUN_STATUS: Record<string, { label: string; tone: string }> = {
  success: { label: "执行成功", tone: "success" },
  partial: { label: "部分失败", tone: "warning" },
  failed: { label: "执行失败", tone: "danger" },
  empty: { label: "未发现课堂", tone: "muted" },
  running: { label: "执行中", tone: "info" },
};

export function PlansPage() {
  const toast = useToast();
  const [plans, setPlans] = useState<PlanInfo[]>([]);
  const [timezone, setTimezone] = useState("UTC+8");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.get<PlansResponse>("/api/plans");
      setPlans(data.plans);
      setTimezone(data.timezone);
      setError("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载计划失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function toggle(plan: PlanInfo) {
    setBusy(plan.key);
    try {
      const updated = await api.put<PlanInfo>(`/api/plans/${plan.key}`, {
        enabled: !plan.enabled,
      });
      setPlans((current) =>
        current.map((item) => (item.key === updated.key ? updated : item)),
      );
      toast(
        updated.enabled ? `已加入「${updated.label}」` : `已退出「${updated.label}」`,
        "success",
      );
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "操作失败，请重试", "error");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="stack-lg">
      <section className="page-head">
        <div>
          <p className="eyebrow">Plans</p>
          <h1>巡课计划</h1>
          <p className="muted">
            加入后，系统会在每天固定时间检查你所有账号的进行中课堂，并自动签到尚未签到的课程。
          </p>
        </div>
        <button className="btn btn-ghost" onClick={() => void load()} disabled={loading}>
          <RefreshIcon size={16} />
          刷新
        </button>
      </section>

      <div className="alert alert-info plan-intro">
        <CalendarIcon size={18} />
        <span>
          计划按北京时间（{timezone}）执行。只检查你已绑定的雨课堂账号，不会操作其他用户。多账号会按随机间隔依次处理，降低集中请求触发风控的风险。动态二维码、位置签到等特殊课堂无法自动完成，会通过通知提醒你手动处理。
        </span>
      </div>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      {loading ? (
        <div className="card empty-card">
          <span className="spinner" />
          <p className="muted">正在加载巡课计划…</p>
        </div>
      ) : (
        <div className="plan-grid">
          {plans.map((plan) => {
            const run = plan.last_run;
            const status = run ? RUN_STATUS[run.status] || { label: run.status, tone: "muted" } : null;
            return (
              <article className={`card plan-card${plan.enabled ? " active" : ""}`} key={plan.key}>
                <div className="plan-card-top">
                  <div className="plan-time">
                    <span>{plan.time}</span>
                    <small>北京时间</small>
                  </div>
                  <span className={`badge ${plan.enabled ? "badge-success" : "badge-muted"}`}>
                    {plan.enabled ? "已加入" : "未加入"}
                  </span>
                </div>

                <h2>{plan.label}</h2>
                <p className="muted plan-description">{plan.description}</p>

                <dl className="plan-meta">
                  <div>
                    <dt>检查范围</dt>
                    <dd>所有启用账号的进行中课堂</dd>
                  </div>
                  <div>
                    <dt>已签到课程</dt>
                    <dd>自动跳过，不重复提交</dd>
                  </div>
                  <div>
                    <dt>加入时间</dt>
                    <dd>{formatDateTime(plan.joined_at)}</dd>
                  </div>
                </dl>

                {run ? (
                  <div className="plan-run">
                    <div className="plan-run-head">
                      <span className="muted small">最近执行 · {run.run_date}</span>
                      {status ? (
                        <span className={`badge badge-${status.tone}`}>{status.label}</span>
                      ) : null}
                    </div>
                    <div className="plan-run-counts">
                      <span>成功 {run.checked}</span>
                      <span>跳过 {run.skipped}</span>
                      <span className={run.failed ? "plan-failed" : ""}>失败 {run.failed}</span>
                    </div>
                    {run.message ? <p className="plan-run-message">{run.message}</p> : null}
                  </div>
                ) : (
                  <p className="muted small plan-no-run">还没有执行记录。</p>
                )}

                <button
                  className={`btn btn-block ${plan.enabled ? "btn-danger-ghost" : "btn-primary"}`}
                  onClick={() => void toggle(plan)}
                  disabled={busy === plan.key}
                >
                  {busy === plan.key
                    ? "处理中…"
                    : plan.enabled
                      ? "退出计划"
                      : "加入计划"}
                </button>
              </article>
            );
          })}
        </div>
      )}

      <section className="plan-notes">
        <div className="plan-notes-head">
          <span className="plan-notes-icon" aria-hidden="true">
            <BookIcon size={18} />
          </span>
          <h2>执行说明</h2>
        </div>
        <ul className="plan-notes-list">
          {PLAN_NOTES.map((note, index) => (
            <li key={note}>
              <span className="plan-note-index" aria-hidden="true">
                {String(index + 1).padStart(2, "0")}
              </span>
              <p>{note}</p>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
