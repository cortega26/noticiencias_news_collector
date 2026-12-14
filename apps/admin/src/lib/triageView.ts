import { PUBLISH_PHASES } from './publishProgress';
import { escapeHtml as esc } from './sanitize';
import type { AdminArticleDetail, AdminArticleListItem, ArticleStatus } from './types';

export const STATUSES: ArticleStatus[] = [
  'publishable',
  'validated',
  'pending',
  'publishing',
  'rejected',
  'completed',
];

/** Operator labels for pipeline statuses (values stay API-contract). */
export const STATUS_LABEL: Record<string, string> = {
  publishable: 'Listos',
  validated: 'Recolectadas',
  pending: 'Pendientes',
  publishing: 'Publicando',
  rejected: 'Rechazados',
  completed: 'Completados',
  new: 'Nuevo',
};

export function statusPillClass(s: string | null | undefined): string {
  return `status-pill status-${esc(s ?? 'new')}`;
}

export function statusLabel(s: string | null | undefined): string {
  const key = esc(s ?? 'new');
  return STATUS_LABEL[key] ?? key;
}

export function primarySourceBadge(value: string | null | undefined): string {
  const badges: Record<string, [string, string, string]> = {
    none_found: [
      'bg-red-900/50 text-red-300',
      'Sin fuente primaria',
      'La página de origen no enlaza un estudio, DOI ni institución',
    ],
    fetch_failed: [
      'bg-amber-900/50 text-amber-300',
      'Fuente sin verificar',
      'No se pudo leer la página de origen; se volverá a intentar',
    ],
    unchecked: [
      'bg-ink-800 text-ink-400',
      'Fuente sin revisar',
      'Aún no se buscó la fuente primaria de este artículo',
    ],
  };
  const badge = value ? badges[value] : undefined;
  if (!badge) return '';
  const [cls, label, title] = badge;
  return `<div class="mb-1.5"><span class="rounded px-1.5 py-0.5 font-mono text-[11px] ${cls}" title="${title}">${label}</span></div>`;
}

export function notPublishableReason(
  item: Pick<
    AdminArticleListItem,
    'processing_status' | 'published_url' | 'primary_source_status' | 'covered_by' | 'covered_doi'
  >
): string {
  if (item.covered_by) {
    return `Ya cubierto — el estudio ${item.covered_doi ?? ''} ya está en ${item.covered_by}`;
  }
  if (item.primary_source_status === 'none_found') {
    return 'Sin fuente primaria — la página de origen no enlaza un estudio, DOI ni institución';
  }
  if (item.processing_status === 'publishing') {
    return 'En curso — ya hay una publicación abierta para este artículo';
  }
  if (item.published_url) {
    return 'Ya publicado — verás la URL en el panel de detalle';
  }
  return 'Fuera de la lista actual — busca noticias nuevas o usa Publicar desde URL';
}

export function componentBreakdown(
  scoreComponents: AdminArticleDetail['score_components'] | null | undefined
): Array<[string, number]> {
  if (!scoreComponents) return [];
  return Object.entries(scoreComponents)
    .filter(([, v]) => v != null && Number.isFinite(v))
    .map(([k, v]) => [k, Number(v)] as [string, number])
    .sort((a, b) => b[1] - a[1]);
}

export function renderQueueCardHtml(item: AdminArticleListItem): string {
  return `
        <div class="mb-1.5 flex items-center justify-between gap-2">
          <span class="${statusPillClass(item.processing_status)}">${statusLabel(item.processing_status)}</span>
          <span class="score-chip" title="${item.publishable ? 'Sobre la línea de publicación' : 'Bajo la línea de publicación'}">${item.final_score != null ? item.final_score.toFixed(3) : '—'}</span>
        </div>
        ${primarySourceBadge(item.primary_source_status)}
        ${item.possible_duplicate_of ? `<div class="mb-1.5"><span class="rounded bg-amber-900/50 px-1.5 py-0.5 font-mono text-[11px] text-amber-300" title="El título se parece a la fuente de ${esc(item.possible_duplicate_of)} (similitud ${item.possible_duplicate_score ?? '?'}). Revisa antes de publicar; la publicación diaria lo salta.">¿ya publicado?</span></div>` : ''}
        ${item.similar_group_id ? `<div class="mb-1.5"><span class="rounded bg-indigo-900/50 px-1.5 py-0.5 font-mono text-[11px] text-indigo-300" title="Grupo de casi-duplicados ${esc(item.similar_group_id)} — conserva el mejor, publica uno">≈ similares ×${item.similar_group_size ?? '?'}</span></div>` : ''}
        <div class="font-display text-[15px] leading-snug text-ink-100">${esc(item.title)}</div>
        <div class="mt-1.5 flex items-center gap-2 font-mono text-[11px] text-ink-400">
          <span>${esc(item.source.name)}</span>
          <span>·</span>
          <span>${esc(item.category ?? 'sin categoría')}</span>
          ${item.refinery_id ? `<span>·</span><span>${esc(item.refinery_id)}</span>` : ''}
        </div>
        ${
          (item.why_ranked ?? []).length
            ? `<div class="mt-2 flex flex-wrap gap-1">
          ${(item.why_ranked ?? [])
            .slice(0, 2)
            .map(
              (w) =>
                `<span class="rounded bg-ink-800 px-1.5 py-0.5 text-[11px] text-ink-300">${esc(w)}</span>`
            )
            .join('')}
          ${
            (item.why_ranked ?? []).length > 2
              ? `<details class="inline"><summary class="cursor-pointer rounded bg-ink-800 px-1.5 py-0.5 text-[11px] text-ink-400 hover:text-ink-200">+${(item.why_ranked ?? []).length - 2} más</summary><span class="contents">${(
                  item.why_ranked ?? []
                )
                  .slice(2)
                  .map(
                    (w) =>
                      `<span class="rounded bg-ink-800 px-1.5 py-0.5 text-[11px] text-ink-300">${esc(w)}</span>`
                  )
                  .join('')}</span></details>`
              : ''
          }
        </div>`
            : ''
        }
      `;
}

export function renderArticleDetailHtml(detail: AdminArticleDetail): string {
  const comps = componentBreakdown(detail.score_components);
  const audit = detail.audit as Record<string, unknown> | undefined;
  const publication = detail.publication as Record<string, unknown> | undefined;

  return `
      <div class="mb-4 flex items-start justify-between gap-4">
        <div>
          <span class="${statusPillClass(detail.processing_status)}">${statusLabel(detail.processing_status)}</span>
          <span class="ml-2 font-mono text-xs text-ink-400">#${detail.id}</span>
        </div>
        <div class="flex flex-wrap items-center justify-end gap-2">
          <button class="btn-primary" data-action="publish" type="button">Publicar <span class="kbd">P</span></button>
          <button class="btn-ghost" data-action="open" type="button">Abrir original</button>
          <button class="btn-ghost" data-action="full" type="button">Vista completa</button>
          <details class="relative">
            <summary class="btn-ghost cursor-pointer list-none">···</summary>
            <div class="absolute right-0 z-10 mt-1 w-44 card p-1">
              <button class="block w-full rounded-md px-3 py-2 text-left text-sm text-ink-200 hover:bg-ink-800" data-action="reprocess" type="button">Reprocesar</button>
            </div>
          </details>
          <div class="flex overflow-hidden rounded-lg border border-ink-700" role="group" aria-label="Auditoría">
            <button class="px-3 py-2 text-sm font-medium text-ink-300 hover:bg-ink-800 hover:text-ink-100" data-action="audit-pass" type="button">Aprobar <span class="kbd">A</span></button>
            <span class="w-px bg-ink-700" aria-hidden="true"></span>
            <button class="px-3 py-2 text-sm font-medium text-ink-300 hover:bg-ink-800 hover:text-ink-100" data-action="audit-fail" type="button">Suspender <span class="kbd">F</span></button>
          </div>
          <button class="px-2 py-2 text-sm font-medium text-rose-400/80 underline-offset-4 hover:text-rose-400 hover:underline" data-action="reject" type="button">Rechazar <span class="kbd">R</span></button>
        </div>
      </div>
      ${detail.publishable ? '' : `<p class="mb-4 font-mono text-xs text-ink-400">No publicable: ${esc(notPublishableReason(detail))}</p>`}
      ${detail.possible_duplicate_of ? `<p class="mb-4 font-mono text-xs text-amber-300">¿Ya publicado? El título se parece a la fuente de ${esc(detail.possible_duplicate_of)} (similitud ${detail.possible_duplicate_score ?? '?'}). Revisa antes de publicar; la publicación diaria lo salta.</p>` : ''}

      <h2 class="display-title text-3xl leading-tight text-paper-100">${esc(detail.title)}</h2>
      <div class="mt-2 font-mono text-xs text-ink-400">
        ${esc(detail.source.name)} · ${esc(detail.category ?? '—')} · recopilado ${esc(detail.collected_at ?? '—')}
      </div>

      ${detail.summary ? `<p class="mt-4 text-[15px] leading-relaxed text-ink-200">${esc(detail.summary)}</p>` : ''}

      <div class="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div class="card p-4">
          <div class="data-label mb-3">PUNTUACIÓN</div>
          <div class="mb-3 flex items-baseline gap-2">
            <span class="font-mono text-4xl font-bold text-amber-400">${detail.final_score != null ? detail.final_score.toFixed(3) : '—'}</span>
            <span class="text-xs text-ink-400">/ 1.0</span>
          </div>
          <p class="mb-3 font-mono text-[11px] text-ink-400">${detail.publishable ? 'Elegible para publicar' : 'No elegible ahora'}</p>
          <div class="space-y-2">
            ${comps
              .map(
                ([k, v]) => `
              <div>
                <div class="mb-1 flex justify-between font-mono text-[11px] text-ink-400">
                  <span>${esc(k)}</span><span>${v.toFixed(3)}</span>
                </div>
                <div class="h-1.5 overflow-hidden rounded-full bg-ink-800">
                  <div class="h-full rounded-full bg-amber-500/80" style="width:${Math.min(100, v * 100)}%"></div>
                </div>
              </div>
            `
              )
              .join('')}
          </div>
          ${detail.latest_score != null ? `<div class="mt-3 font-mono text-[11px] text-ink-400">ScoreLog más reciente: ${detail.latest_score.toFixed(3)}</div>` : ''}
        </div>

        <div class="space-y-4">
          <div class="card p-4">
            <div class="data-label mb-2">POR QUÉ DESTACA</div>
            ${(detail.why_ranked ?? []).length ? `<ul class="space-y-1.5 text-sm text-ink-200">${detail.why_ranked.map((w) => `<li class="flex gap-2"><span class="text-amber-400">▸</span>${esc(w)}</li>`).join('')}</ul>` : `<p class="text-sm text-ink-400">Sin motivos registrados.</p>`}
          </div>
          <div class="card p-4">
            <div class="data-label mb-2">ESTADO</div>
            <dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 font-mono text-xs">
              <dt class="text-ink-400">publicación</dt><dd class="text-ink-200">${esc((publication?.state as string) ?? '—')}</dd>
              <dt class="text-ink-400">id de refinería</dt><dd class="text-ink-200">${esc(detail.refinery_id ?? '—')}</dd>
              <dt class="text-ink-400">auditoría</dt><dd class="text-ink-200">${esc((audit?.state as string) ?? '—')}</dd>
              <dt class="text-ink-400">temas</dt><dd class="text-ink-200">${esc(detail.topics.join(', ') || '—')}</dd>
            </dl>
          </div>
        </div>
      </div>

      ${
        detail.content
          ? `
        <div class="card mt-4 p-5">
          <div class="data-label mb-3">CONTENIDO</div>
          <div class="max-h-96 overflow-y-auto whitespace-pre-wrap text-[14px] leading-relaxed text-ink-200">${esc(detail.content)}</div>
        </div>
      `
          : ''
      }
    `;
}

export function progressSkeleton(runId: string): string {
  const letters = [...'Procesando…']
    .map((ch, i) => `<span style="animation-delay:${(i * 0.09).toFixed(2)}s">${ch}</span>`)
    .join('');
  const bars = PUBLISH_PHASES.map((p) => `<li title="${esc(p.label)}"></li>`).join('');
  return `<div class="pp" data-pp-run="${esc(runId)}">
      <div class="pp-row">
        <span class="pp-shimmer" aria-hidden="true">${letters}</span>
        <span class="pp-phase" data-pp="phase"></span>
        <span class="pp-time" data-pp="time" aria-hidden="true"></span>
      </div>
      <ol class="pp-bar" aria-hidden="true">${bars}</ol>
      <div class="pp-meta" data-pp="meta" aria-hidden="true"></div>
    </div>`;
}
