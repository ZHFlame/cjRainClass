import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import type { AdminUser, Me } from "../types";
import { Modal } from "../components/Modal";
import { useToast } from "../components/Toast";
import { PlusIcon, ShieldIcon, TrashIcon } from "../components/Icons";
import { formatDateTime } from "../lib/format";

interface UsersPageProps {
  me: Me;
  onRefreshMe: () => Promise<void>;
}

type EditorState = { mode: "create" } | { mode: "edit"; user: AdminUser } | null;

export function UsersPage({ me, onRefreshMe }: UsersPageProps) {
  const toast = useToast();
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [editor, setEditor] = useState<EditorState>(null);
  const [name, setName] = useState("");
  const [studentNumber, setStudentNumber] = useState("");
  const [password, setPassword] = useState("");
  const [active, setActive] = useState(true);
  const [busy, setBusy] = useState(false);
  const [deletingId, setDeletingId] = useState<number | null>(null);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.get<AdminUser[]>("/api/admin/users");
      setUsers(list);
      setError("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载用户列表失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadUsers();
  }, [loadUsers]);

  function openCreate() {
    setEditor({ mode: "create" });
    setName("");
    setStudentNumber("");
    setPassword("");
    setActive(true);
  }

  function openEdit(user: AdminUser) {
    setEditor({ mode: "edit", user });
    setName(user.name);
    setStudentNumber(user.student_number);
    setPassword("");
    setActive(user.is_active);
  }

  function closeEditor() {
    if (!busy) setEditor(null);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!editor) return;
    if (!name.trim() || !studentNumber.trim()) {
      toast("姓名和学号不能为空", "error");
      return;
    }
    if (editor.mode === "create" && password.length < 8) {
      toast("初始密码至少 8 位", "error");
      return;
    }
    if (editor.mode === "edit" && password && password.length < 8) {
      toast("新密码至少 8 位，或留空不修改", "error");
      return;
    }

    setBusy(true);
    try {
      if (editor.mode === "create") {
        const created = await api.post<AdminUser>("/api/admin/users", {
          name: name.trim(),
          student_number: studentNumber.trim(),
          password,
        });
        setUsers((current) => [...current, created]);
        toast(`用户「${created.name}」已创建`, "success");
      } else {
        const payload: Record<string, unknown> = {
          name: name.trim(),
          student_number: studentNumber.trim(),
        };
        if (password) payload.password = password;
        if (editor.user.id !== me.id) payload.is_active = active;

        const updated = await api.patch<AdminUser>(
          `/api/admin/users/${editor.user.id}`,
          payload,
        );
        setUsers((current) =>
          current.map((user) => (user.id === updated.id ? updated : user)),
        );
        if (updated.id === me.id) await onRefreshMe();
        toast(`用户「${updated.name}」已更新`, "success");
      }
      setEditor(null);
      setPassword("");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "保存失败，请重试", "error");
    } finally {
      setBusy(false);
    }
  }

  async function toggleActive(user: AdminUser) {
    try {
      const updated = await api.patch<AdminUser>(`/api/admin/users/${user.id}`, {
        is_active: !user.is_active,
      });
      setUsers((current) =>
        current.map((item) => (item.id === updated.id ? updated : item)),
      );
      toast(
        updated.is_active ? `用户「${updated.name}」已启用` : `用户「${updated.name}」已停用`,
        "success",
      );
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "操作失败", "error");
    }
  }

  async function handleDelete(user: AdminUser) {
    if (!window.confirm(`确定删除用户「${user.name}」吗？其雨课堂账号和签到记录也会一并删除。`)) {
      return;
    }
    setDeletingId(user.id);
    try {
      await api.del(`/api/admin/users/${user.id}`);
      setUsers((current) => current.filter((item) => item.id !== user.id));
      toast(`用户「${user.name}」已删除`, "success");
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
          <p className="eyebrow">Users</p>
          <h1>用户管理</h1>
          <p className="muted">
            只有管理员能创建用户。用户用学号/账号登录，并各自扫码绑定自己的雨课堂账号。
          </p>
        </div>
        <button className="btn btn-primary" onClick={openCreate}>
          <PlusIcon size={17} />
          添加用户
        </button>
      </section>

      <div className="alert alert-info">
        <ShieldIcon size={17} />
        <span>
          管理员可在“日志”页查看所有用户的签到、答题和关键操作记录，但始终看不到密码、Cookie 和密钥。停用用户后其无法登录，但数据会保留。
        </span>
      </div>

      {error ? <div className="alert alert-danger">{error}</div> : null}

      {loading ? (
        <div className="card empty-card">
          <span className="spinner" />
          <p className="muted">正在加载用户…</p>
        </div>
      ) : (
        <div className="user-list">
          {users.map((user) => {
            const isSelf = user.id === me.id;
            return (
              <article className={`card user-card${user.is_active ? "" : " inactive"}`} key={user.id}>
                <div className="user-card-top">
                  <span className="avatar large">{user.name.slice(0, 1).toUpperCase()}</span>
                  <div className="user-card-title">
                    <h3>
                      {user.name}
                      {isSelf ? <span className="badge badge-info">当前账号</span> : null}
                      {user.role === "admin" ? (
                        <span className="badge badge-warning">管理员</span>
                      ) : null}
                    </h3>
                    <p className="muted mono">学号 {user.student_number}</p>
                  </div>
                  <span className={`badge ${user.is_active ? "badge-success" : "badge-muted"}`}>
                    {user.is_active ? "正常" : "已停用"}
                  </span>
                </div>

                <dl className="user-meta">
                  <div>
                    <dt>创建时间</dt>
                    <dd>{formatDateTime(user.created_at)}</dd>
                  </div>
                  <div>
                    <dt>最近登录</dt>
                    <dd>{formatDateTime(user.last_login_at)}</dd>
                  </div>
                </dl>

                <div className="user-actions">
                  <button className="btn btn-ghost" onClick={() => openEdit(user)}>
                    编辑
                  </button>
                  {!isSelf ? (
                    <>
                      <button className="btn btn-ghost" onClick={() => toggleActive(user)}>
                        {user.is_active ? "停用" : "启用"}
                      </button>
                      <button
                        className="btn btn-danger-ghost"
                        onClick={() => handleDelete(user)}
                        disabled={deletingId === user.id}
                      >
                        {deletingId === user.id ? (
                          <span className="spinner small dark" />
                        ) : (
                          <TrashIcon size={16} />
                        )}
                        删除
                      </button>
                    </>
                  ) : null}
                </div>
              </article>
            );
          })}
        </div>
      )}

      <Modal
        open={editor !== null}
        title={editor?.mode === "create" ? "添加用户" : "编辑用户"}
        onClose={closeEditor}
        width={460}
      >
        <form className="stack" onSubmit={handleSubmit}>
          <label className="field">
            <span>姓名</span>
            <input
              className="input"
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="用户真实姓名"
              required
            />
          </label>
          <label className="field">
            <span>学号 / 登录账号</span>
            <input
              className="input"
              value={studentNumber}
              onChange={(event) => setStudentNumber(event.target.value)}
              placeholder="用户登录本应用使用的账号"
              autoComplete="off"
              required
            />
            {editor?.mode === "edit" ? (
              <small className="muted">修改后该用户需要用新学号登录。</small>
            ) : null}
          </label>
          <label className="field">
            <span>{editor?.mode === "create" ? "初始密码" : "重置密码"}</span>
            <input
              className="input"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder={
                editor?.mode === "create" ? "至少 8 位" : "留空则不修改密码"
              }
              autoComplete="new-password"
              required={editor?.mode === "create"}
            />
          </label>

          {editor?.mode === "edit" && editor.user.id !== me.id ? (
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={active}
                onChange={(event) => setActive(event.target.checked)}
              />
              <span>允许该用户登录</span>
            </label>
          ) : null}

          <div className="modal-actions">
            <button type="button" className="btn btn-ghost" onClick={closeEditor} disabled={busy}>
              取消
            </button>
            <button className="btn btn-primary" disabled={busy}>
              {busy ? "保存中…" : editor?.mode === "create" ? "创建用户" : "保存修改"}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
