# Plan 235 verification

## Baseline

On clean base 6cb1462c, from apps/admin:

- npm test: 102 tests passed.
- npm run lint: passed.
- npm run check: 31 files, 0 errors, 0 warnings, 0 hints.
- npm run build: passed; 10 static routes built.

## Regression coverage

- triage.test.ts: drives the actual page script through an overlapping collect
  tick and a delayed response from a superseded run. A delayed `AuthError` is
  also ignored. A prior run's completion timer cannot hide newer status text,
  but it still refreshes the queue after either a newer run starts or a newer
  start attempt fails.
- content.test.ts: drives the actual page script to verify ineligible rows,
  the five-item selection cap and clearing a capped master selection on the
  next real click, plus retention/reporting of failed and unprocessed IDs.
- imageDesk.test.ts: verifies the file input is sr-only, not hidden, and
  the wrapper label has keyboard focus-ring styling.

## Final checks

From apps/admin:

- npm test: 110 tests passed across 6 files after the review fixes.
- npm run lint: passed after the review fixes.
- npm run check: 33 files, 0 errors, 0 warnings, 0 hints.
- npm run build: passed; 10 static routes built.

## Manual preview

A loopback-only static preview used fixture responses for the admin API:

- At 375 px, /content/ and /images/ showed the app's existing
  desktop-only message and had no horizontal overflow.
- At 1280 px, /content/ rendered eight fixture rows, including one row with
  disabled reset controls and an explanatory hint; document width matched the
  viewport.
- At 1280 px, /images/ rendered a fixture card. The file input had
  tabIndex=0, sr-only, no hidden class, and focusing it activated the
  wrapper's amber focus ring.
- No browser console errors remained with the local fixture responses. The
  admin routes contained no images and no canonical link, so those public-page
  checks do not apply here.
