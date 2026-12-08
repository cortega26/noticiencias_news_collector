import { afterEach, describe, expect, it, vi } from 'vitest';

import { listArticles, NetworkError } from './api';
import {
  CONTENT_REQUEST_TIMEOUT_MS,
  DEFAULT_REQUEST_TIMEOUT_MS,
  requestTimeoutMs,
} from './requestTimeout';

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('requestTimeoutMs', () => {
  it('uses the short default for ordinary admin routes', () => {
    expect(requestTimeoutMs('/v1/admin/articles?status=pending')).toBe(DEFAULT_REQUEST_TIMEOUT_MS);
    expect(requestTimeoutMs('https://api.example/v1/admin/publish')).toBe(
      DEFAULT_REQUEST_TIMEOUT_MS
    );
  });

  it('gives the git-backed content routes the long ceiling', () => {
    expect(requestTimeoutMs('/v1/admin/content')).toBe(CONTENT_REQUEST_TIMEOUT_MS);
    expect(requestTimeoutMs('https://api.example/base/v1/admin/content/42')).toBe(
      CONTENT_REQUEST_TIMEOUT_MS
    );
  });
});

describe('a serving API that never answers', () => {
  it('is aborted and surfaces as a NetworkError that names the timeout', async () => {
    // AbortSignal.timeout is replaced by a signal the test fires, so the case
    // runs instantly instead of waiting 30 s.
    const controller = new AbortController();
    const timeoutSpy = vi.spyOn(AbortSignal, 'timeout').mockReturnValue(controller.signal);
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_input: RequestInfo | URL, init?: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            const signal = init?.signal;
            if (signal?.aborted) reject(signal.reason);
            signal?.addEventListener('abort', () => reject(signal.reason));
          })
      )
    );

    const pending = listArticles('pending').catch((error: unknown) => error);
    controller.abort(new DOMException('The operation timed out.', 'TimeoutError'));
    const error = await pending;

    expect(timeoutSpy).toHaveBeenCalledWith(DEFAULT_REQUEST_TIMEOUT_MS);
    expect(error).toBeInstanceOf(NetworkError);
    expect((error as NetworkError).message).toContain('did not answer within 30s');
  });
});
