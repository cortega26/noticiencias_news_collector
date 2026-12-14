import { describe, expect, it } from 'vitest';
import {
  componentBreakdown,
  notPublishableReason,
  primarySourceBadge,
  progressSkeleton,
  renderArticleDetailHtml,
  renderQueueCardHtml,
  statusLabel,
  statusPillClass,
} from './triageView';
import type { AdminArticleDetail, AdminArticleListItem } from './types';

describe('triageView pure helpers', () => {
  it('formats status pills, labels, badges, and reasons', () => {
    expect(statusPillClass('validated')).toBe('status-pill status-validated');
    expect(statusLabel('publishable')).toBe('Listos');
    expect(statusLabel(undefined)).toBe('Nuevo');

    expect(primarySourceBadge('none_found')).toContain('Sin fuente primaria');
    expect(primarySourceBadge('verified')).toBe('');

    expect(
      notPublishableReason({
        processing_status: 'validated',
        published_url: null,
        primary_source_status: 'verified',
        covered_by: '2026-10-01-x.md',
        covered_doi: '10.1000/test',
      })
    ).toContain('Ya cubierto');
    expect(
      notPublishableReason({
        processing_status: 'validated',
        published_url: null,
        primary_source_status: 'none_found',
      })
    ).toContain('Sin fuente primaria');
    expect(
      notPublishableReason({
        processing_status: 'publishing',
        published_url: null,
      })
    ).toContain('En curso');
    expect(
      notPublishableReason({
        processing_status: 'completed',
        published_url: 'https://noticiencias.com/a',
      })
    ).toContain('Ya publicado');
  });

  it('sorts score components descending and renders escaped queue/detail HTML', () => {
    expect(componentBreakdown({ recency: 0.4, quality: 0.9, broken: Number.NaN })).toEqual([
      ['quality', 0.9],
      ['recency', 0.4],
    ]);

    const item: AdminArticleListItem = {
      id: 42,
      title: 'Corales <script>alert(1)</script>',
      url: 'https://example.org/a',
      source: { name: 'Nature' },
      category: 'ciencia',
      final_score: 0.875,
      processing_status: 'validated',
      publishable: true,
      topics: ['clima'],
      why_ranked: ['r1', 'r2', 'r3'],
    };
    const cardHtml = renderQueueCardHtml(item);
    expect(cardHtml).toContain('&lt;script&gt;alert(1)&lt;/script&gt;');
    expect(cardHtml).toContain('+1 más');

    const detail: AdminArticleDetail = {
      ...item,
      summary: 'Resumen',
      content: 'Cuerpo del estudio',
      score_components: { quality: 0.9 },
      latest_score: 0.875,
    };
    const detailHtml = renderArticleDetailHtml(detail);
    expect(detailHtml).toContain('Cuerpo del estudio');
    expect(detailHtml).not.toContain('<script>alert(1)</script>');

    expect(progressSkeleton('run-"x"')).toContain('data-pp-run="run-&quot;x&quot;"');
  });
});
