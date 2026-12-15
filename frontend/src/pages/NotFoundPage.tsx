import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, LayoutDashboard, Moon, Sun } from "lucide-react";
import { useTheme } from "@/context/ThemeContext";

/**
 * Unmatched-route screen. Rendered by the `*` route for signed-in and anonymous
 * users alike (the wildcard no longer redirects), so it is standalone and shows
 * branding + the theme toggle instead of the app shell.
 */
export function NotFoundPage() {
  const navigate = useNavigate();
  const { theme, toggleTheme } = useTheme();

  const goBack = () => {
    // A direct visit has no history entry to return to; fall back to the dashboard.
    if (window.history.length > 1) navigate(-1);
    else navigate("/dashboard");
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-background px-4">
      <button
        type="button"
        onClick={toggleTheme}
        className="fixed top-4 right-4 rounded-lg border border-border bg-card p-2"
        title="Toggle theme"
        aria-label="Toggle light or dark theme"
      >
        {theme === "light" ? <Moon className="h-5 w-5" /> : <Sun className="h-5 w-5" />}
      </button>

      <div className="w-full max-w-md rounded-2xl border border-border bg-card p-6 text-center shadow-sm">
        <p className="text-xl font-bold text-primary">Calibo AI Academy</p>
        <p className="text-xs text-muted-foreground">Attendance &amp; Leave Tracking System</p>

        <p className="mt-6 text-5xl font-bold tracking-tight">404</p>
        <h1 className="mt-2 text-lg font-bold">Page not found</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          The page you are looking for does not exist or may have been moved.
        </p>

        <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:justify-center">
          <Link
            to="/dashboard"
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            <LayoutDashboard className="h-4 w-4" aria-hidden="true" />
            Go to Dashboard
          </Link>
          <button
            type="button"
            onClick={goBack}
            className="inline-flex items-center justify-center gap-2 rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-muted"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            Go Back
          </button>
        </div>
      </div>
    </div>
  );
}
