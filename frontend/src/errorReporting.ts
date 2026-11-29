// Best-effort reporting of browser-side errors to the backend, so they
// leave a trail in backend/logs/frontend_errors.log instead of only
// existing in whichever browser tab happened to be open (and only visible
// if DevTools happened to be open too). See app/api/routes/client_errors.py.
//
// Deliberately fire-and-forget: a failure to report an error must never
// throw itself (that would risk an infinite loop via the global handlers
// below), so every failure mode here is swallowed silently.

export function reportClientError(message: string, source = "fetch", stack?: string): void {
  try {
    fetch("/api/client-errors", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        source,
        url: typeof window !== "undefined" ? window.location.href : null,
        stack,
      }),
    }).catch(() => {
      /* backend unreachable — nothing more we can do from here */
    });
  } catch {
    /* ignore */
  }
}

/** Call once at app startup to catch anything that slips past try/catch
 * entirely: uncaught exceptions and unhandled promise rejections anywhere
 * in the app, not just failed API calls (those are reported separately,
 * with more context, from api/client.ts). */
export function installGlobalErrorReporting(): void {
  window.addEventListener("error", (event) => {
    reportClientError(event.message || "Uncaught error", "window.onerror", event.error?.stack);
  });
  window.addEventListener("unhandledrejection", (event) => {
    const reason = event.reason;
    const message = reason instanceof Error ? reason.message : String(reason);
    reportClientError(message, "unhandledrejection", reason instanceof Error ? reason.stack : undefined);
  });
}
