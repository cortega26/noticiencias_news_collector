import { afterEach, describe, expect, it, vi } from 'vitest';

import { mountRunActivityPanel, type RunActivityDependencies } from './runActivityClient';
import type { AdminCollectStatus, AdminPublishStatus, AdminRunHistoryItem } from './types';

const initialTime = '2026-12-06T12:00:00Z';

function panelFixture(): HTMLElement {
  document.body.innerHTML = `
    <section id="run-activity-panel">
      <button id="run-activity-refresh" type="button"></button>
      <div id="run-activity-filters">
        <button type="button" data-filter="all" aria-pressed="true"></button>
        <button type="button" data-filter="collection" aria-pressed="false"></button>
        <button type="button" data-filter="publication" aria-pressed="false"></button>
      </div>
      <p id="run-activity-sync"></p>
      <p id="run-activity-message" class="hidden"></p>
      <p id="run-activity-detail-status" role="status" aria-live="polite"></p>
      <span id="run-activity-count"></span>
      <div id="run-activity-list"></div>
      <article id="run-activity-detail"></article>
    </section>`;
  return document.getElementById('run-activity-panel')!;
}

function run(overrides: Partial<AdminRunHistoryItem> = {}): AdminRunHistoryItem {
  return {
    run_id: 'collection-12',
    run_type: 'collection',
    status: 'succeeded',
    started_at: initialTime,
    active: false,
    event_count: 0,
    events_truncated: false,
    ...overrides,
  };
}

function collectStatus(overrides: Partial<AdminCollectStatus> = {}): AdminCollectStatus {
  return {
    run_id: 'collection-12',
    status: 'succeeded',
    active: false,
    started_at: initialTime,
    finished_at: '2026-12-06T12:02:00Z',
    summary: { sources_processed: 4 },
    progress_events: [],
    events_truncated: false,
    ...overrides,
  };
}

async function flushUi(): Promise<void> {
  await vi.waitFor(() => {
    expect(document.getElementById('run-activity-sync')?.textContent).not.toContain('Esperando');
  });
}

afterEach(() => {
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

describe('run activity panel', () => {
  it('loads saved run detail and renders the backend event timeline', async () => {
    const selected = run({
      run_id: 'publication-24',
      run_type: 'publication',
      status: 'running',
      active: true,
      event_count: 1,
      progress: { phase_key: 'editor', phase_index: 1, step_key: 'editor_refinement' },
    });
    const dependencies: RunActivityDependencies = {
      listRuns: vi.fn(async () => ({ runs: [selected], generated_at: initialTime, limit: 20 })),
      collectStatus: vi.fn(async () => collectStatus()),
      publishStatus: vi.fn(async (): Promise<AdminPublishStatus> => ({
        run_id: 'publication-24',
        status: 'running',
        active: true,
        editorial_completed_count: 0,
        waiting_for_image_count: 0,
        started_at: initialTime,
        progress: {
          phase_key: 'editor',
          phase_index: 1,
          step_key: 'editor_refinement',
          item_index: 0,
          item_count: 1,
        },
        summary: {},
        progress_events: [
          {
            recorded_at: '2026-12-06T12:00:30Z',
            phase_key: 'editor',
            phase_index: 1,
            phase_count: 6,
            step_key: 'editor_refinement',
            step_status: 'running',
            stages: ['image_resolution', 'editor_refinement'],
            item_index: 0,
            item_count: 1,
          },
        ],
        events_truncated: false,
      })),
    };

    const cleanup = mountRunActivityPanel(panelFixture(), dependencies);
    await flushUi();
    await vi.waitFor(() => {
      expect(dependencies.publishStatus).toHaveBeenCalledWith('publication-24');
    });
    await vi.waitFor(() => {
      expect(document.getElementById('run-activity-detail')?.textContent).toContain(
        'Etapas registradas'
      );
    });

    expect(dependencies.listRuns).toHaveBeenCalledWith(undefined, 20);
    expect(dependencies.publishStatus).toHaveBeenCalledWith('publication-24');
    expect(document.getElementById('run-activity-list')?.textContent).toContain('En curso');
    expect(document.getElementById('run-activity-detail')?.textContent).toContain(
      'Editando artículo'
    );
    expect(document.getElementById('run-activity-detail')?.textContent).toContain(
      'REGISTRO DE ACTIVIDAD'
    );
    cleanup();
  });

  it('explains that older completed runs have no reconstructed step history', async () => {
    const dependencies: RunActivityDependencies = {
      listRuns: vi.fn(async () => ({ runs: [run()], generated_at: initialTime, limit: 20 })),
      collectStatus: vi.fn(async () => collectStatus()),
      publishStatus: vi.fn(async (): Promise<AdminPublishStatus> => ({
        run_id: null,
        status: 'queued',
        active: false,
        editorial_completed_count: 0,
        waiting_for_image_count: 0,
        events_truncated: false,
      })),
    };

    const cleanup = mountRunActivityPanel(panelFixture(), dependencies);
    await flushUi();
    await vi.waitFor(() => {
      expect(document.getElementById('run-activity-detail')?.textContent).toContain(
        'no se reconstruyen eventos anteriores'
      );
    });

    expect(document.getElementById('run-activity-detail')?.textContent).toContain(
      'Fuentes procesadas'
    );
    cleanup();
  });

  it('requests filtered history from the backend when a filter is selected', async () => {
    const listRuns = vi.fn(async (type?: 'collection' | 'publication') => ({
      runs: type === 'collection' ? [run()] : [],
      generated_at: initialTime,
      limit: 20,
    }));
    const dependencies: RunActivityDependencies = {
      listRuns,
      collectStatus: vi.fn(async () => collectStatus()),
      publishStatus: vi.fn(async (): Promise<AdminPublishStatus> => ({
        run_id: null,
        status: 'queued',
        active: false,
        editorial_completed_count: 0,
        waiting_for_image_count: 0,
        events_truncated: false,
      })),
    };

    const cleanup = mountRunActivityPanel(panelFixture(), dependencies);
    await flushUi();
    document.querySelector<HTMLButtonElement>('[data-filter="collection"]')!.click();
    await vi.waitFor(() => {
      expect(listRuns).toHaveBeenLastCalledWith('collection', 20);
    });

    expect(document.querySelector('[data-filter="collection"]')?.getAttribute('aria-pressed')).toBe(
      'true'
    );
    cleanup();
  });

  it('retries the newly selected run after the previous detail request settles', async () => {
    const first = run({
      run_id: 'publication-1',
      run_type: 'publication',
      status: 'running',
      active: true,
    });
    const second = run({
      run_id: 'publication-2',
      run_type: 'publication',
      status: 'succeeded',
      active: false,
    });
    let resolveFirst!: (value: AdminPublishStatus) => void;
    const firstRequest = new Promise<AdminPublishStatus>((resolve) => {
      resolveFirst = resolve;
    });
    const publishStatus = vi.fn((runId?: string) =>
      runId === 'publication-1'
        ? firstRequest
        : Promise.resolve({
            run_id: 'publication-2',
            status: 'succeeded' as const,
            active: false,
            editorial_completed_count: 0,
            waiting_for_image_count: 0,
            events_truncated: false,
            progress_events: [],
          })
    );
    const dependencies: RunActivityDependencies = {
      listRuns: vi.fn(async () => ({
        runs: [first, second],
        generated_at: initialTime,
        limit: 20,
      })),
      collectStatus: vi.fn(async () => collectStatus()),
      publishStatus,
    };

    const cleanup = mountRunActivityPanel(panelFixture(), dependencies);
    await vi.waitFor(() => expect(publishStatus).toHaveBeenCalledWith('publication-1'));
    document.querySelector<HTMLButtonElement>('[aria-label^="Publicación, Completada"]')!.click();
    resolveFirst({
      run_id: 'publication-1',
      status: 'running',
      active: true,
      editorial_completed_count: 0,
      waiting_for_image_count: 0,
      events_truncated: false,
      progress_events: [],
    });

    await vi.waitFor(() => {
      expect(publishStatus).toHaveBeenCalledWith('publication-2');
      expect(document.getElementById('run-activity-detail')?.textContent).toContain(
        'Ejecución publication-2'
      );
    });
    cleanup();
  });
});
