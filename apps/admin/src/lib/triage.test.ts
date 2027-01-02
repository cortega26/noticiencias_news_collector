import { ok } from 'node:assert/strict';
import { runInThisContext } from 'node:vm';
import ts from 'typescript';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import pageSource from '../pages/triage.astro?raw';
import * as collectPollGuard from './collectPollGuard';
import * as publishProgress from './publishProgress';
import * as publishWaiting from './publishWaiting';
import * as sanitize from './sanitize';
import * as triageView from './triageView';

const script = pageSource.split('<script>')[1].split('</script>')[0];
const markup = pageSource.split('<AuthGate>')[1].split('</AuthGate>')[0];
// Execute the actual page script against a DOM and a simulated API.
const mount = runInThisContext(
  `(function (require, exports) {
    ${
      ts.transpileModule(script, {
        compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
      }).outputText
    }
  })`,
  { filename: 'triage.astro:test-script' }
);

function article(id: number, title = `Article ${id}`) {
  return {
    id,
    title,
    url: 'https://example.org/article',
    source: { name: 'Source' },
    topics: [],
    why_ranked: [],
    processing_status: 'validated',
    publishable: true,
  };
}

function page(data: ReturnType<typeof article>[], next_cursor: string | null = null) {
  return { data, pagination: { next_cursor, has_more: next_cursor !== null } };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((accept, fail) => {
    resolve = accept;
    reject = fail;
  });
  return { promise, resolve, reject };
}

const api = {
  ConflictError: class ConflictError extends Error {},
  NetworkError: class NetworkError extends Error {},
  listArticles: vi.fn(),
  getArticle: vi.fn(),
  updateAuditStatus: vi.fn(),
  rejectArticle: vi.fn(),
  clearToken: vi.fn(),
  showAuthGate: vi.fn(() => document.getElementById('auth-gate')?.classList.remove('hidden')),
  getCollectStatus: vi.fn(),
  startCollect: vi.fn(),
  startPublish: vi.fn(),
};

function start() {
  mount((name: string) => {
    if (name === '../lib/api') return api;
    if (name === '../lib/collectPollGuard') return collectPollGuard;
    if (name === '../lib/publishProgress') return publishProgress;
    if (name === '../lib/triageView') return triageView;
    if (name === '../lib/publishWaiting') return publishWaiting;
    if (name === '../lib/sanitize') return sanitize;
    throw new Error(`Unexpected script import: ${name}`);
  }, {});
}

function requireElement<T extends HTMLElement>(selector: string, parent: ParentNode = document): T {
  const element = parent.querySelector<T>(selector);
  ok(element, `Missing fixture element ${selector}`);
  return element;
}

function click(selector: string) {
  requireElement<HTMLButtonElement>(selector).click();
}

function key(key: string, init: KeyboardEventInit = {}, target: EventTarget = document) {
  const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init });
  target.dispatchEvent(event);
  return event;
}

function detail() {
  return requireElement('#detail');
}

function queue() {
  return requireElement('#queue');
}

describe('Triage selection and queue identity', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.spyOn(window, 'addEventListener');
    vi.spyOn(document, 'addEventListener');
    window.sessionStorage.clear();
    const fixture = new DOMParser().parseFromString(markup, 'text/html');
    const gate = document.createElement('div');
    gate.id = 'auth-gate';
    gate.className = 'hidden';
    document.body.replaceChildren(gate, ...Array.from(fixture.body.childNodes));
    api.listArticles.mockResolvedValue(page([article(1), article(2)]));
    api.getArticle.mockImplementation(async (id: number) => article(id));
    api.updateAuditStatus.mockResolvedValue({ status: 'ok', detail: 'Audit saved' });
  });

  afterEach(() => {
    for (const [event, listener] of vi.mocked(document.addEventListener).mock.calls) {
      document.removeEventListener(event, listener);
    }
    for (const [event, listener] of vi.mocked(window.addEventListener).mock.calls) {
      window.removeEventListener(event, listener);
    }
    vi.restoreAllMocks();
    document.body.replaceChildren();
  });

  it('shows how many items lack a primary source and lists them on request', async () => {
    api.listArticles.mockResolvedValue({
      ...page([article(1)]),
      meta: { generated_at: 'now', hidden_without_primary_source: 2 },
    });

    start();
    await vi.waitFor(() =>
      expect(document.getElementById('unsourced-text')?.textContent).toBe(
        '2 ocultos sin fuente primaria.'
      )
    );
    expect(document.getElementById('unsourced-notice')?.classList.contains('hidden')).toBe(false);

    click('#unsourced-toggle');

    await vi.waitFor(() =>
      expect(api.listArticles).toHaveBeenLastCalledWith('publishable', null, 20, true)
    );
    expect(document.getElementById('unsourced-toggle')?.textContent).toBe('Ocultarlos');
  });

  it('shows feedback before startup resolves and restores controls on failure', async () => {
    const pending = deferred<never>();
    api.startCollect.mockReturnValueOnce(pending.promise);
    start();
    const button = requireElement<HTMLButtonElement>('#collect-btn');
    const simulation = requireElement<HTMLInputElement>('#dry-run');
    const status = requireElement('#collect-status');
    button.click();
    button.click();
    expect(api.startCollect).toHaveBeenCalledTimes(1);
    expect(button.textContent).toContain('Buscando noticias');
    expect(button.getAttribute('aria-busy')).toBe('true');
    expect(requireElement('[data-collect-spinner]').hidden).toBe(false);
    expect(simulation.disabled).toBe(true);
    expect(status.textContent).toContain('Iniciando');
    expect(status.classList.contains('sr-only')).toBe(false);
    pending.reject(new Error('sin conexión'));
    await vi.waitFor(() => expect(status.textContent).toContain('sin conexión'));
    expect(button.disabled).toBe(false);
    expect(button.getAttribute('aria-busy')).toBe('false');
    expect(requireElement('[data-collect-spinner]').hidden).toBe(true);
    expect(simulation.disabled).toBe(false);
    expect(button.textContent?.trim()).toBe('Buscar noticias');
  });

  it('ignores overlapping ticks and responses from a superseded collect run', async () => {
    const stale = deferred<{ status: string }>();
    api.startCollect
      .mockResolvedValueOnce({ detail: 'started', run_id: 'collect-1' })
      .mockResolvedValueOnce({ detail: 'started', run_id: 'collect-2' });
    api.getCollectStatus
      .mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce({ status: 'failed', error: 'run-2 failed' });

    const ticks: Array<() => Promise<void>> = [];
    vi.spyOn(window, 'setInterval').mockImplementation((handler) => {
      ticks.push(handler as () => Promise<void>);
      return ticks.length as unknown as ReturnType<typeof window.setInterval>;
    });
    vi.spyOn(window, 'clearInterval').mockImplementation(() => undefined);

    start();
    await vi.waitFor(() => expect(api.listArticles).toHaveBeenCalled());
    click('#collect-btn');
    await vi.waitFor(() => expect(ticks).toHaveLength(1));
    const staleTick = ticks[0]();
    await vi.waitFor(() => expect(api.getCollectStatus).toHaveBeenCalledTimes(1));

    await ticks[0]();
    expect(api.getCollectStatus).toHaveBeenCalledTimes(1);

    const button = requireElement<HTMLButtonElement>('#collect-btn');
    expect(button.disabled).toBe(true);
    button.click();
    expect(api.startCollect).toHaveBeenCalledTimes(1);
    // Force supersession to exercise stale responses despite the native click lock.
    button.disabled = false;
    button.click();
    await vi.waitFor(() => expect(ticks).toHaveLength(2));
    await ticks[1]();
    expect(requireElement('#collect-status').textContent).toContain(
      'Falló la recopilación: run-2 failed'
    );

    expect(requireElement<HTMLButtonElement>('#collect-btn').disabled).toBe(false);
    stale.resolve({ status: 'queued' });
    await staleTick;
    expect(requireElement('#collect-status').textContent).toContain(
      'Falló la recopilación: run-2 failed'
    );
    expect(api.getCollectStatus.mock.calls).toEqual([['collect-1'], ['collect-2']]);
  });

  it('ignores a stale authorization error from a superseded collect run', async () => {
    const stale = deferred<{ status: string }>();
    api.startCollect
      .mockResolvedValueOnce({ detail: 'started', run_id: 'collect-1' })
      .mockResolvedValueOnce({ detail: 'started', run_id: 'collect-2' });
    api.getCollectStatus
      .mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce({ status: 'failed', error: 'run-2 failed' });

    const ticks: Array<() => Promise<void>> = [];
    vi.spyOn(window, 'setInterval').mockImplementation((handler) => {
      ticks.push(handler as () => Promise<void>);
      return ticks.length as unknown as ReturnType<typeof window.setInterval>;
    });
    vi.spyOn(window, 'clearInterval').mockImplementation(() => undefined);

    start();
    await vi.waitFor(() => expect(api.listArticles).toHaveBeenCalled());
    click('#collect-btn');
    await vi.waitFor(() => expect(ticks).toHaveLength(1));
    const staleTick = ticks[0]();
    await vi.waitFor(() => expect(api.getCollectStatus).toHaveBeenCalledTimes(1));

    const button = requireElement<HTMLButtonElement>('#collect-btn');
    expect(button.disabled).toBe(true);
    button.click();
    expect(api.startCollect).toHaveBeenCalledTimes(1);
    // Force supersession to exercise stale responses despite the native click lock.
    button.disabled = false;
    button.click();
    await vi.waitFor(() => expect(ticks).toHaveLength(2));
    await ticks[1]();
    expect(requireElement('#collect-status').textContent).toContain(
      'Falló la recopilación: run-2 failed'
    );

    stale.reject(Object.assign(new Error('stale auth error'), { name: 'AuthError' }));
    await staleTick;
    expect(requireElement('#collect-status').textContent).toContain(
      'Falló la recopilación: run-2 failed'
    );
    expect(api.clearToken).not.toHaveBeenCalled();
    expect(api.showAuthGate).not.toHaveBeenCalled();
    expect(requireElement('#auth-gate').classList.contains('hidden')).toBe(true);
  });

  it('keeps a newer collect status visible when an older completion timer fires', async () => {
    api.startCollect
      .mockResolvedValueOnce({ detail: 'started', run_id: 'collect-1' })
      .mockResolvedValueOnce({ detail: 'started again', run_id: 'collect-2' });
    api.getCollectStatus.mockResolvedValue({ status: 'succeeded' });

    const ticks: Array<() => Promise<void>> = [];
    const completionTimers: Array<() => void> = [];
    vi.spyOn(window, 'setInterval').mockImplementation((handler) => {
      ticks.push(handler as () => Promise<void>);
      return ticks.length as unknown as ReturnType<typeof window.setInterval>;
    });
    vi.spyOn(window, 'clearInterval').mockImplementation(() => undefined);
    vi.spyOn(window, 'setTimeout').mockImplementation((handler, timeout) => {
      if (timeout === 1200 && typeof handler === 'function') {
        completionTimers.push(handler as () => void);
        return completionTimers.length as unknown as ReturnType<typeof window.setTimeout>;
      }
      return 1 as unknown as ReturnType<typeof window.setTimeout>;
    });

    start();
    await vi.waitFor(() => expect(api.listArticles).toHaveBeenCalled());
    click('#collect-btn');
    await vi.waitFor(() => expect(ticks).toHaveLength(1));
    await ticks[0]();
    expect(completionTimers).toHaveLength(1);

    click('#collect-btn');
    await vi.waitFor(() => expect(ticks).toHaveLength(2));
    expect(requireElement('#collect-status').textContent).toContain('started again');

    completionTimers[0]();
    expect(requireElement('#collect-status').textContent).toContain('started again');
    expect(requireElement('#collect-status').classList.contains('sr-only')).toBe(false);
    await vi.waitFor(() => expect(api.listArticles).toHaveBeenCalledTimes(2));
  });

  it('refreshes the queue after a completed run without hiding a newer start error', async () => {
    api.startCollect
      .mockResolvedValueOnce({ detail: 'started', run_id: 'collect-1' })
      .mockRejectedValueOnce(new Error('new start failed'));
    api.getCollectStatus.mockResolvedValue({ status: 'succeeded' });

    const ticks: Array<() => Promise<void>> = [];
    const completionTimers: Array<() => void> = [];
    vi.spyOn(window, 'setInterval').mockImplementation((handler) => {
      ticks.push(handler as () => Promise<void>);
      return ticks.length as unknown as ReturnType<typeof window.setInterval>;
    });
    vi.spyOn(window, 'clearInterval').mockImplementation(() => undefined);
    vi.spyOn(window, 'setTimeout').mockImplementation((handler, timeout) => {
      if (timeout === 1200 && typeof handler === 'function') {
        completionTimers.push(handler as () => void);
        return completionTimers.length as unknown as ReturnType<typeof window.setTimeout>;
      }
      return 1 as unknown as ReturnType<typeof window.setTimeout>;
    });

    start();
    await vi.waitFor(() => expect(api.listArticles).toHaveBeenCalled());
    click('#collect-btn');
    await vi.waitFor(() => expect(ticks).toHaveLength(1));
    await ticks[0]();
    expect(completionTimers).toHaveLength(1);

    click('#collect-btn');
    await vi.waitFor(() =>
      expect(requireElement('#collect-status').textContent).toContain(
        'No se pudo iniciar la recopilación: new start failed'
      )
    );

    completionTimers[0]();
    expect(requireElement('#collect-status').textContent).toContain(
      'No se pudo iniciar la recopilación: new start failed'
    );
    expect(requireElement('#collect-status').classList.contains('sr-only')).toBe(false);
    await vi.waitFor(() => expect(api.listArticles).toHaveBeenCalledTimes(2));
  });

  it('blocks stale buttons and shortcuts while a new detail is pending or failed', async () => {
    const second = deferred<ReturnType<typeof article>>();
    api.getArticle.mockImplementation(async (id: number) =>
      id === 2 ? second.promise : article(1)
    );
    start();
    await vi.waitFor(() => expect(detail().textContent).toContain('Article 1'));
    const oldButton = requireElement<HTMLButtonElement>('[data-action="audit-pass"]', detail());
    click('[data-id="2"]');
    expect(detail().textContent).toContain('Cargando');
    expect(detail().querySelector('[data-action]')).toBeNull();
    oldButton.click();
    key('a');
    key('r');
    key('p');
    second.reject(new Error('fixture failure'));
    await vi.waitFor(() => expect(detail().textContent).toContain('No se pudo cargar'));
    key('a');
    expect(api.updateAuditStatus).not.toHaveBeenCalled();
    expect(api.rejectArticle).not.toHaveBeenCalled();
    expect(api.startPublish).not.toHaveBeenCalled();
  });

  it('discards older results even when the same article is selected again', async () => {
    const old = deferred<ReturnType<typeof article>>();
    api.getArticle.mockReturnValueOnce(old.promise);
    start();
    await vi.waitFor(() => expect(api.getArticle).toHaveBeenCalledWith(1));
    click('[data-id="2"]');
    click('[data-id="1"]');
    await vi.waitFor(() => expect(detail().textContent).toContain('Article 1'));
    old.resolve(article(1, 'Stale title'));
    await old.promise;
    expect(detail().textContent).not.toContain('Stale title');
  });

  it('ignores stale mutation results and performs a valid action on the active article', async () => {
    const audit = deferred<{ status: string; detail: string }>();
    api.updateAuditStatus.mockReturnValueOnce(audit.promise);
    start();
    await vi.waitFor(() => expect(detail().textContent).toContain('Article 1'));
    key('a');
    expect(api.updateAuditStatus).toHaveBeenCalledWith(1, 'passed');
    click('[data-id="2"]');
    await vi.waitFor(() => expect(detail().textContent).toContain('Article 2'));
    audit.resolve({ status: 'ok', detail: 'Stale audit' });
    await audit.promise;
    expect(detail().textContent).not.toContain('passed');
    expect(document.getElementById('toast')?.textContent).not.toContain('Stale audit');
    click('[data-action="audit-fail"]');
    expect(api.updateAuditStatus).toHaveBeenLastCalledWith(2, 'failed');
  });

  it('adopts only the latest filter and deduplicates concurrent requests for its cursor', async () => {
    const old = deferred<ReturnType<typeof page>>();
    const more = deferred<ReturnType<typeof page>>();
    api.listArticles
      .mockReturnValueOnce(old.promise)
      .mockResolvedValueOnce(page([article(2)], 'rejected-next'))
      .mockReturnValueOnce(more.promise);
    start();
    const rejected = Array.from(
      document.querySelectorAll<HTMLButtonElement>('#status-filter button')
    ).find((button) => button.textContent === 'Rechazados');
    ok(rejected, 'Missing rejected status option');
    rejected.click();
    await vi.waitFor(() => expect(queue().textContent).toContain('Article 2'));
    old.resolve(page([article(1)], 'ready-next'));
    await old.promise;
    expect(queue().textContent).not.toContain('Article 1');
    click('#load-more');
    click('#load-more');
    expect(api.listArticles.mock.calls).toEqual([
      ['publishable', null, 20, false],
      ['rejected', null, 20, false],
      ['rejected', 'rejected-next', 20, false],
    ]);
    more.resolve(page([article(3)]));
    await vi.waitFor(() => expect(queue().querySelectorAll('[data-id="3"]')).toHaveLength(1));
  });

  it('reloads on first login and ignores shortcuts while gated, editing, or modified', async () => {
    const gate = requireElement('#auth-gate');
    api.listArticles.mockRejectedValueOnce(
      Object.assign(new Error('Login'), { name: 'AuthError' })
    );
    start();
    await vi.waitFor(() => expect(gate.classList.contains('hidden')).toBe(false));
    gate.classList.add('hidden');
    window.dispatchEvent(new CustomEvent('auth:ready'));
    await vi.waitFor(() => expect(detail().textContent).toContain('Article 1'));
    for (const init of [
      { metaKey: true },
      { ctrlKey: true },
      { altKey: true },
      { shiftKey: true },
      { repeat: true },
    ]) {
      expect(key('a', init).defaultPrevented).toBe(false);
    }
    const editor = document.createElement('div');
    editor.contentEditable = 'true';
    document.body.appendChild(editor);
    key('a', {}, editor);
    gate.classList.remove('hidden');
    key('a');
    click('[data-action="audit-pass"]');
    expect(api.updateAuditStatus).not.toHaveBeenCalled();
    expect(api.listArticles).toHaveBeenCalledTimes(2);
  });
});
