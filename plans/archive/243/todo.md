# Plan 243 implementation

## Status

- [x] Evidence: 6/6 check-rejected attempts merged; stored deploy receipts for all.
- [x] Deploy correlation with recorded drift; ambiguity refused.
- [x] Deploy supersedes only check-failure rejections; projection from `rejected`.
- [x] `occurred_at` for replays; `scripts/ops/replay_deploy_evidence.py`.
- [x] Tests: 7 lifecycle + 3 script; old test rewritten; unit suite 4804 passed.
- [x] DB copy: `--apply` completed the 6; second run found 0.
- [x] PR #470 merged (`76e84d38`), deployed with `deploy_runtime.py --apply`.
- [x] Production 2026-12-06: DB backed up
      (`backups/news_v3.pre-plan243-replay-*`, integrity ok); the dry-run
      listed 6; `--apply` completed 28/29/37/42/46/58 with their real deploy
      dates; a second run found 0. The 8 remaining `REJECTED` attempts are
      closed-unmerged, superseded or legacy ones.
- [x] `noticiencias-webhooks-pull` exits 0 (the #483 receipt ran out of retries; the replay completed its attempt).

## Fila del ledger al archivar (2026-12-07)

| Plan | Trabajo | Prioridad | Esfuerzo | Dependencias | Estado |
| --- | --- | --- | --- | --- | --- |
| 243 | [Un despliegue completa el intento que un check fallido rechazó](spec.md) | P1 | S | — | DONE — PR #470 (`76e84d38`), desplegado y reparado en producción 2026-12-06 (6 artículos `completed` con su fecha real). 6/6 artículos rechazados por un check fallido se fusionaron y están publicados, pero seguían `rejected`. El deploy los completa (con `content_drift` si el PR se editó); `replay_deploy_evidence.py` repara los 6. |
