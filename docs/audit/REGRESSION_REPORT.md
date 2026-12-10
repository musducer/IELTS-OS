# Regression report — 11 December 2026

## Follow-up fixes (audit/full-system)

| Check | Result | Scope / limit |
|---|---|---|
| Full Python discovery with Edge Playwright | PASS: 299 tests | Includes parser, scoring, reward transcript and existing browser fixtures. |
| Frontend Node suites | PASS: 12 standalone suites | Storage role test runs separately with Firebase emulator. |
| Firebase Storage demo emulator | PASS | Production-compatible signed-in reads for audio and generation; anonymous reads and student/unclaimed writes denied; claimed teacher writes allowed. |
| Production Storage rules dry run | PASS | Firebase CLI compiled the compatibility revision against `ielts-os`; no rules published by dry run. |
| Production Storage release | PASS: source verified | Deployed ruleset `0bc9511e-...`; Firebase Rules REST read matched `storage.rules` after release. Teacher upload remains a manual check. |
| Production Vercel after Storage-only main commit | READY | `a1d3dc4` deployed as `dpl_D43yF4zufvmLvMydZT8wCqn67Gds`; GET `/` and `/api/health` returned 200. |
| `compile_app.py`, TypeScript, Vite build | PASS | 88 modules; main chunk ~2.004 MB / 549 KB gzip warning remains. |
| Vercel preview `e57c3c6` | READY | GET `/` and `/api/health` returned 200; no authenticated workflow was run. |
| `git diff --check` | Pending final documentation pass | Run after all edits. |
| Authenticated staging teacher/student flows | NOT RUN | CLI account now sees `ielts-os-staging`, but the project has no Storage bucket; live audio-rule test cannot run without provisioning one. |

Unit/emulator checks do not verify the real imported DOCX, teacher audio upload, student reward UI, or the historical Edge profile. Those are release checks before production.

## Baseline

Clean `main` at `e494020`. Python discovery ran 289 tests: 286 passed, three browser modules failed only because bundled Playwright Chromium headless was absent. Existing Node `.cjs` tests, TypeScript and Vite build passed.

## Audit branch

| Check | Status | Limit |
|---|---|---|
| `tests/test_exam_editor_state.cjs` | PASS | Legacy defaults, settings, save acknowledgement, newer edit. |
| `tests/test_flowchart_selection_browser.py` using Edge | PASS | Two regions, arrow/input identity and order, answer preservation, highlight restoration. |
| DOCX `[CHOICE]` parser regression | PASS | 30 related Python parser/import tests; invalid key rejected and valid A retained. |
| Full Python suite | PASS: 291 tests | `PLAYWRIGHT_BROWSER_CHANNEL=msedge`; browser fixtures included. |
| Full Node suite | PASS: 9 suites | Includes frontend scoring, editor state, offline replay and workspace safety. |
| `compile_app.py` and TypeScript | PASS | Generated `src/App.tsx` from template; `tsc --noEmit --incremental false`. |
| Vite production build | PASS: 85 modules | Generated app compiled; existing large-chunk warning remains (main JS about 1.998 MB). |
| Firebase emulator and staging E2E | NOT RUN | No staging project; production data/rules untouched. |

The Flow-chart fixture checks structural invariants, not the reported screenshot's pixel geometry. Teacher/student staging smoke tests remain release gates.

Manual release scenarios: open a legacy exam, change title, save/reopen, toggle Settings, edit while a save is delayed, then fail the next save; import valid `*A` and malformed `[CHOICE]` DOCX; in a real student attempt select across static step/arrow/input, highlight, answer, switch passage, reload and submit; verify two explicit `groupId` multiple-selection blocks with one shared option bank remain separate. These were **not** all executed against staging.
