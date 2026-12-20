import { describe, expect, it } from 'vitest';
import astroConfig from '../../astro.config.mjs';

describe('astro dev proxy', () => {
  it('proxies /v1, /readyz, and /healthz to the backend API target', () => {
    const proxy = astroConfig.vite?.server?.proxy as
      Record<string, { target?: string; changeOrigin?: boolean }> | undefined;

    expect(proxy).toBeDefined();
    for (const path of ['/v1', '/readyz', '/healthz']) {
      expect(proxy?.[path]).toMatchObject({
        target: expect.stringMatching(/^https?:\/\//),
        changeOrigin: true,
      });
    }
  });
});
