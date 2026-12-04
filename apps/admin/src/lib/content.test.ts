import { ok } from 'node:assert/strict';
import { runInThisContext } from 'node:vm';
import ts from 'typescript';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import pageSource from '../pages/content.astro?raw';

const script = pageSource.split('<script>')[1].split('</script>')[0];
const markup = pageSource.split('<AuthGate>')[1].split('</AuthGate>')[0];
const transpiledScript = ts.transpileModule(script, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const mount = runInThisContext('(function (require, exports) {' + transpiledScript + '})', {
  filename: 'content.astro:test-script',
});

type ContentArticle = {
  refinery_id: string | null;
  file_name: string;
  title: string;
  modified_at: string;
};

const api = {
  bulkResetContent: vi.fn(),
  clearToken: vi.fn(),
  getContent: vi.fn(),
  showAuthGate: vi.fn(),
  unpublishArticle: vi.fn(),
};

function article(id: number, refineryId: string | null = 'refinery-' + id): ContentArticle {
  return {
    refinery_id: refineryId,
    file_name: 'article-' + id + '.md',
    title: 'Artículo ' + id,
    modified_at: '2026-12-04T10:00:00Z',
  };
}

function start() {
  mount((name: string) => {
    if (name === '../lib/api') return api;
    throw new Error('Unexpected script import: ' + name);
  }, {});
}

function requireElement<T extends HTMLElement>(selector: string, parent: ParentNode = document): T {
  const element = parent.querySelector<T>(selector);
  ok(element, 'Missing fixture element ' + selector);
  return element;
}

function change(element: HTMLInputElement) {
  element.dispatchEvent(new window.Event('change', { bubbles: true }));
}

function setArticles(articles: ContentArticle[]) {
  api.getContent.mockResolvedValue({
    source_label: 'CMS',
    freshness_label: 'Actualizado',
    articles,
  });
}

describe('published content reset selection', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    const fixture = new DOMParser().parseFromString(markup, 'text/html');
    document.body.replaceChildren(...Array.from(fixture.body.childNodes));
    Object.defineProperty(window, 'confirm', {
      configurable: true,
      value: vi.fn(() => true),
    });
  });

  afterEach(() => {
    vi.restoreAllMocks();
    Reflect.deleteProperty(window, 'confirm');
    document.body.replaceChildren();
  });

  it('disables reset controls for rows without a refinery ID', async () => {
    setArticles([article(1, null)]);
    start();
    await vi.waitFor(() => expect(document.querySelector('.row-check')).not.toBeNull());

    const checkbox = requireElement<HTMLInputElement>('.row-check');
    const unpublish = requireElement<HTMLButtonElement>('[data-unpublish]');

    expect(checkbox.disabled).toBe(true);
    expect(checkbox.title).toBe('Requiere refinery_id para despublicar desde el panel');
    expect(unpublish.disabled).toBe(true);
    expect(unpublish.title).toBe(checkbox.title);
    expect(requireElement('#rows').textContent).toContain('Requiere ID de refinería');
    expect(requireElement<HTMLInputElement>('#select-all').disabled).toBe(true);
  });

  it('selects only eligible rows up to five and rejects an additional manual choice', async () => {
    setArticles([...Array.from({ length: 7 }, (_, index) => article(index + 1)), article(8, null)]);
    start();
    await vi.waitFor(() => expect(document.querySelectorAll('.row-check')).toHaveLength(8));

    const selectAll = requireElement<HTMLInputElement>('#select-all');
    const initialCheckboxes = [...document.querySelectorAll<HTMLInputElement>('.row-check')];
    expect(initialCheckboxes.map((checkbox) => checkbox.dataset.resettable)).toEqual([
      'true',
      'true',
      'true',
      'true',
      'true',
      'true',
      'true',
      'false',
    ]);
    expect(selectAll.disabled).toBe(false);
    selectAll.checked = true;
    change(selectAll);

    const checkboxes = [...document.querySelectorAll<HTMLInputElement>('.row-check')];
    expect(checkboxes.map((checkbox) => checkbox.checked)).toEqual([
      true,
      true,
      true,
      true,
      true,
      false,
      false,
      false,
    ]);
    expect(checkboxes[7].disabled).toBe(true);
    expect(selectAll.indeterminate).toBe(true);
    expect(requireElement('#toast').textContent).toContain('Se seleccionaron 5 de 7');

    selectAll.click();
    expect(checkboxes.map((checkbox) => checkbox.checked)).toEqual([
      false,
      false,
      false,
      false,
      false,
      false,
      false,
      false,
    ]);
    expect(requireElement('#bulk-count').textContent).toBe('0');

    selectAll.checked = true;
    change(selectAll);

    checkboxes[5].checked = true;
    change(checkboxes[5]);
    expect(checkboxes[5].checked).toBe(false);
    expect(requireElement('#bulk-count').textContent).toBe('5');
    expect(requireElement('#toast').textContent).toContain('hasta 5 artículos');
  });

  it('clears only successes and keeps failed or unprocessed IDs visible and selected', async () => {
    setArticles([article(1), article(2), article(3)]);
    api.bulkResetContent.mockResolvedValue({
      summary: '1 succeeded, 1 failed, 1 not processed',
      succeeded: ['refinery-1'],
      failed: [{ refinery_id: 'refinery-2', error: 'No existe en el CMS' }],
      not_processed: ['refinery-3'],
      cap_note: 'El servidor aplicó el límite del lote.',
    });
    start();
    await vi.waitFor(() => expect(document.querySelectorAll('.row-check')).toHaveLength(3));

    const selectAll = requireElement<HTMLInputElement>('#select-all');
    selectAll.checked = true;
    change(selectAll);
    expect(
      [...document.querySelectorAll<HTMLInputElement>('.row-check')].map((cb) => cb.checked)
    ).toEqual([true, true, true]);
    expect(requireElement('#bulk-count').textContent).toBe('3');
    const bulkButton = requireElement<HTMLButtonElement>('#bulk-reset');
    expect(bulkButton.disabled).toBe(false);
    bulkButton.click();
    expect(window.confirm).toHaveBeenCalled();
    await vi.waitFor(() =>
      expect(api.bulkResetContent).toHaveBeenCalledWith(['refinery-1', 'refinery-2', 'refinery-3'])
    );
    await vi.waitFor(() =>
      expect(requireElement('#bulk-result-summary').textContent).toBe(
        '1 succeeded, 1 failed, 1 not processed'
      )
    );

    const checkboxes = [...document.querySelectorAll<HTMLInputElement>('.row-check')];
    expect(checkboxes.map((checkbox) => checkbox.checked)).toEqual([false, true, true]);
    expect(requireElement('#bulk-count').textContent).toBe('2');
    expect(requireElement('#bulk-result-details').textContent).toContain(
      'refinery-2: No existe en el CMS'
    );
    expect(requireElement('#bulk-result-details').textContent).toContain(
      'refinery-3: no procesado por el límite del lote'
    );
    expect(requireElement('#bulk-result-details').textContent).toContain(
      'El servidor aplicó el límite del lote.'
    );
  });
});
