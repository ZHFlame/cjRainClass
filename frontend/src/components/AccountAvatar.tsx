import { useEffect, useState } from "react";
import type { Account } from "../types";

interface AccountAvatarProps {
  account: Pick<Account, "id" | "name" | "has_avatar" | "updated_at">;
  size?: "small" | "large";
}

export function AccountAvatar({ account, size = "small" }: AccountAvatarProps) {
  const [failed, setFailed] = useState(false);
  const key = `${account.id}:${account.updated_at}:${account.has_avatar}`;

  useEffect(() => {
    setFailed(false);
  }, [key]);

  const initial = account.name.slice(0, 1).toUpperCase() || "?";
  const cls = `avatar${size === "large" ? " large" : " account-avatar-small"}`;

  if (!account.has_avatar || failed) {
    return <span className={cls}>{initial}</span>;
  }

  const src = `/api/accounts/${account.id}/avatar?v=${encodeURIComponent(account.updated_at)}`;
  return (
    <img
      className={`${cls} account-avatar`}
      src={src}
      alt={`${account.name} 的雨课堂头像`}
      loading="lazy"
      referrerPolicy="no-referrer"
      onError={() => setFailed(true)}
    />
  );
}
