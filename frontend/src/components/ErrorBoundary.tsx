import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, LayoutDashboard, RotateCcw } from "lucide-react";

/**
 * Branded, dependency-free recovery screen.
 *
 * Deliberately shows no error message, stack trace, or component name: the
 * details are only reported to the console via `componentDidCatch`.
 */
export function ErrorFallback({ onRetry }: { onRetry: () => void }) {
  return (
    <div
      role="alert"
      className="min-h-screen flex items-center justify-center bg-background px-4"
    >
      <div className="w-full max-w-md rounded-2xl border border-border bg-card p-6 text-center shadow-sm">
        <p className="text-xl font-bold text-primary">Calibo AI Academy</p>
        <p className="text-xs text-muted-foreground">Attendance &amp; Leave Tracking System</p>

        <div className="mx-auto mt-6 flex h-12 w-12 items-center justify-center rounded-full bg-red-500/10 text-red-600 dark:text-red-400">
          <AlertTriangle className="h-6 w-6" aria-hidden="true" />
        </div>

        <h1 className="mt-4 text-lg font-bold">Something went wrong</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          This page could not be displayed. Your data is safe — try again, or continue from
          your dashboard.
        </p>

        <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:justify-center">
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            <RotateCcw className="h-4 w-4" aria-hidden="true" />
            Try Again
          </button>
          {/* Full reload: guarantees a clean state and works for all three roles,
              because /dashboard renders the role-appropriate dashboard. */}
          <a
            href="/dashboard"
            className="inline-flex items-center justify-center gap-2 rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-muted"
          >
            <LayoutDashboard className="h-4 w-4" aria-hidden="true" />
            Go to Dashboard
          </a>
        </div>
      </div>
    </div>
  );
}

export type ErrorFallbackRenderer = (reset: () => void) => ReactNode;

export interface ErrorBoundaryProps {
  children: ReactNode;
  /** Optional custom fallback; receives the callback that clears the error state. */
  fallback?: ErrorFallbackRenderer;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

/**
 * Catches rendering errors in its subtree so the app shows a recovery screen
 * instead of unmounting to a blank page.
 *
 * Mounted twice: around the router (page-level crashes) and around the whole
 * app in `main.tsx` (provider-level crashes).
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    // Diagnostics only. Never rendered, so users never see internals.
    console.error("[Calibo] Unhandled UI error:", error, errorInfo.componentStack);
  }

  /** Re-render the subtree from scratch; a persistent fault shows this screen again. */
  private reset = () => {
    this.setState({ hasError: false });
  };

  render() {
    if (!this.state.hasError) return this.props.children;
    if (this.props.fallback) return this.props.fallback(this.reset);
    return <ErrorFallback onRetry={this.reset} />;
  }
}
