# Findings register — 11 December 2026

Severity is code impact, not proof of production occurrence. Source paths refer to the audit branch.

| ID | Severity/status | Evidence and impact | Disposition |
|---|---|---|---|
| UI-01 | P1; code + browser verified | Cross-node Flow-chart selection in `src/App.template.tsx` was discarded. | Segmented selection and per-container sync fixed locally; original layout symptom remains unverified. |
| ED-01 | P1; code + unit verified | `EXAM_BUILDER.txt` compared normalized saved content against an old draft; UI-only state and in-flight edits also caused false status. | Canonical comparison and acknowledgement reconciliation fixed locally. |
| PAR-01 | P1; code + unit verified | `api/index.py` mapped absent/unmatched `[CHOICE]` key to option A. | Parser now rejects invalid key with question number and preserves legitimate `*A`. |
| CNT-01 | P2; code verified | Exam Builder eyebrow counted objects instead of IELTS scoring units. | Uses `getQuizPointTotal`. |
| SC-01 | P1; local fix verified | Adjacent `CHOICE_MULTIPLE` groups could merge. | New DOCX blocks get distinct `groupId`; counting and rendering honor it. Identical legacy metadata remain ambiguous. |
| DATA-03 | P1; local fix verified | BLANK/Flow-chart input could be lost on reload before blur. | Input updates answer state immediately and journals the current attempt synchronously; local regression passed. |
| SEC-03 | P1; emulator verified, deployment pending | `storage.rules` accepted `@ielts.os` suffix for media write. | Teacher custom claim gate passed Storage emulator role matrix; deployed rules still need staging acceptance. |
| SEC-04 | P1; local fix verified, deployment pending | Vocab Blitz accepted client-supplied score. | Server-owned challenge and transcript, bounded/idempotent bank, offline replay; 10 focused backend tests passed. |
| UI-02 | P2; local fix verified | Notes panel omitted static Flow-chart steps. | Deduped scan/edit/remove with local regression. |
| AUTH-03 | P2; local fix verified | Teacher UI used email suffix while Firestore required claim. | Signed Firebase teacher claim now drives role; retry on token failure. |
| REL-02 | P2; open | Annotations use local storage; server draft sends answers/revision only. | Full cross-device resume API, revisioned annotation payload and student UX are required; no partial rollout. |
| OPS-02 | P2; mitigated path, incident unverified | Edge zero-data root cause remains unconfirmed. | Empty cached workspace waits for server and exposes retry/error; no user-profile storage was cleared. |
| PERF-01 | P3; measured, user impact unverified | Vite main bundle is about 2.004 MB (549 KB gzip); Excel/PDF/Three are already lazy chunks. | Measure startup on target devices before further splitting. |

Old SEC-01/SEC-02 shared-workspace findings were not refiled: current `firestore.secure.rules` has per-UID student paths. Verify deployed rules independently.

## Evidence, reproduction and resolution

| ID | Source location | Reproduction / root cause | User or data impact; regression risk and coverage | Resolution status |
|---|---|---|---|---|
| UI-01 | `src/App.template.tsx:9325`; `src/selectionHighlight.ts:2` | Select from one chart node across an arrow into the next; old common-ancestor gate rejected the range. | Student cannot annotate intended text; reported arrow movement not yet reproduced. Text-only DOM wrapping risks other rich content; new Edge fixture, existing annotation/browser suite and 291 Python tests passed. | **VERIFIED FIXED** for cross-node selection; screenshot geometry **NOT VERIFIED**. |
| ED-01 | `src/components_split/EXAM_BUILDER.txt:102`; `src/App.template.tsx:1875`; `src/examEditorState.ts:2` | Save a legacy draft lacking delivery defaults; old normalized baseline differs from editor draft. Edit during a delayed save to reproduce stale dirty reset. | Misleading save warning and possible lost confidence in latest edits. Canonical projection could omit meaningful fields; new helper tests and full build pass, teacher Firestore E2E pending. | **FIXED**, local regression verified. |
| PAR-01 | `api/index.py:1987-2001,2251-2276` | Import `[CHOICE]` without star or with unmatched `*Z`; old parser fabricated index `0`. | Wrong answer key/score for published exam. Validation may reject malformed legacy documents; new parser test accepts valid `*A`, rejects invalid key. | **VERIFIED FIXED** locally. |
| CNT-01 | `src/components_split/EXAM_BUILDER.txt:447` | Open 38-object exam containing a Choose THREE block; old eyebrow showed 38. | Teacher sees wrong total. Existing scoring utility reused; Node counting suite and build pass. | **FIXED**. |
| SC-01 | `src/questionCounting.ts:25-51`; `api/question_counting.py:49-109`; `api/student_commands.py:455-500` | Two adjacent Choose TWO objects with identical options/passage and different `groupId` previously merged to three units instead of four. | Raw score, answered progress and total can be low or cross-credited. New Python and Node tests cover distinct IDs and legacy shared groups; unlabelled imported groups are still ambiguous. | **VERIFIED FIXED** for explicit IDs; legacy ambiguity **DEFERRED**. |
| DATA-03 | `src/examAnswerJournal.ts`; `ACTIVE_EXAM.txt` | Focused BLANK input previously waited for blur. | Per-keystroke local journal is merged only for the same UID/exam/start time and cleared on finish; Listening before audio start remains a narrow gap. | **FIXED LOCALLY**, browser/staging acceptance pending. |
| SEC-03 | `storage.rules`; `tests/test_storage_rules.cjs` | Unclaimed domain email previously passed Storage write gate. | Demo Storage emulator: anonymous, student and unclaimed domain upload denied; claimed teacher upload/delete allowed; public get allowed, list denied. | **FIXED LOCALLY**, staging and deployed-rule verification pending. |
| SEC-04 | `api/student_rewards.py`; `STUDENT_PORTAL.txt` | Client score could be forged. | Server challenges omit answer token, verify ordered transcript, enforce daily limits and idempotent bank; offline bank keeps the start-day reward. Client can still programmatically solve visible prompts. | **FIXED LOCALLY**, staging UX acceptance pending. |
| UI-02 | `src/flowStepNotes.ts`; `ACTIVE_EXAM.txt` | Static Flow-chart step notes were absent from Notes panel. | Shared group copies are deduplicated; edit/remove route uses the step override. | **FIXED LOCALLY**, browser/staging acceptance pending. |
| AUTH-03 | `src/App.template.tsx` | UI role used an email suffix. | ID token teacher claim now drives role and a failed claim fetch produces a retry state. | **FIXED LOCALLY**, staging role test pending. |
| REL-02 | `api/student_commands.py`; `src/App.template.tsx` | Server draft carries answers only and another device cannot discover the attempt ID. | Safe design needs UID-scoped active-attempt lookup, authoritative start time, revisioned bounded annotation map and explicit Resume UX. | **OPEN**, no partial migration. |
| OPS-02 | `src/workspaceCacheGate.ts`; `src/App.template.tsx` | Cache-only empty workspace could be marked loaded and show zero. | Wait for server confirmation, then show a retryable error after six seconds; preserve nonempty offline cache. Original Edge incident remains unreproduced. | **MITIGATED LOCALLY**, root cause **UNVERIFIED**. |
| PERF-01 | Vite build output; `src/App.template.tsx` | Main JS measured about 2.004 MB (549 KB gzip), with lazy Excel/PDF/Three chunks. | No device startup measurement; splitting further now risks regressions without evidence. | **OPEN OBSERVATION**. |
