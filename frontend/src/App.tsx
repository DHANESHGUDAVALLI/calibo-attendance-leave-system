import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "@/context/AuthContext";
import { ThemeProvider } from "@/context/ThemeContext";
import { AppShell } from "@/components/AppShell";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { LoginPage } from "@/pages/LoginPage";
import { ForgotPasswordPage } from "@/pages/ForgotPasswordPage";
import { ChangePasswordPage } from "@/pages/ChangePasswordPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { AttendancePage } from "@/pages/AttendancePage";
import { LeavesPage } from "@/pages/LeavesPage";
import { ReportsPage } from "@/pages/ReportsPage";
import { NotFoundPage } from "@/pages/NotFoundPage";
import {
  AdminBatchesPage,
  AdminCoursesPage,
  AdminHolidaysPage,
  AdminLearnersPage,
  AdminSettingsPage,
  AdminTrainersPage,
} from "@/pages/AdminPages";
import type { UserRole } from "@/types";

const queryClient = new QueryClient();

function LoadingScreen() {
  return <div className="min-h-screen flex items-center justify-center text-sm">Loading...</div>;
}

function ProtectedRoute({ children, roles }: { children: React.ReactNode; roles?: UserRole[] }) {
  const { user, loading } = useAuth();
  if (loading) return <LoadingScreen />;
  if (!user) return <Navigate to="/login" replace />;
  // A provisioned user with a temporary password may only reach the change-password screen.
  if (user.must_change_password) return <Navigate to="/change-password" replace />;
  if (roles && !roles.includes(user.role)) return <Navigate to="/dashboard" replace />;
  return <AppShell>{children}</AppShell>;
}

function PasswordChangeRoute({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <LoadingScreen />;
  if (!user) return <Navigate to="/login" replace />;
  if (user.must_change_password) {
    // Rendered without AppShell: shell-level queries are blocked until the password is changed.
    return <div className="min-h-screen flex items-center justify-center p-4">{children}</div>;
  }
  return <AppShell>{children}</AppShell>;
}

export function App() {
  return (
    <ThemeProvider>
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <BrowserRouter>
            <ErrorBoundary>
              <Routes>
                <Route path="/login" element={<LoginPage />} />
                <Route path="/forgot-password" element={<ForgotPasswordPage />} />
                <Route path="/change-password" element={<PasswordChangeRoute><ChangePasswordPage /></PasswordChangeRoute>} />
                <Route path="/dashboard" element={<ProtectedRoute><DashboardPage /></ProtectedRoute>} />
                <Route path="/attendance" element={<ProtectedRoute><AttendancePage /></ProtectedRoute>} />
                <Route path="/leaves" element={<ProtectedRoute><LeavesPage /></ProtectedRoute>} />
                <Route path="/reports" element={<ProtectedRoute><ReportsPage /></ProtectedRoute>} />

                <Route path="/admin/courses" element={<ProtectedRoute roles={["ADMIN"]}><AdminCoursesPage /></ProtectedRoute>} />
                <Route path="/admin/batches" element={<ProtectedRoute roles={["ADMIN"]}><AdminBatchesPage /></ProtectedRoute>} />
                <Route path="/admin/trainers" element={<ProtectedRoute roles={["ADMIN"]}><AdminTrainersPage /></ProtectedRoute>} />
                <Route path="/admin/learners" element={<ProtectedRoute roles={["ADMIN"]}><AdminLearnersPage /></ProtectedRoute>} />
                <Route path="/admin/holidays" element={<ProtectedRoute roles={["ADMIN"]}><AdminHolidaysPage /></ProtectedRoute>} />
                <Route path="/admin/settings" element={<ProtectedRoute roles={["ADMIN"]}><AdminSettingsPage /></ProtectedRoute>} />

                <Route path="*" element={<NotFoundPage />} />
              </Routes>
            </ErrorBoundary>
          </BrowserRouter>
        </AuthProvider>
      </QueryClientProvider>
    </ThemeProvider>
  );
}

export default App;
