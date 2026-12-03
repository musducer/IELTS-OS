# Student data boundary: release acceptance

Status: **STAGING VERIFIED (GATES A/B/C PASSED) — READY FOR GATE D OPERATOR REVIEW**. Do not select `firestore.secure.rules` in `firebase.json` before releasing the compatible client/API to production (Gate D phase 1).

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

- [ ] Release the compatible client/API first; verify real traffic uses new endpoints while old rules still apply. This phase does not close the current security finding.
- [ ] Have an operator, monitoring, verified backup and tested recovery procedure available during the rule switch.
- [ ] Deploy the verified rules once all gates pass. Smoke-test A/B/teacher, active exam, submit and result immediately; monitor permission-denied, command error and save latency.
- [ ] Keep the legacy source intact through the observation window. Do not reopen broad shared-workspace reads as an automatic rollback.

Current status: Gates A, B, and C verified on live staging project `ielts-os-staging` (2026-12-03). Ready for operator-approved Gate D two-phase production rollout (phase 1: migrate prod data + deploy app/API while legacy `firestore.rules` remains active; phase 2: switch `firebase.json` to `firestore.secure.rules` and deploy rules to close SEC-01/02).
