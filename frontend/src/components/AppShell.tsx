import React, { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Bell,
  BookOpen,
  Calendar,
  CheckSquare,
  FileBarChart2,
  FileText,
  GraduationCap,
  LayoutDashboard,
  LogOut,
  Menu,
  Moon,
  Settings,
  Sun,

  UserCheck,
  Users,
  X,
} from "lucide-react";
import { apiClient } from "@/api/client";
import { useAuth } from "@/context/AuthContext";
import { useTheme } from "@/context/ThemeContext";
import type { NotificationItem, UserRole } from "@/types";

const FALLBACK_ROUTE = "/dashboard";

/** Screens declared in `App.tsx` that every authenticated role can open. */
const SHARED_ROUTES: ReadonlySet<string> = new Set([
  "/dashboard",
  "/attendance",
  "/leaves",
  "/reports",
  "/change-password",
]);

/** Screens guarded by `ProtectedRoute roles={["ADMIN"]}` in `App.tsx`. */
const ADMIN_ROUTES: ReadonlySet<string> = new Set([
  "/admin/courses",
  "/admin/batches",
  "/admin/trainers",
  "/admin/learners",
  "/admin/holidays",
  "/admin/settings",
]);

const ROLE_ROUTES: Record<UserRole, ReadonlySet<string>> = {
  ADMIN: new Set([...SHARED_ROUTES, ...ADMIN_ROUTES]),
  TRAINER: SHARED_ROUTES,
  LEARNER: SHARED_ROUTES,
};

/**
 * Older notifications stored `target_route` values that are not real app routes
 * (e.g. `/my-attendance`). Resolve them per role, because several management
 * screens only exist for admins.
 */
const LEGACY_ROUTES: Record<string, (role: UserRole) => string | null> = {
  "/my-attendance": () => "/attendance",
  "/batches": (role) =>
    role === "ADMIN" ? "/admin/batches" : role === "TRAINER" ? "/attendance" : null,
  "/trainers": (role) => (role === "ADMIN" ? "/admin/trainers" : null),
  "/learners": (role) => (role === "ADMIN" ? "/admin/learners" : null),
  "/courses": (role) => (role === "ADMIN" ? "/admin/courses" : null),
  "/holidays": (role) => (role === "ADMIN" ? "/admin/holidays" : null),
  "/settings": (role) => (role === "ADMIN" ? "/admin/settings" : null),
};

/**
 * Map a notification's `target_route` to a path the current role may open.
 * Known routes pass through, legacy values are aliased, and anything unusable
 * becomes the dashboard — navigating to an unknown path would show the 404 page.
 */
export function resolveNotificationRoute(
  targetRoute: string | null | undefined,
  role: UserRole | undefined,
): string {
  const trimmed = targetRoute?.trim();
  if (!trimmed || !role || !trimmed.startsWith("/")) return FALLBACK_ROUTE;

  // Normalize a trailing slash so "/leaves/" is treated like "/leaves".
  const route = trimmed.length > 1 ? trimmed.replace(/\/+$/, "") : trimmed;
  if (!route.startsWith("/")) return FALLBACK_ROUTE;

  const allowed = ROLE_ROUTES[role];
  const resolved = LEGACY_ROUTES[route]?.(role) ?? route;
  return allowed.has(resolved) ? resolved : FALLBACK_ROUTE;
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { user, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const location = useLocation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);

  const { data: unreadData } = useQuery({
    queryKey: ["unread-count"],
    queryFn: async () => (await apiClient.get<{ unread_count: number }>("/notifications/unread-count")).data,
    refetchInterval: 60_000,
    enabled: !!user,
  });

  const { data: notifications = [] } = useQuery({
    queryKey: ["notifications"],
    queryFn: async () => (await apiClient.get<NotificationItem[]>("/notifications")).data,
    enabled: notifOpen && !!user,
  });

  const markRead = useMutation({
    mutationFn: async (id: number) => apiClient.post(`/notifications/${id}/read`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["unread-count"] });
      qc.invalidateQueries({ queryKey: ["notifications"] });
    },
  });

  const markAllRead = useMutation({
    mutationFn: async () => apiClient.post("/notifications/read-all"),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["unread-count"] });
      qc.invalidateQueries({ queryKey: ["notifications"] });
    },
  });

  const navItems = [
    { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard, roles: ["ADMIN", "TRAINER", "LEARNER"] },
    { to: "/attendance", label: user?.role === "LEARNER" ? "My Attendance" : "Attendance", icon: CheckSquare, roles: ["ADMIN", "TRAINER", "LEARNER"] },
    { to: "/leaves", label: user?.role === "LEARNER" ? "Leave Management" : "Leave Requests", icon: FileText, roles: ["ADMIN", "TRAINER", "LEARNER"] },
    { to: "/reports", label: "Reports & Exports", icon: FileBarChart2, roles: ["ADMIN", "TRAINER", "LEARNER"] },
    { to: "/admin/courses", label: "Courses", icon: BookOpen, roles: ["ADMIN"] },
    { to: "/admin/batches", label: "Batches", icon: GraduationCap, roles: ["ADMIN"] },
    { to: "/admin/trainers", label: "Trainers", icon: UserCheck, roles: ["ADMIN"] },
    { to: "/admin/learners", label: "Learners", icon: Users, roles: ["ADMIN"] },
    { to: "/admin/holidays", label: "Holidays", icon: Calendar, roles: ["ADMIN"] },
    { to: "/admin/settings", label: "System Settings", icon: Settings, roles: ["ADMIN"] },
  ].filter((item) => user && item.roles.includes(user.role));

  const unreadCount = unreadData?.unread_count ?? 0;

  return (
    <div className="min-h-screen flex bg-background text-foreground">
      {/* Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 w-64 bg-card border-r border-border transform transition-transform md:translate-x-0 md:static ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="h-20 flex items-center justify-between px-4 border-b border-border">
          <Link to="/dashboard" className="flex items-center min-w-0">
            <img
              src={
  theme === "dark"
    ? "/assets/logos/logo_calibo_dark.png"
    : "/assets/logos/logo_with_text.png"
}
              alt="Calibo AI Academy"
              className="h-14 w-auto max-w-[230px] object-contain"
            />
          </Link>
          <button
            className="md:hidden p-1"
            onClick={() => setSidebarOpen(false)}
    aria-label="Close sidebar"
  >
    <X className="w-5 h-5" />
  </button>
</div>
        <nav className="p-3 space-y-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = location.pathname === item.to;
            return (
              <Link
                key={item.to}
                to={item.to}
                onClick={() => setSidebarOpen(false)}
                className={`flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                  active
                    ? "bg-primary text-primary-foreground"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground"
                }`}
              >
                <Icon className="w-4 h-4" />
                {item.label}
              </Link>
            );
          })}
        </nav>
      </aside>

      {/* Main Content */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-16 bg-card border-b border-border flex items-center justify-between px-4 md:px-6">
          <div className="flex items-center gap-3">
            <button className="md:hidden p-2 rounded-lg hover:bg-muted" onClick={() => setSidebarOpen(true)}>
              <Menu className="w-5 h-5" />
            </button>
            <span className="text-xs uppercase tracking-wider px-2 py-1 rounded bg-muted text-muted-foreground font-semibold">
              {user?.role}
            </span>
            <span className="text-sm font-medium hidden sm:inline">{user?.full_name || user?.username}</span>
          </div>

          <div className="flex items-center gap-2 relative">
            <button
              onClick={toggleTheme}
              title="Toggle theme"
              className="p-2 rounded-lg hover:bg-muted text-muted-foreground hover:text-foreground"
            >
              {theme === "light" ? <Moon className="w-5 h-5" /> : <Sun className="w-5 h-5" />}
            </button>

            <div className="relative">
              <button
                onClick={() => setNotifOpen((o) => !o)}
                className="p-2 rounded-lg hover:bg-muted text-muted-foreground hover:text-foreground relative"
                title="Notifications"
              >
                <Bell className="w-5 h-5" />
                {unreadCount > 0 && (
                  <span className="absolute -top-0.5 -right-0.5 bg-red-600 text-white text-[10px] font-bold rounded-full h-4 min-w-4 px-1 flex items-center justify-center">
                    {unreadCount}
                  </span>
                )}
              </button>

              {notifOpen && (
                <div className="absolute right-0 mt-2 w-80 bg-card border border-border rounded-xl shadow-lg z-50 overflow-hidden">
                  <div className="flex items-center justify-between px-4 py-2.5 border-b border-border">
                    <span className="font-semibold text-sm">Notifications</span>
                    <button
                      onClick={() => markAllRead.mutate()}
                      className="text-xs text-primary hover:underline"
                    >
                      Mark all read
                    </button>
                  </div>
                  <div className="max-h-80 overflow-y-auto divide-y divide-border">
                    {notifications.length === 0 ? (
                      <p className="p-4 text-xs text-muted-foreground text-center">No notifications</p>
                    ) : (
                      notifications.map((n) => (
                        <button
                          key={n.id}
                          onClick={() => {
                            if (!n.is_read) markRead.mutate(n.id);
                            setNotifOpen(false);
                            if (n.target_route) navigate(resolveNotificationRoute(n.target_route, user?.role));
                          }}
                          className={`w-full text-left p-3 hover:bg-muted/60 transition-colors ${
                            !n.is_read ? "bg-primary/5" : ""
                          }`}
                        >
                          <div className="text-xs font-semibold">{n.title}</div>
                          <div className="text-xs text-muted-foreground mt-0.5">{n.message}</div>
                        </button>
                      ))
                    )}
                  </div>
                </div>
              )}
            </div>

            <Link
              to="/change-password"
              className="text-xs px-2.5 py-1.5 rounded-lg border border-border hover:bg-muted hidden sm:inline-block"
            >
              Password
            </Link>

            <button
              onClick={async () => {
                await logout();
                navigate("/login");
              }}
              className="flex items-center gap-1.5 text-xs px-3 py-1.5 rounded-lg bg-muted hover:bg-red-500/10 hover:text-red-600 font-medium"
            >
              <LogOut className="w-4 h-4" />
              Logout
            </button>
          </div>
        </header>

        <main className="flex-1 p-4 md:p-6 max-w-7xl w-full mx-auto">{children}</main>
      </div>
    </div>
  );
}
