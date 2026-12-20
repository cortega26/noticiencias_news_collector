# Noticiencias API Examples

## List ranked articles

**Request**

```
GET /v1/articles?source=scientific_american&topic=health&page_size=1
```

**Response**

```json
{
  "data": [
    {
      "id": 42,
      "title": "CRISPR gene therapy milestone",
      "summary": "Breakthrough in CRISPR gene therapy",
      "url": "https://example.com/crispr",
      "source": {
        "id": "scientific_american",
        "name": "Scientific American"
      },
      "category": "science",
      "topics": [
        "science",
        "health"
      ],
      "published_at": "2025-10-01T04:15:00+00:00",
      "collected_at": "2025-10-01T06:05:00+00:00",
      "final_score": 0.92,
      "score_components": {
        "source_credibility": 0.95,
        "recency": 0.85,
        "content_quality": 0.9,
        "engagement_potential": 0.88
      },
      "why_ranked": [
        "Fuente altamente confiable",
        "Publicado hace pocas horas",
        "Contenido con alta calidad científica"
      ]
    }
  ],
  "pagination": {
    "next_cursor": "MC45MjAwMDB8MjAyNS0xMC0wMVQwNjowNTowMCswMDowMHw0Mg==",
    "has_more": true,
    "page_size": 1,
    "returned": 1
  },
  "filters": {
    "source": [
      "scientific_american"
    ],
    "topic": [
      "health"
    ],
    "date_from": null,
    "date_to": null
  },
  "meta": {
    "generated_at": "2025-10-01T06:05:02.143201+00:00"
  }
}
```

## Health probe

**Request**

```
GET /healthz
```

**Response**

```json
{
  "status": "ok",
  "runtime_commit": "d03382d900000000000000000000000000000000",
  "details": {
    "status": "healthy",
    "total_articles": 1835,
    "pending_processing": 12,
    "articles_last_24h": 148,
    "active_sources": 37,
    "failed_sources": 0,
    "database_type": "sqlite"
  }
}
```

## Readiness probe

**Request**

```
GET /readyz
```

**Response**

```json
{
  "status": "ready"
}
```

## Future B2B surface (plan 113 — inventory only, not for sale)

The public ranked reads (`GET /v1/articles` with deterministic cursor
pagination, filters by source/topic/date, plus `GET
/v1/articles/{id}/related` over simhash clusters) are the natural base
for a future paid digest API (university comms, lab press offices):
ranked science picks with scores, topics, and source provenance.

Prerequisites before any monetization (pointers, not built here):

- public rate-limiting + API keys on the ranked reads (none exist today);
- SLA/support story and versioned contract;
- pricing and terms (none defined).

Related internal surface: the authenticated admin API (`/v1/admin/*`)
stays operator-only and is out of scope for any external product.
