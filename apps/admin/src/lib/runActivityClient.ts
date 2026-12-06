/** Backend-backed run history and detail view owned by /triage. */

import {
  AuthError,
  clearToken,
  getCollectStatus,
  getPublishStatus,
  listAdminRuns,
  showAuthGate,
} from './api';
import {
  PUBLISH_PHASES,
  collectPhaseLabel,
  collectStepLabel,
  formatDuration,
  parseServerTime,
  publicationStepLabel,
} from './publishProgress';
import type { AdminCollectStatus, AdminPublishStatus, AdminRunHistoryItem } from './types';

type RunDetail = AdminCollectStatus | AdminPublishStatus;
type RunFilter = 'all' | 'collection' | 'publication';

export interface RunActivityDependencies {
  listRuns: typeof listAdminRuns;
  collectStatus: typeof getCollectStatus;
  publishStatus: typeof getPublishStatus;
}

const DEFAULT_DEPENDENCIES: RunActivityDependencies = {
  listRuns: listAdminRuns,
  collectStatus: getCollectStatus,
  publishStatus: getPublishStatus,
};

const STATUS_LABELS: Record<string, string> = {
  queued: 'En cola',
  running: 'En curso',
  succeeded: 'Completada',
  failed: 'Fallida',
  cancelled: 'Cancelada',
  interrupted: 'Interrumpida',
  waiting_for_image: 'Esperando imagen',
};

const SUMMARY_LABELS: Record<string, string> = {
  sources_processed: 'Fuentes procesadas',
  articles_collected: 'Artículos recolectados',
  articles_scored: 'Artículos evaluados',
  selected_count: 'Artículos seleccionados',
  exported_count: 'Artículos exportados',
  processed_count: 'Artículos procesados',
  editorial_completed_count: 'Artículos editados',
  waiting_for_image_count: 'Esperando imagen',
  failure_class: 'Tipo de fallo',
  final_slug: 'Identificador publicado',
};

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className = '',
  text = ''
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function localTime(value: string | null | undefined, includeSeconds = false): string {
  const timestamp = parseServerTime(value);
  if (timestamp === null) return 'Hora no disponible';
  return new Intl.DateTimeFormat('es-CL', {
    dateStyle: 'medium',
    timeStyle: includeSeconds ? 'medium' : 'short',
  }).format(timestamp);
}

function runTypeLabel(type: AdminRunHistoryItem['run_type']): string {
  return type === 'collection' ? 'Recolección' : 'Publicación';
}

function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? 'Estado desconocido';
}

function phaseLabel(runType: AdminRunHistoryItem['run_type'], progress: RunDetail['progress']) {
  if (!progress) return '';
  if (runType === 'collection') return collectPhaseLabel(progress.phase_key);
  const phase =
    typeof progress.phase_index === 'number' ? PUBLISH_PHASES[progress.phase_index] : null;
  return phase?.label ?? progress.phase_key ?? '';
}

function stepLabel(runType: AdminRunHistoryItem['run_type'], stepKey: string | null | undefined) {
  if (!stepKey) return '';
  return runType === 'collection'
    ? collectStepLabel(stepKey) || stepKey
    : publicationStepLabel(stepKey) || stepKey;
}

function describeEvent(
  runType: AdminRunHistoryItem['run_type'],
  event: NonNullable<RunDetail['progress_events']>[number],
  previousStages: string[] = []
): string {
  const parts: string[] = [];
  const phase = phaseLabel(runType, event);
  const step = stepLabel(runType, event.step_key);
  if (phase) parts.push(phase);
  if (step && step !== phase) parts.push(step);
  if (runType === 'publication' && event.stages?.length) {
    const addedStages = event.stages.filter((stage, index) => previousStages[index] !== stage);
    if (addedStages.length) {
      parts.push(
        `Etapas registradas: ${addedStages.map((stage) => stepLabel(runType, stage)).join(', ')}`
      );
    }
  }
  const outcome =
    event.step_status === 'completed'
      ? 'Completado'
      : event.step_status === 'failed'
        ? 'Falló'
        : event.step_status === 'running'
          ? 'En curso'
          : 'Actualización';
  if (
    event.item_count &&
    event.item_count > 1 &&
    event.item_index !== null &&
    event.item_index !== undefined
  ) {
    parts.push(`Artículo ${event.item_index + 1} de ${event.item_count}`);
  }
  parts.push(outcome);
  return parts.join(' · ');
}

function durationLabel(run: AdminRunHistoryItem, detail: RunDetail | null): string {
  const started = parseServerTime(detail?.started_at ?? run.started_at);
  if (started === null) return 'Duración no disponible';
  const finished = parseServerTime(detail?.finished_at ?? run.finished_at) ?? Date.now();
  return formatDuration((finished - started) / 1000);
}

function appendSummary(container: HTMLElement, run: AdminRunHistoryItem, detail: RunDetail): void {
  const summary = detail.summary ?? {};
  const keys =
    run.run_type === 'collection'
      ? [
          'sources_processed',
          'articles_collected',
          'articles_scored',
          'selected_count',
          'exported_count',
        ]
      : [
          'processed_count',
          'editorial_completed_count',
          'waiting_for_image_count',
          'failure_class',
          'final_slug',
        ];
  const entries = keys
    .filter(
      (key) => Object.hasOwn(summary, key) && summary[key] !== null && summary[key] !== undefined
    )
    .map((key) => [SUMMARY_LABELS[key], summary[key]] as const);

  if (run.run_type === 'publication' && typeof (detail as AdminPublishStatus).pr_url === 'string') {
    const prUrl = (detail as AdminPublishStatus).pr_url;
    if (prUrl) {
      try {
        if (new URL(prUrl).protocol === 'https:') {
          const link = element(
            'a',
            'font-medium text-amber-300 underline decoration-amber-500/40 underline-offset-2 hover:text-amber-200',
            'Abrir pull request'
          );
          link.href = prUrl;
          link.target = '_blank';
          link.rel = 'noreferrer';
          container.append(link);
        }
      } catch {
        // An invalid backend URL stays plain text and is never used as a link.
      }
    }
  }

  if (entries.length === 0 && !container.childElementCount) {
    container.append(
      element(
        'p',
        'text-xs text-ink-500',
        'El backend no devolvió métricas adicionales para esta ejecución.'
      )
    );
    return;
  }
  if (!entries.length) return;

  const list = element('dl', 'mt-2 grid grid-cols-2 gap-x-4 gap-y-2');
  for (const [label, value] of entries) {
    const row = element('div', 'min-w-0');
    row.append(element('dt', 'data-label text-[9px]', label));
    row.append(element('dd', 'mt-0.5 truncate text-xs text-ink-200', String(value)));
    list.append(row);
  }
  container.append(list);
}

export function mountRunActivityPanel(
  root: HTMLElement,
  dependencies: RunActivityDependencies = DEFAULT_DEPENDENCIES
): () => void {
  const listNode = root.querySelector<HTMLElement>('#run-activity-list');
  const detailNode = root.querySelector<HTMLElement>('#run-activity-detail');
  const countNode = root.querySelector<HTMLElement>('#run-activity-count');
  const messageNode = root.querySelector<HTMLElement>('#run-activity-message');
  const syncNode = root.querySelector<HTMLElement>('#run-activity-sync');
  const detailStatusNode = root.querySelector<HTMLElement>('#run-activity-detail-status');
  const refreshButton = root.querySelector<HTMLButtonElement>('#run-activity-refresh');
  const filtersNode = root.querySelector<HTMLElement>('#run-activity-filters');
  if (
    !listNode ||
    !detailNode ||
    !countNode ||
    !messageNode ||
    !syncNode ||
    !refreshButton ||
    !filtersNode
  ) {
    return () => undefined;
  }

  let filter: RunFilter = 'all';
  let runs: AdminRunHistoryItem[] = [];
  let selectedId: string | null = null;
  let selectedDetail: RunDetail | null = null;
  let detailError: string | null = null;
  let latestReadAt: number | null = null;
  let lastAnnouncement = '';
  let listBusy = false;
  let detailBusy = false;
  let detailRefreshQueued = false;
  let disposed = false;

  function setMessage(text: string, tone: 'warning' | 'error' = 'warning'): void {
    messageNode!.textContent = text;
    messageNode!.classList.toggle('hidden', text.length === 0);
    messageNode!.className = `mt-3 rounded-lg border px-3 py-2 text-xs ${
      tone === 'error'
        ? 'border-red-500/30 bg-red-500/5 text-red-300'
        : 'border-amber-500/25 bg-amber-500/5 text-amber-200'
    }${text.length === 0 ? ' hidden' : ''}`;
  }

  function renderList(): void {
    listNode!.replaceChildren();
    listNode!.setAttribute('aria-busy', String(listBusy));
    countNode!.textContent = runs.length === 1 ? '1 registro' : `${runs.length} registros`;
    if (runs.length === 0) {
      const text = listBusy
        ? 'Consultando ejecuciones…'
        : latestReadAt === null
          ? 'No hay una lectura disponible todavía.'
          : 'Aún no hay ejecuciones registradas.';
      listNode!.append(element('p', 'px-2 py-5 text-sm text-ink-500', text));
      return;
    }

    for (const run of runs) {
      const selected = run.run_id === selectedId;
      const button = element(
        'button',
        `w-full rounded-lg border px-3 py-2.5 text-left transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-500 ${
          selected
            ? 'border-amber-500/40 bg-ink-800'
            : 'border-transparent hover:border-ink-700 hover:bg-ink-850/70'
        }`
      );
      button.type = 'button';
      button.setAttribute('aria-pressed', String(selected));
      button.setAttribute(
        'aria-label',
        `${runTypeLabel(run.run_type)}, ${statusLabel(run.status)}, ${localTime(run.started_at)}`
      );
      button.addEventListener('click', () => {
        selectedId = run.run_id;
        selectedDetail = null;
        detailError = null;
        renderList();
        renderDetail();
        void refreshDetail();
      });

      const top = element('div', 'flex items-center justify-between gap-2');
      top.append(
        element('span', 'text-xs font-semibold text-paper-100', runTypeLabel(run.run_type))
      );
      const statusClass = run.active
        ? 'border-emerald-500/25 bg-emerald-500/10 text-emerald-300'
        : run.status === 'failed' || run.status === 'interrupted'
          ? 'border-red-500/25 bg-red-500/10 text-red-300'
          : run.status === 'waiting_for_image'
            ? 'border-amber-500/25 bg-amber-500/10 text-amber-200'
            : 'border-ink-700 bg-ink-900 text-ink-300';
      top.append(
        element(
          'span',
          `shrink-0 rounded-full border px-2 py-0.5 font-mono text-[9px] ${statusClass}`,
          statusLabel(run.status)
        )
      );
      button.append(top);

      const when = element(
        'span',
        'mt-1.5 block font-mono text-[10px] text-ink-500',
        localTime(run.started_at)
      );
      button.append(when);
      const progress = run.progress;
      const currentStep = stepLabel(run.run_type, progress?.step_key);
      if (currentStep && run.active) {
        button.append(element('span', 'mt-1 block truncate text-[11px] text-ink-400', currentStep));
      }
      listNode!.append(button);
    }
  }

  function emptyDetail(): HTMLElement {
    const empty = element(
      'div',
      'flex min-h-[17rem] flex-col items-center justify-center text-center'
    );
    empty.append(
      element(
        'div',
        'display-title text-xl text-ink-300',
        runs.length ? 'Selecciona una ejecución' : 'Sin actividad registrada'
      )
    );
    empty.append(
      element(
        'p',
        'mt-2 max-w-sm text-sm text-ink-500',
        runs.length
          ? 'Elige una recolección o publicación para ver su estado, resultado e historial de pasos.'
          : 'Cuando el backend ejecute una recolección o publicación, aparecerá aquí con el registro que haya guardado.'
      )
    );
    return empty;
  }

  function announceRun(
    run: AdminRunHistoryItem,
    detail: RunDetail | null,
    effectiveStatus: string,
    isActive: boolean
  ): void {
    if (!detailStatusNode) return;
    const progress = detail?.progress ?? run.progress;
    const currentStep = isActive ? stepLabel(run.run_type, progress?.step_key) : '';
    const announcement = `${runTypeLabel(run.run_type)} ${run.run_id}: ${statusLabel(effectiveStatus)}${currentStep ? `, ${currentStep}` : ''}`;
    if (announcement !== lastAnnouncement) {
      detailStatusNode.textContent = announcement;
      lastAnnouncement = announcement;
    }
  }

  function stateBadgeClass(effectiveStatus: string, isActive: boolean): string {
    if (isActive) return 'border-emerald-500/25 bg-emerald-500/10 text-emerald-300';
    if (effectiveStatus === 'failed' || effectiveStatus === 'interrupted') {
      return 'border-red-500/25 bg-red-500/10 text-red-300';
    }
    if (effectiveStatus === 'waiting_for_image') {
      return 'border-amber-500/25 bg-amber-500/10 text-amber-200';
    }
    return 'border-ink-700 text-ink-300';
  }

  function detailHeader(
    run: AdminRunHistoryItem,
    detail: RunDetail | null,
    effectiveStatus: string,
    isActive: boolean
  ): HTMLElement {
    const header = element('div', 'flex flex-wrap items-start justify-between gap-3');
    const heading = element('div', 'min-w-0');
    heading.append(
      element(
        'div',
        'data-label text-amber-400/80',
        `${runTypeLabel(run.run_type)} · ${statusLabel(effectiveStatus)}`
      )
    );
    heading.append(
      element('h3', 'mt-1 break-all font-mono text-sm text-paper-100', `Ejecución ${run.run_id}`)
    );
    const startTime = detail?.started_at ?? run.started_at;
    heading.append(
      element(
        'p',
        'mt-1 text-xs text-ink-500',
        `Inició ${localTime(startTime)} · Duración ${durationLabel(run, detail)}`
      )
    );
    header.append(heading);
    header.append(
      element(
        'span',
        `rounded-full border px-2.5 py-1 font-mono text-[10px] ${stateBadgeClass(effectiveStatus, isActive)}`,
        statusLabel(effectiveStatus)
      )
    );
    return header;
  }

  function currentStepSection(
    run: AdminRunHistoryItem,
    progress: NonNullable<AdminRunHistoryItem['progress']>
  ): HTMLElement {
    const current = element(
      'div',
      'mt-4 rounded-lg border border-amber-500/20 bg-amber-500/5 px-3 py-2.5'
    );
    current.append(
      element('div', 'data-label text-amber-300/80', 'PASO ACTUAL REPORTADO POR EL BACKEND')
    );
    const currentLabel = [
      phaseLabel(run.run_type, progress),
      stepLabel(run.run_type, progress.step_key),
    ]
      .filter((value, index, values) => value && values.indexOf(value) === index)
      .join(' · ');
    current.append(
      element(
        'p',
        'mt-1 text-sm font-medium text-amber-100',
        currentLabel || 'Esperando detalle de fase'
      )
    );
    if (progress.updated_at) {
      current.append(
        element(
          'p',
          'mt-1 font-mono text-[10px] text-ink-500',
          `Señal recibida ${localTime(progress.updated_at, true)}`
        )
      );
    }
    return current;
  }

  function resultSection(
    run: AdminRunHistoryItem,
    detail: RunDetail | null,
    effectiveStatus: string
  ): HTMLElement {
    const section = element('section', 'mt-4 border-t border-ink-800 pt-3');
    section.append(
      element(
        'h4',
        'data-label',
        effectiveStatus === 'failed' ? 'ERROR REGISTRADO' : 'RESULTADO DEL BACKEND'
      )
    );
    const errorText = detail?.error ?? run.error;
    if (errorText) {
      section.append(
        element(
          'p',
          'mt-2 whitespace-pre-wrap break-words rounded-lg border border-red-500/20 bg-red-500/5 p-3 text-xs leading-relaxed text-red-200',
          errorText
        )
      );
    } else if (detail) {
      appendSummary(section, run, detail);
    } else {
      section.append(element('p', 'mt-2 text-xs text-ink-500', 'Consultando el resumen guardado…'));
    }
    return section;
  }

  function noEventsMessage(
    run: AdminRunHistoryItem,
    detail: RunDetail | null,
    isActive: boolean
  ): string {
    if (!detail) return 'Consultando el historial de esta ejecución…';
    if (run.event_count > 0) {
      return `El listado indica ${run.event_count} señales, pero el detalle no devolvió esos eventos. Actualiza para volver a consultar.`;
    }
    if (isActive)
      return 'El backend todavía no ha guardado una señal de progreso para esta ejecución.';
    return 'El historial por pasos no se registró para esta ejecución; no se reconstruyen eventos anteriores.';
  }

  function eventItem(
    run: AdminRunHistoryItem,
    event: NonNullable<RunDetail['progress_events']>[number],
    previousStages: string[],
    isLast: boolean
  ): HTMLElement {
    const item = element('li', 'relative flex gap-3 pb-3');
    if (!isLast) {
      const line = element('span', 'absolute left-[5px] top-3 h-full w-px bg-ink-800');
      line.setAttribute('aria-hidden', 'true');
      item.append(line);
    }
    const marker = element(
      'span',
      'relative z-10 mt-1.5 size-2.5 shrink-0 rounded-full border border-amber-500/50 bg-ink-900'
    );
    marker.setAttribute('aria-hidden', 'true');
    item.append(marker);
    const copy = element('div', 'min-w-0');
    copy.append(
      element(
        'p',
        'text-xs leading-relaxed text-ink-200',
        describeEvent(run.run_type, event, previousStages)
      )
    );
    copy.append(
      element(
        'time',
        'mt-0.5 block font-mono text-[10px] text-ink-500',
        localTime(event.recorded_at, true)
      )
    );
    item.append(copy);
    return item;
  }

  function timelineSection(
    run: AdminRunHistoryItem,
    detail: RunDetail | null,
    isActive: boolean
  ): HTMLElement {
    const timeline = element('section', 'mt-4 border-t border-ink-800 pt-3');
    const truncated = Boolean(run.events_truncated || detail?.events_truncated);
    const timelineHeader = element('div', 'flex flex-wrap items-center justify-between gap-2');
    timelineHeader.append(element('h4', 'data-label', 'REGISTRO DE ACTIVIDAD'));
    if (truncated) {
      timelineHeader.append(
        element('span', 'font-mono text-[9px] text-amber-300', 'Historial limitado')
      );
    }
    timeline.append(timelineHeader);

    const events = detail?.progress_events ?? [];
    if (events.length === 0) {
      timeline.append(
        element(
          'p',
          'mt-2 rounded-lg border border-ink-800 bg-ink-900/50 p-3 text-xs leading-relaxed text-ink-400',
          noEventsMessage(run, detail, isActive)
        )
      );
    } else {
      if (truncated) {
        timeline.append(
          element(
            'p',
            'mt-2 text-[10px] text-amber-300/80',
            'Se muestran las señales más recientes; el backend omitió las anteriores al alcanzar el límite de almacenamiento.'
          )
        );
      }
      const list = element('ol', 'mt-3 space-y-0');
      let previousStages: string[] = [];
      for (const [index, event] of events.entries()) {
        list.append(eventItem(run, event, previousStages, index === events.length - 1));
        previousStages = event.stages ?? [];
      }
      timeline.append(list);
    }
    if (detailError) {
      timeline.append(element('p', 'mt-2 text-xs text-amber-300', detailError));
    }
    return timeline;
  }

  function renderDetail(): void {
    detailNode!.replaceChildren();
    const run = runs.find((item) => item.run_id === selectedId);
    if (!run) {
      if (detailStatusNode) {
        detailStatusNode.textContent = '';
        lastAnnouncement = '';
      }
      detailNode!.append(emptyDetail());
      return;
    }
    const detail = selectedDetail?.run_id === run.run_id ? selectedDetail : null;
    const effectiveStatus = detail?.status ?? run.status;
    const isActive = detail?.active ?? run.active;
    announceRun(run, detail, effectiveStatus, isActive);
    detailNode!.append(detailHeader(run, detail, effectiveStatus, isActive));
    const progress = detail?.progress ?? run.progress;
    if (isActive && progress) detailNode!.append(currentStepSection(run, progress));
    detailNode!.append(resultSection(run, detail, effectiveStatus));
    detailNode!.append(timelineSection(run, detail, isActive));
  }

  function showAuthError(error: unknown): boolean {
    if (!(error instanceof AuthError)) return false;
    clearToken();
    showAuthGate();
    setMessage(
      'La sesión ya no tiene acceso al backend. Ingresa la clave administrativa para volver a consultar.',
      'error'
    );
    return true;
  }

  async function refreshDetail(): Promise<void> {
    const run = runs.find((item) => item.run_id === selectedId);
    if (!run || disposed) return;
    if (detailBusy) {
      detailRefreshQueued = true;
      return;
    }
    detailBusy = true;
    const requestedId = run.run_id;
    detailError = null;
    try {
      const response =
        run.run_type === 'collection'
          ? await dependencies.collectStatus(requestedId)
          : await dependencies.publishStatus(requestedId);
      if (disposed || selectedId !== requestedId) return;
      selectedDetail = response;
      detailError = null;
      if (messageNode!.textContent?.includes('No se pudo consultar el detalle')) setMessage('');
    } catch (error) {
      if (showAuthError(error)) return;
      if (selectedId === requestedId) {
        detailError =
          'No se pudo consultar el detalle actualizado. Se conserva el último registro disponible.';
        setMessage(detailError, 'warning');
      }
    } finally {
      detailBusy = false;
      if (!disposed && selectedId === requestedId) renderDetail();
      if (!disposed && detailRefreshQueued) {
        detailRefreshQueued = false;
        void refreshDetail();
      }
    }
  }

  async function refreshList(): Promise<void> {
    if (listBusy || disposed) return;
    listBusy = true;
    refreshButton!.disabled = true;
    syncNode!.textContent =
      latestReadAt === null
        ? 'Consultando backend…'
        : `Actualizando · última lectura ${localTime(new Date(latestReadAt).toISOString(), true)}`;
    renderList();
    try {
      const response = await dependencies.listRuns(filter === 'all' ? undefined : filter, 20);
      if (disposed) return;
      runs = response.runs ?? [];
      latestReadAt = Date.now();
      syncNode!.textContent = `Backend consultado ${localTime(new Date(latestReadAt).toISOString(), true)}`;
      setMessage('');
      if (!runs.some((run) => run.run_id === selectedId)) {
        selectedId = runs[0]?.run_id ?? null;
        selectedDetail = null;
      }
      renderList();
      renderDetail();
      if (selectedId) void refreshDetail();
    } catch (error) {
      if (showAuthError(error)) return;
      const hasPreviousRead = latestReadAt !== null;
      setMessage(
        hasPreviousRead
          ? 'No se pudo actualizar el historial. Los registros visibles provienen de la última lectura correcta.'
          : 'No se pudo consultar el historial. Comprueba el estado del backend y vuelve a intentar.',
        'error'
      );
      syncNode!.textContent =
        latestReadAt === null
          ? 'Sin lectura correcta del historial'
          : `Lectura desactualizada · ${localTime(new Date(latestReadAt).toISOString(), true)}`;
      if (selectedId) {
        detailError = 'No se pudo actualizar el detalle de esta ejecución.';
        renderDetail();
      }
    } finally {
      listBusy = false;
      refreshButton!.disabled = false;
      renderList();
    }
  }

  const onRefresh = () => void refreshList();
  const onFilter = (event: Event) => {
    const target = event.target;
    if (!(target instanceof HTMLButtonElement)) return;
    const nextFilter = target.dataset.filter;
    if (nextFilter !== 'all' && nextFilter !== 'collection' && nextFilter !== 'publication') return;
    if (nextFilter === filter) return;
    filter = nextFilter;
    selectedId = null;
    selectedDetail = null;
    runs = [];
    latestReadAt = null;
    filtersNode!.querySelectorAll<HTMLButtonElement>('[data-filter]').forEach((button) => {
      const active = button === target;
      button.classList.toggle('is-active', active);
      button.setAttribute('aria-pressed', String(active));
    });
    setMessage('');
    renderList();
    renderDetail();
    void refreshList();
  };

  refreshButton.addEventListener('click', onRefresh);
  filtersNode.addEventListener('click', onFilter);
  void refreshList();
  const listTimer = window.setInterval(() => void refreshList(), 15_000);
  const detailTimer = window.setInterval(() => {
    const selected = runs.find((run) => run.run_id === selectedId);
    if (selected?.active) void refreshDetail();
  }, 3_000);

  return () => {
    disposed = true;
    window.clearInterval(listTimer);
    window.clearInterval(detailTimer);
    refreshButton.removeEventListener('click', onRefresh);
    filtersNode.removeEventListener('click', onFilter);
  };
}
