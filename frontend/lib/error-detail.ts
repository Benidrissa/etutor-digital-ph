/**
 * Readable message + machine code from a FastAPI error body's `detail`.
 *
 * FastAPI sends `detail` as a plain string, as a structured object
 * (`{code, message}` or `{error, message}`), or — for 422 validation errors —
 * as an array of `{msg, loc, type}`. Passing anything but the string straight
 * to `new Error()` renders "[object Object]" in the UI (#2807).
 */

function nonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

export function errorDetailMessage(detail: unknown, fallback: string): string {
  if (nonEmptyString(detail)) return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) =>
        item && typeof item === 'object' ? (item as { msg?: unknown }).msg : undefined,
      )
      .filter(nonEmptyString);
    return messages.length > 0 ? messages.join('; ') : fallback;
  }
  if (detail && typeof detail === 'object') {
    const { message } = detail as { message?: unknown };
    if (nonEmptyString(message)) return message;
  }
  return fallback;
}

export function errorDetailCode(detail: unknown): string | undefined {
  if (!detail || typeof detail !== 'object' || Array.isArray(detail)) return undefined;
  const { code, error } = detail as { code?: unknown; error?: unknown };
  if (nonEmptyString(code)) return code;
  if (nonEmptyString(error)) return error;
  return undefined;
}
