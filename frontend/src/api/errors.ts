/**
 * Shared API error extraction.
 *
 * FastAPI answers with two error shapes:
 *  - `{"detail": "Human readable message."}` for domain/HTTP errors (400/401/403/404/409).
 *  - `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` for 422 validation errors.
 *
 * The second shape is an array of objects. Rendering it directly in JSX throws
 * ("Objects are not valid as a React child") and unmounts the whole app, so every
 * page funnels API failures through `extractApiError` (or `extractApiErrorFromBlob`
 * for blob/download responses), which always returns a non-empty, human-readable
 * string and preserves the backend's validation messages.
 */

const NETWORK_ERROR_MESSAGE = "Cannot reach the server. Check your connection and try again.";
const TIMEOUT_ERROR_MESSAGE = "The request timed out. Please try again.";

/** Request locations that add no information for the user. */
const IGNORED_LOCATIONS = new Set(["body", "query", "path", "header", "cookie"]);

/** Maximum length of a plain-text error body accepted as a message. */
const MAX_PLAIN_TEXT_LENGTH = 300;

/** One element of a FastAPI/Pydantic 422 `detail` array. */
export interface ValidationIssue {
  msg?: string;
  loc?: Array<string | number>;
  type?: string;
  /** Some payloads nest the actual message one level deeper. */
  detail?: unknown;
  message?: unknown;
}

/** Minimal structural shape of an Axios error, without importing Axios types. */
export interface ApiErrorLike {
  isAxiosError?: boolean;
  code?: string;
  message?: string;
  response?: {
    status?: number;
    data?: unknown;
  } | null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

/** Render a `loc` array as a field name, e.g. `["body", "mobile_number"]` → "mobile number". */
function humanizeLocation(loc: unknown): string | null {
  if (!Array.isArray(loc)) return null;
  const segments = loc.filter(
    (segment): segment is string | number =>
      typeof segment === "string" || typeof segment === "number",
  );
  for (let index = segments.length - 1; index >= 0; index -= 1) {
    const segment = segments[index];
    if (typeof segment === "string" && !IGNORED_LOCATIONS.has(segment) && segment.trim()) {
      return segment.trim().replace(/_/g, " ");
    }
  }
  return null;
}

function messageFromIssue(issue: unknown, depth: number): string | null {
  if (typeof issue === "string") return isNonEmptyString(issue) ? issue.trim() : null;
  if (!isRecord(issue)) return null;

  const rawMessage = issue.msg;
  if (!isNonEmptyString(rawMessage)) {
    // Fall back to nested shapes such as `{ detail: { msg } }`.
    return normalizeApiDetail(issue.detail, depth + 1) ?? normalizeApiDetail(issue.message, depth + 1);
  }

  const message = rawMessage.trim();
  const field = humanizeLocation(issue.loc);
  return field ? `${field}: ${message}` : message;
}

/**
 * Turn a FastAPI `detail` value (string, validation array, or nested object) into a
 * single human-readable string. Returns `null` when nothing usable is present.
 */
export function normalizeApiDetail(detail: unknown, depth = 0): string | null {
  if (depth > 3) return null;

  if (isNonEmptyString(detail)) return detail.trim();

  if (Array.isArray(detail)) {
    const messages = detail
      .map((issue) => messageFromIssue(issue, depth + 1))
      .filter((message): message is string => !!message);
    // Pydantic repeats the same message for each array element; show it once.
    const unique = Array.from(new Set(messages));
    return unique.length ? unique.join(" ") : null;
  }

  if (isRecord(detail)) {
    const field = humanizeLocation(detail.loc);
    if (isNonEmptyString(detail.msg)) {
      const message = detail.msg.trim();
      return field ? `${field}: ${message}` : message;
    }
    return normalizeApiDetail(detail.detail, depth + 1) ?? normalizeApiDetail(detail.message, depth + 1);
  }

  return null;
}

/** Extract a message from a response body (`detail`, `message`, `error`, or plain text). */
function messageFromPayload(data: unknown): string | null {
  if (typeof data === "string") {
    const text = data.trim();
    // Ignore HTML/XML bodies from proxies; they are not user-facing messages.
    if (!text || text.length > MAX_PLAIN_TEXT_LENGTH || text.startsWith("<")) return null;
    return text;
  }

  if (isRecord(data)) {
    const fromDetail = normalizeApiDetail(data.detail);
    if (fromDetail) return fromDetail;
    if (isNonEmptyString(data.message)) return data.message.trim();
    if (isNonEmptyString(data.error)) return data.error.trim();
  }

  return null;
}

function isApiErrorLike(value: unknown): value is ApiErrorLike {
  if (!isRecord(value)) return false;
  // Axios errors always carry `isAxiosError`/`config`; `response` covers errors
  // created by other HTTP layers. A *string* `code` is an Axios code — numeric
  // codes belong to DOMExceptions (`AbortError`), which are handled as unknowns.
  return (
    value.isAxiosError === true ||
    "response" in value ||
    "config" in value ||
    typeof value.code === "string"
  );
}

/**
 * Extract a safe, human-readable message from any thrown value.
 *
 * Handles FastAPI string details, 422 validation arrays, Axios network/timeout
 * failures, plain `Error`s, and unknown values (which yield `fallback`).
 */
export function extractApiError(error: unknown, fallback: string): string {
  if (isApiErrorLike(error)) {
    const message = messageFromPayload(error.response?.data);
    if (message) return message;

    // A response without a usable body keeps the caller's context ("Could not load …").
    if (error.response) return fallback;

    if (error.code === "ERR_CANCELED") return fallback;
    if (error.code === "ECONNABORTED" || error.code === "ETIMEDOUT") {
      return TIMEOUT_ERROR_MESSAGE;
    }
    return NETWORK_ERROR_MESSAGE;
  }

  if (error instanceof Error) {
    return isNonEmptyString(error.message) ? error.message.trim() : fallback;
  }

  if (isNonEmptyString(error)) return error.trim();

  return fallback;
}

/**
 * Same as `extractApiError`, but also parses JSON error bodies requested with
 * `responseType: "blob"` (downloads), where the payload arrives as a `Blob`.
 */
export async function extractApiErrorFromBlob(error: unknown, fallback: string): Promise<string> {
  const data = isApiErrorLike(error) ? error.response?.data : undefined;

  if (typeof Blob !== "undefined" && data instanceof Blob) {
    try {
      const parsed: unknown = JSON.parse(await data.text());
      const message = messageFromPayload(parsed);
      if (message) return message;
    } catch {
      // The body was not JSON; fall through to the generic extraction.
    }
  }

  return extractApiError(error, fallback);
}
