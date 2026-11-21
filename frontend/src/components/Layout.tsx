import { NavLink, useNavigate } from "react-router-dom";
import type { ReactNode } from "react";
import type { Me } from "../types";
import { api } from "../api";
import {
  ClockIcon,
  GridIcon,
  LogoutIcon,
  SettingsIcon,
  UsersIcon,
} from "./Icons";

const NAV = [
  { to: "/", label: "仪表盘", icon: GridIcon, end: true },
  { to: "/accounts", label: "账号", icon: UsersIcon, end: false },
  { to: "/history", label: "历史", icon: ClockIcon, end: false },
  { to: "/settings", label: "设置", icon: SettingsIcon, end: false },
];

interface LayoutProps {
  me: Me;
  onLogout: () => void;
  children: ReactNode;
}

export function Layout({ me, onLogout, children }: LayoutProps) {
  const navigate = useNavigate();

  async function handleLogout() {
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
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <span className="brand-mark">雨</span>
            <span className="brand-text">
              <strong>雨课堂签到台</strong>
              <small>个人自托管</small>
            </span>
          </div>

          <nav className="nav">
            {NAV.map((item) => {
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
            <span className="avatar" title={me.username}>
              {me.username.slice(0, 1).toUpperCase()}
            </span>
            <span className="user-name">{me.username}</span>
            <button className="icon-btn" onClick={handleLogout} title="退出登录" aria-label="退出登录">
              <LogoutIcon size={18} />
            </button>
          </div>
        </div>
      </header>

      <main className="page">{children}</main>

      <nav className="mobile-nav">
        {NAV.map((item) => {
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
