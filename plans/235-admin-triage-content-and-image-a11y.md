# Plan 235: Fix Admin Triage polling race, Content bulk-retire edge cases, and Image Desk file-input accessibility

> **Executor instructions**: Follow this plan step by step. Run every
> verification command and confirm the expected result before moving to the
> next step. If anything in the "STOP conditions" section occurs, stop and
> report — do not improvise. When done, update the status row for this plan
> in `plans/README.md` — unless a reviewer dispatched you and told you they
> maintain the index.
>
> **Drift check (run first)**: `git diff --stat 6cb1462c..HEAD -- apps/admin/src/pages/triage.astro apps/admin/src/pages/content.astro apps/admin/src/lib/imageDesk.ts apps/admin/src/lib/imageDesk.test.ts apps/admin/src/lib/triage.test.ts`
> If any in-scope file changed since this plan was written, compare the
> "Current state" excerpts against the live code before proceeding; on a
> mismatch, treat it as a STOP condition.

## Status

- **Priority**: P2
- **Effort**: S–M
- **Risk**: LOW
- **Depends on**: none
- **Category**: bug / dx
- **Planned at**: commit `6cb1462c`, 2026-12-04

## Why this matters

Three UI correctness and accessibility defects remain in `apps/admin/`:

1. **Overlapping collection polling (`triage.astro:912-955`)**: `pollCollect()` uses `setInterval(async () => ...)` with no in-flight guard or run-token check. A slow earlier response can arrive after a newer response already saw `succeeded` and cleared the interval, overwriting the UI back to "En cola…".
2. **Content bulk-retire mismatches (`content.astro:108-210`)**: articles without a `refinery_id` still get checkboxes and "Despublicar" buttons using `a.file_name` (which the serving API cannot resolve); "Seleccionar todo" selects every row even past the API's 5-item batch cap; and bulk results show only `result.summary` while discarding failed/deferred items from the selection without per-article feedback.
3. **Keyboard-inaccessible file picker (`imageDesk.ts:89-92`)**: `<input type="file" accept="image/*" class="hidden" ...>` removes the upload control from keyboard tab order and hides focus styling on the desk used to unblock pending images.

## Current state

- `apps/admin/src/pages/triage.astro:912-927`:

```ts
  async function pollCollect(runId: string) {
    window.clearInterval(pollTimer);
    let transientFailures = 0;
    const MAX_TRANSIENT = 5;
    pollTimer = window.setInterval(async () => {
      try {
        const st = await getCollectStatus(runId);
        transientFailures = 0;
        if (st.status === 'running' || st.status === 'queued') {
          renderCollectStatus(collectProgressText(runId, st));
          return;
        }
        window.clearInterval(pollTimer);
```

- `apps/admin/src/pages/content.astro:108-127, 183-210`:
  - Line 110: `const id = a.refinery_id ?? a.file_name;`
  - Line 208: `content.articles.forEach((a) => selected.add(a.refinery_id ?? a.file_name));`
  - Line 190-191: `showToast(result.summary); selected.clear();`
- `apps/admin/src/lib/imageDesk.ts:89-92`:

```html
          <label class="btn-ghost !px-2.5 !py-1 text-xs cursor-pointer">
            Añadir archivo
            <input type="file" accept="image/*" class="hidden" data-upload="${escapeHtml(b.slug)}" />
          </label>
```

- Existing admin test suite: `apps/admin/src/lib/*.test.ts` (5 files, 102 Vitest tests passing under Happy DOM).

## Commands you will need

| Purpose | Command | Provenance | Expected on success |
| --- | --- | --- | --- |
| Admin tests | `cd apps/admin && npm test` | executed | all pass (102+ tests) |
| Admin lint | `cd apps/admin && npm run lint` | declared | exit 0 |
| Admin check & build | `cd apps/admin && npm run check && npm run build` | declared | exit 0 |

## Scope

**In scope**:

- `apps/admin/src/pages/triage.astro`
- `apps/admin/src/pages/content.astro`
- `apps/admin/src/lib/imageDesk.ts`
- `apps/admin/src/lib/imageDesk.test.ts`
- `apps/admin/src/lib/triage.test.ts` (or a small pure helper + test for content selection/polling if extracted)

**Out of scope**:

- Do NOT change backend serving API routes or `apps/admin/openapi.json`.
- Do NOT touch `apps/refinery/` (legacy Streamlit app).

## Git workflow

- Branch: `advisor/235-admin-triage-content-and-image-a11y`
- Commit style: conventional commits (e.g. `fix(admin): guard collect polling, fix content retire selection, make file upload focusable`)
- Do NOT push or open a PR unless instructed.

## Steps

### Step 0: Establish a green baseline

Run `cd apps/admin && npm test && npm run lint && npm run check && npm run build`.

**Verify**: all exit 0.

### Step 1: Prevent overlapping/stale polling in `apps/admin/src/pages/triage.astro`

In `pollCollect(runId: string)` (`triage.astro:912-955`):

1. Track a monotonically increasing `let activeCollectPollToken = 0;` and `let collectInFlight = false;`.
2. On starting `pollCollect(runId)`, increment `const myToken = ++activeCollectPollToken;` and reset `collectInFlight = false;`.
3. Inside the interval callback:
   - If `collectInFlight` is true, return immediately (skip overlapping tick).
   - Set `collectInFlight = true` in a `try { ... } finally { collectInFlight = false; }`.
   - After `await getCollectStatus(runId)`, if `myToken !== activeCollectPollToken`, return immediately (ignore stale response).
   - On terminal state (`succeeded`/`failed`/`cancelled`/`interrupted`) or `AuthError`, invalidate `activeCollectPollToken++` and clear `pollTimer`.

**Verify**: `cd apps/admin && npm run check && npm run lint` → exit 0.

### Step 2: Fix `refinery_id` eligibility, 5-item cap, and per-item results in `apps/admin/src/pages/content.astro`

1. Define `const MAX_BULK_RESET = 5;` (matching the serving API's batch cap — verify the exact cap in `news_collector/serving/api.py` around `bulkResetContent` before editing).
2. For articles where `!a.refinery_id`:
   - Render the checkbox and "Despublicar" button as `disabled` with an explanatory `title="Requiere refinery_id para despublicar desde el panel"`, and exclude them from `selectAllEl`.
3. Enforce `MAX_BULK_RESET` on individual checkbox selection and `selectAllEl` (select at most the first `MAX_BULK_RESET` eligible rows with a `refinery_id`, and inform the user via toast/count when capped).
4. After `bulkResetContent(ids)` returns, inspect per-item outcomes in `result` (check `api.d.ts` for the exact response fields), keep failed/deferred IDs visibly reported in the status/toast (or an inline summary banner), and clear only succeeded IDs from `selected`.

**Verify**: `cd apps/admin && npm run check && npm run build` → exit 0.

### Step 3: Make Image Desk file input keyboard-reachable in `apps/admin/src/lib/imageDesk.ts`

In `apps/admin/src/lib/imageDesk.ts:89-92`:

- Replace `class="hidden"` on `<input type="file" ...>` with `class="sr-only"` and add `focus-within:ring-2 focus-within:ring-amber-500 focus-within:ring-offset-1 focus-within:ring-offset-ink-900` to the wrapping `<label>` so the native `<input type="file">` stays in the tab order and displays a clear keyboard focus ring.
- Add a test in `apps/admin/src/lib/imageDesk.test.ts` asserting the rendered `<input type="file">` does NOT have class `hidden` (uses `sr-only`) and its label carries `focus-within:` styling.

**Verify**: `cd apps/admin && npm test && npm run lint && npm run check && npm run build` → exit 0.

## Test plan

- `apps/admin/src/lib/imageDesk.test.ts`: assert `<input type="file">` is keyboard-reachable (`sr-only`, not `hidden`) and wrapper label has `focus-within:` focus ring.
- `apps/admin/src/lib/triage.test.ts`: add unit test (or helper test) verifying out-of-order/stale collect-poll responses are ignored once a terminal status resolves.
- Verification: `cd apps/admin && npm test && npm run lint && npm run check && npm run build` → all pass.

## Done criteria

- [x] `apps/admin/src/pages/triage.astro` `pollCollect` guards against concurrent ticks and stale responses
- [x] `apps/admin/src/pages/content.astro` disables retire controls when `refinery_id` is absent, enforces the 5-item cap, and reports failed/deferred items
- [x] `apps/admin/src/lib/imageDesk.ts` uses `sr-only` + `focus-within:` instead of `hidden` on the file input
- [x] `cd apps/admin && npm test && npm run lint && npm run check && npm run build` exits 0
- [x] `git diff --name-only main...HEAD` lists only in-scope files, plan records, and the plan index
- [x] `plans/README.md` status row updated

## STOP conditions

Stop and report back if:

- `bulkResetContent` in `apps/admin/src/lib/generated/api.d.ts` does not return per-item failure/deferred details (report its exact type shape before improvising).

## Maintenance notes

- Keep `MAX_BULK_RESET` in `content.astro` aligned with the serving API's bulk-reset validator.
- **Deferred:** Extracting `content.astro` inline script into a dedicated `src/lib/content.ts` module — only extract if a second consumer appears.

## Execution record

- The implementation commit `f29425d6` was consolidated from the isolated plan branch.
- Admin verification passed: 110 tests, lint, Astro check, and production build.
