/**
 * Request timeouts for the admin client (plan 246).
 *
 * A serving API that accepts the connection but never answers must surface as
 * a `NetworkError`, not as a spinner that never ends. Long-running work
 * (collect, publish, batch publish) already answers at once with a run id, so
 * the default ceiling is short. The published-content routes are the
 * documented exception: they run git synchronously — the first `GET` may clone
 * the frontend repository and unpublish / bulk reset push once per item — so
 * they get a longer ceiling instead of raising the global one.
 */
import { NetworkError } from './errors';

export const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;
export const CONTENT_REQUEST_TIMEOUT_MS = 600_000;

const CONTENT_ROUTE = '/v1/admin/content';

export function requestTimeoutMs(url: string): number {
  const { pathname } = new URL(url, 'http://admin.invalid');
  return pathname.includes(CONTENT_ROUTE) ? CONTENT_REQUEST_TIMEOUT_MS : DEFAULT_REQUEST_TIMEOUT_MS;
}

/** The caller's signal (if any) combined with the route's timeout. */
export function withRequestTimeout(
  signal: AbortSignal | null | undefined,
  url: string
): AbortSignal {
  const timeout = AbortSignal.timeout(requestTimeoutMs(url));
  return signal ? AbortSignal.any([signal, timeout]) : timeout;
}

/** Map a rejected fetch to the shared `NetworkError`, naming a timeout. */
export function networkErrorFrom(error: unknown, url: string): NetworkError {
  if (error instanceof DOMException && error.name === 'TimeoutError') {
    const seconds = Math.round(requestTimeoutMs(url) / 1000);
    return new NetworkError(
      `The serving API did not answer within ${seconds}s. Check that it is running (\`make admin\`).`
    );
  }
  return new NetworkError();
}
