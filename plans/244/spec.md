# Plan 244: DOIs that resolve (preprint version and query string)

## Goal

Every DOI the pipeline writes to an article must be the registered
identifier: `https://doi.org/<doi>` resolves and does not answer 404.

## Evidence (2026-12-06)

- Draft PRs #477, #479, #481 and #482 (frontend) cite their bioRxiv primary
  source with `doi: 10.64898/2026.11.18.767653v1?rss=1`. The site renders
  it as a `doi.org` link (`TrustPanel.astro`), and `doi.org` answers 404
  for `…767653v1?rss=1` and for `…767653v1`. Only `…767653` resolves
  (302 to bioRxiv).
- Cause: `doi_of()` (`news_collector/editorial/primary_sources.py`) used a
  regex whose character class accepts `?` and `#`. On a source URL (the
  bioRxiv RSS link ends in `?rss=1`) the "DOI" took in the query string.
  bioRxiv/medRxiv paths also append the version (`v1`), which the
  registered DOI never carries. `source_integrity._doi_of` duplicated the
  same regex.
- Already published articles have clean DOIs: only drafts created from
  bioRxiv RSS since the self-primary resolution (plan 228) are affected.

## Decisions

1. `?` and `#` end a DOI taken from a URL (both regexes).
2. `normalize_doi()` is the only normalization: trailing punctuation,
   lowercase, and the `vN` suffix only for the bioRxiv/medRxiv prefixes
   (`10.1101`, `10.64898`). Other DOIs may legitimately end in `v2`.
3. `assign_source_roles` normalizes a DOI that arrives already set, too;
   one that isn't a DOI is dropped instead of rendering a broken link.
4. `source_integrity` uses `normalize_doi` for both sides of the
   comparison, so the clean DOI still matches evidence that cites the
   versioned link.
5. The four open drafts are fixed in their own PR (frontend), without
   touching the sealed schema.

## Tests

- `test_doi_of_returns_the_registered_identifier` (bioRxiv RSS, medRxiv
  `v3`, fragment, a non-preprint DOI ending in `.v2`).
- `test_self_primary_preprint_gets_a_resolvable_doi`,
  `test_a_given_doi_that_is_not_a_doi_is_dropped`.
- `test_registered_doi_of_a_versioned_preprint_link_is_kept`
  (source_integrity).
