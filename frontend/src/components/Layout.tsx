import { NavLink, useNavigate } from "react-router-dom";
import type { ReactNode } from "react";
import type { Me } from "../types";
import { api } from "../api";
import {
  BookIcon,
  CalendarIcon,
  ClockIcon,
  GridIcon,
  LogoutIcon,
  SettingsIcon,
  ShieldIcon,
  UsersIcon,
} from "./Icons";
import { useOnlineStatus } from "../lib/pwa";
import { detachPush } from "../lib/push";
import { NotificationBell } from "./NotificationBell";
import { ThemeToggle } from "./ThemeToggle";

const BASE_NAV = [
  { to: "/", label: "仪表盘", icon: GridIcon, end: true },
  { to: "/plans", label: "计划", icon: CalendarIcon, end: false },
  { to: "/accounts", label: "账号", icon: UsersIcon, end: false },
  { to: "/history", label: "历史", icon: ClockIcon, end: false },
  { to: "/settings", label: "设置", icon: SettingsIcon, end: false },
];

const ADMIN_NAV = [
  { to: "/users", label: "用户", icon: ShieldIcon, end: false },
  { to: "/logs", label: "日志", icon: BookIcon, end: false },
];

interface LayoutProps {
  me: Me;
  onLogout: () => void;
  children: ReactNode;
}

export function Layout({ me, onLogout, children }: LayoutProps) {
  const navigate = useNavigate();
  const online = useOnlineStatus();
  const nav = me.role === "admin"
    ? [...BASE_NAV.slice(0, 4), ...ADMIN_NAV, BASE_NAV[4]]
    : BASE_NAV;

  async function handleLogout() {
    await detachPush();
    try {
      await api.post("/api/auth/logout");
    } catch {
      // 即使请求失败也清掉前端状态
    }
    navigate("/");
    onLogout();
  }

  return (
    <div className="app-shell">
      {!online ? (
        <div className="offline-banner">
          当前处于离线状态，课堂刷新和签到暂不可用
        </div>
      ) : null}
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <span className="brand-mark">R</span>
            <span className="brand-text">
              <strong>RainClass</strong>
            </span>
          </div>

          <nav className="nav">
            {nav.map((item) => {
              const Icon = item.icon;
              return (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}
                >
                  <Icon size={17} />
                  <span>{item.label}</span>
                </NavLink>
              );
            })}
          </nav>

          <div className="user-area">
            <ThemeToggle />
            <NotificationBell />
            <span className="avatar" title={`${me.name}（${me.student_number}）`}>
              {me.name.slice(0, 1).toUpperCase()}
            </span>
            <span className="user-name">{me.name}</span>
            <button className="icon-btn" onClick={handleLogout} title="退出登录" aria-label="退出登录">
              <LogoutIcon size={18} />
            </button>
          </div>
        </div>
      </header>

      <main className="page">{children}</main>

      <nav className="mobile-nav">
        {nav.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `mobile-nav-link${isActive ? " active" : ""}`}
            >
              <Icon size={20} />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </nav>
    </div>
  );
}
