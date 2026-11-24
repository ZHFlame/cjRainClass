import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { Account } from "../types";
import { AccountAvatar } from "../components/AccountAvatar";
import { useToast } from "../components/Toast";
import { QrLoginModal } from "../components/QrLoginModal";
import { PlusIcon, RefreshIcon, ShieldIcon, TrashIcon } from "../components/Icons";
import { formatDateTime } from "../lib/format";

function statusBadge(account: Account) {
  if (!account.authorized) return <span className="badge badge-danger">未授权</span>;
  if (account.status === "active") return <span className="badge badge-success">会话有效</span>;
  if (account.status === "expired") return <span className="badge badge-danger">需要重新登录</span>;
  return <span className="badge badge-muted">{account.status}</span>;
}

export function AccountsPage() {
  const toast = useToast();
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [qrOpen, setQrOpen] = useState(false);
  const [verifyingId, setVerifyingId] = useState<number | null>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  const loadAccounts = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.get<Account[]>("/api/accounts");
      setAccounts(list);
      setError("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载账号失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAccounts();
  }, [loadAccounts]);

  async function handleVerify(account: Account) {
    setVerifyingId(account.id);
    try {
      const updated = await api.post<Account>(`/api/accounts/${account.id}/verify`);
      setAccounts((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      toast("会话有效，账号信息已更新", "success");
    } catch (err) {
      if (err instanceof ApiError) {
        toast(err.message, "error");
        if (err.code === "YKT_SESSION_EXPIRED" || err.code === "COOKIE_INVALID") {
          setAccounts((current) =>
            current.map((item) =>
              item.id === account.id ? { ...item, status: "expired" } : item,
            ),
          );
        } else if (err.code === "YKT_ACCOUNT_UNAUTHORIZED") {
          await loadAccounts();
        }
      } else {
        toast("校验失败，请重试", "error");
      }
    } finally {
      setVerifyingId(null);
    }
  }

  async function handleDelete(account: Account) {
    if (!window.confirm(`确定删除账号「${account.name}」吗？删除后需要重新扫码添加。`)) return;
    setDeletingId(account.id);
    try {
      await api.del(`/api/accounts/${account.id}`);
      setAccounts((current) => current.filter((item) => item.id !== account.id));
      toast("账号已删除", "success");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "删除失败", "error");
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div className="stack-lg">
      <section className="page-head">
        <div>
          <p className="eyebrow">Accounts</p>
          <h1>雨课堂账号</h1>
          <p className="muted">
            扫码添加账号；Cookie 会加密保存在本机，不会返回给浏览器。雨课堂账号的学号必须与当前登录学号一致。
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setQrOpen(true)}>
          <PlusIcon size={17} />
          扫码添加
        </button>
      </section>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      {loading ? (
        <div className="card empty-card">
          <span className="spinner" />
          <p className="muted">正在加载账号…</p>
        </div>
      ) : accounts.length === 0 ? (
        <div className="card empty-card">
          <span className="empty-icon">
            <ShieldIcon size={26} />
          </span>
          <h2>还没有账号</h2>
          <p className="muted">用微信扫描二维码授权，添加你的第一个雨课堂账号。</p>
          <button className="btn btn-primary" onClick={() => setQrOpen(true)}>
            <PlusIcon size={17} />
            扫码添加
          </button>
        </div>
      ) : (
        <div className="accounts-grid">
          {accounts.map((account) => (
            <article className="card account-card" key={account.id}>
              <div className="account-top">
                <AccountAvatar account={account} size="large" />
                <div className="account-title">
                  <h3>{account.name}</h3>
                  <p className="muted">
                    {[account.school, account.school_number].filter(Boolean).join(" · ") || "未获取到学校信息"}
                  </p>
                </div>
                {statusBadge(account)}
              </div>

              {!account.authorized && account.authorization_message ? (
                <p className="inline-error">{account.authorization_message}</p>
              ) : null}

              <dl className="account-meta">
                <div>
                  <dt>用户 ID</dt>
                  <dd className="mono">{account.ykt_uid}</dd>
                </div>
                <div>
                  <dt>上次校验</dt>
                  <dd>{formatDateTime(account.last_verified_at)}</dd>
                </div>
                <div>
                  <dt>上次巡检</dt>
                  <dd>{formatDateTime(account.last_inspected_at)}</dd>
                </div>
              </dl>

              <div className="account-actions">
                <button
                  className="btn btn-ghost"
                  onClick={() => handleVerify(account)}
                  disabled={verifyingId === account.id || deletingId === account.id}
                >
                  {verifyingId === account.id ? <span className="spinner small" /> : <RefreshIcon size={16} />}
                  校验会话
                </button>
                <button
                  className="btn btn-danger-ghost"
                  onClick={() => handleDelete(account)}
                  disabled={verifyingId === account.id || deletingId === account.id}
                >
                  {deletingId === account.id ? <span className="spinner small" /> : <TrashIcon size={16} />}
                  删除
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      <QrLoginModal
        open={qrOpen}
        onClose={() => setQrOpen(false)}
        onSuccess={loadAccounts}
      />
    </div>
  );
}
