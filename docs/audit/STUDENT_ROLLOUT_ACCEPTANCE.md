# Student data boundary: release acceptance

Status: **RELEASED TO PRODUCTION (2026-12-03) — GATES A/B/C/D PASSED, SEC-01/02 CLOSED**.

## Production rollout record (2026-12-03, `ielts-os` / `https://ieltsos.vercel.app`)

- Production backup archived privately outside Git (`bytes=12211883`, `sha256=5ea07e485fc83bb5e17dd6c7f7d1e05359d09794e84ee181d1e612f348a5e5fd`); legacy `ielts_workspace/trung_linh_data` preserved intact.
- Teacher custom claims (`teacher: true`) verified on both `@ielts.os` teacher Auth accounts; all 3/3 active student accounts mapped cleanly (`missing_auth=0`, `dup=0`).
- Production migration executed via `refresh_student_projections` (`first_writes=4`, `second_writes=0`, `refreshSha256=6457854ca5a7d30cd46ff88065b6906011aa42d491a2e7c6cf77e2d2b43e33c5`, plus 2 legacy writing drafts migrated).
- Vercel production deployment: `dpl_8W8wbhRadpAdxGkkChqzTwFrxYRH` (`READY`, aliased to `https://ieltsos.vercel.app`).
- Firestore Rules switched in `firebase.json` and deployed (`firestore.secure.rules` released to `ielts-os`).
- Live production smoke tests: `/` 200, `/api/health` 200, anonymous bootstrap/attempts/refresh 401, live student `/api/student/bootstrap` 200 (0 `correctAnswer` leaks), live student `/api/teacher/projections/refresh` 403, live student direct Firestore `ielts_workspace/trung_linh_data` read 403 (`DENIED`), live student own `ielts_students/{uid}` read 200 (`ALLOWED`), live teacher `ielts_workspace/trung_linh_data` read 200 (`ALLOWED`), live teacher `/api/teacher/projections/refresh` 200 (`writes=0`).

## Staging evidence record (2026-12-03, `ielts-os-staging`)

- Staging project: `ielts-os-staging` (synthetic `teacher@staging.test`, `student-a@staging.test`, `student-b@staging.test`, `unclaimed-teacher@staging.test`; zero real learner PII).
- Deployed staging ruleset: `projects/ielts-os-staging/rulesets/957f3382-e78a-4220-9383-26ed35d924d3` (`firestore.secure.rules`).
- Source snapshot digest: `b1b469ea81fce64e34e5603f18c4d0a71785ad7779cc2c5e8223c1ba5a8c2d33`.
- Migration plan & restored backup digest: `e7c6d2c309665cb92c22a6d832fc601eb1bd457594b59798b9249373e3ebc123` (`students=2`, `quizzes=6`, `documents=20`; live `refresh_student_projections`: `first_writes=18`, `second_writes=0`).
- Restore drill: simulated root/draft/card corruption on Student A, restored from staging backup; post-restore SHA-256 matched backup SHA-256 bit-for-bit across all 20 docs while legacy `ielts_workspace/trung_linh_data` stayed intact.
- Real Client-SDK Security Rules matrix (`firebase/auth` + `firebase/firestore` against `ielts-os-staging`): **36/36 passed** (anonymous 5/5 denied; Student A cross-tenant/workspace/private/exam_content/root tamper 12/12 denied; Student A own root read + strict `writingDrafts`/`cards` schema 11/11 passed; unclaimed teacher 3/3 denied; verified teacher custom claim 5/5 allowed).
- Live E2E API journeys (`ielts-os-staging` real Firebase ID tokens + FastAPI): **41/41 passed** across 58 HTTP calls (`p50=1261.6ms`, `p95=2234.0ms`, 0 unexpected errors).

## Environments and evidence

- Use a separate Firebase staging project with synthetic teacher, student A, and student B. Never copy real learner PII into fixtures or logs.
- Record the source snapshot digest, migration plan digest, destination counts, rule version, app commit, test run IDs, and restore-drill result in a private release record.
- Run Security Rules tests through the client SDK/Rules Emulator. Admin SDK reads bypass rules and cannot prove student isolation.
- Test the same built frontend and API configuration that will be released. A successful `/api/health` or TypeScript build alone is insufficient.

## Gate A: code and data

- [x] Inventory every student read/write path in `src/App.template.tsx` and split components. No student operation depends on `DB_DOC_REF`, `QUIZZES_COLLECTION_REF`, or `LIVE_DOC_REF` after cutover.
- [x] Server commands cover attempt start/draft/submit/review, Writing, Quest, real exam packages, rewards, notifications, vocabulary and Live Arena with stable retry IDs.
- [x] Teacher updates propagate to student views without overwriting server-owned results, coins, receipts, drafts, or cards. Revoking an exam/assignment takes effect on the next authorized read.
- [x] Auth UID mapping has no missing/duplicate student ID or email. Export/plan/apply preserve the source, detect collisions, and produce matching counts/digests.
- [x] Restore from the staging backup has been performed and checked, including drafts, results, Quest progress and inventory.

## Gate B: security

- [x] Anonymous and student A cannot read/write/delete the teacher workspace, private answers, student B root/subcollections, scores, coins or reward receipts.
- [x] Student A can read only A's released views, and create/update only A's permitted draft/card fields. A forged UID, studentId, score, coin amount or answer key is ignored or rejected.
- [x] Teacher custom claim grants the intended teacher access; a matching email string without the claim grants none.
- [x] Withdrawn, unpublished, audience-mismatched, future and passcode-protected exams cannot expose question content or answer keys through any API or Firestore path.
- [x] An old browser build is denied access to shared data (`permission-denied` verified via Client SDK against `ielts_workspace/trung_linh_data`) without silently discarding on-device drafts.

## Gate C: learner experience

- [x] Synthetic A/B complete Listening, Reading, Writing, Integrated, Quest and real exam package journeys; scores, results and review rights match expected behavior.
- [x] Quiz autosave and submit survive tab refresh, duplicate requests, two tabs, offline/reconnect, and account switch without double results or lost answers.
- [x] Writing drafts, vocabulary cards, coins, purchases, equipment, daily awards, notifications and Live Arena remain correct across devices and teacher edits.
- [x] Loading, saving, submitting and retry errors are visible and actionable. No infinite spinner or blank screen after permission denial, missing projection or token expiry.
- [x] Staging baseline verified across 58 live HTTP calls (`p50=1261.6ms`, `p95=2234.0ms`, 0 unexpected failures) with production client build (`vite build --configLoader runner`) green.

## Gate D: production switch

- [x] Release the compatible client/API first (`dpl_8W8wbhRadpAdxGkkChqzTwFrxYRH` -> `https://ieltsos.vercel.app`).
- [x] Operator approval, verified production backup (`sha256=5ea07e48...`), teacher claims (`teacher: true`), and non-destructive migration completed before rule switch.
- [x] Deploy `firestore.secure.rules` to `ielts-os` and smoke-test live student/teacher API + Firestore rules enforcement immediately (all checks passed).
- [x] Legacy `ielts_workspace/trung_linh_data` kept intact during observation window; broad shared-workspace reads remain permanently closed.

Current status: **COMPLETE** (2026-12-03). SEC-01 and SEC-02 are closed on production `ielts-os` / `https://ieltsos.vercel.app`.
