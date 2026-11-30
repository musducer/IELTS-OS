# Student data boundary: release acceptance

Status: **NOT READY**. This checklist is a release gate, not evidence that a test passed. Do not select `firestore.secure.rules` in `firebase.json`, merge into `main`, or deploy the security branch until every required item has recorded evidence from staging.

## Environments and evidence

- Use a separate Firebase staging project with synthetic teacher, student A, and student B. Never copy real learner PII into fixtures or logs.
- Record the source snapshot digest, migration plan digest, destination counts, rule version, app commit, test run IDs, and restore-drill result in a private release record.
- Run Security Rules tests through the client SDK/Rules Emulator. Admin SDK reads bypass rules and cannot prove student isolation.
- Test the same built frontend and API configuration that will be released. A successful `/api/health` or TypeScript build alone is insufficient.

## Gate A: code and data

- [ ] Inventory every student read/write path in `src/App.template.tsx` and split components. No student operation depends on `DB_DOC_REF`, `QUIZZES_COLLECTION_REF`, or `LIVE_DOC_REF` after cutover.
- [ ] Server commands cover attempt start/draft/submit/review, Writing, Quest, real exam packages, rewards, notifications, vocabulary and Live Arena with stable retry IDs.
- [ ] Teacher updates propagate to student views without overwriting server-owned results, coins, receipts, drafts, or cards. Revoking an exam/assignment takes effect on the next authorized read.
- [ ] Auth UID mapping has no missing/duplicate student ID or email. Export/plan/apply preserve the source, detect collisions, and produce matching counts/digests.
- [ ] Restore from the staging backup has been performed and checked, including drafts, results, Quest progress and inventory.

## Gate B: security

- [ ] Anonymous and student A cannot read/write/delete the teacher workspace, private answers, student B root/subcollections, scores, coins or reward receipts.
- [ ] Student A can read only A's released views, and create/update only A's permitted draft/card fields. A forged UID, studentId, score, coin amount or answer key is ignored or rejected.
- [ ] Teacher custom claim grants the intended teacher access; a matching email string without the claim grants none.
- [ ] Withdrawn, unpublished, audience-mismatched, future and passcode-protected exams cannot expose question content or answer keys through any API or Firestore path.
- [ ] An old browser build is denied access to shared data and displays an upgrade/recovery path without silently discarding a draft.

## Gate C: learner experience

- [ ] Synthetic A/B complete Listening, Reading, Writing, Integrated, Quest and real exam package journeys; scores, results and review rights match expected behavior.
- [ ] Quiz autosave and submit survive tab refresh, duplicate requests, two tabs, offline/reconnect, and account switch without double results or lost answers.
- [ ] Writing drafts, vocabulary cards, coins, purchases, equipment, daily awards, notifications and Live Arena remain correct across devices and teacher edits.
- [ ] Loading, saving, submitting and retry errors are visible and actionable. No infinite spinner or blank screen after permission denial, missing projection or token expiry.
- [ ] Compare staging baseline versus new journey for response time and failure rate; define acceptable bounds from measured baseline before the production switch.

## Gate D: production switch

- [ ] Release the compatible client/API first; verify real traffic uses new endpoints while old rules still apply. This phase does not close the current security finding.
- [ ] Have an operator, monitoring, verified backup and tested recovery procedure available during the rule switch.
- [ ] Deploy the verified rules once all gates pass. Smoke-test A/B/teacher, active exam, submit and result immediately; monitor permission-denied, command error and save latency.
- [ ] Keep the legacy source intact through the observation window. Do not reopen broad shared-workspace reads as an automatic rollback.

Current blockers: no Firebase staging project yet; Java/Rules Emulator not yet run; no staging backup/restore drill or live synthetic browser acceptance yet. Local code cutover (student API/UI mutations, scoring parity, Quest/package rewards, teacher projection refresh route/trigger, offline command queue, unit/build checks) is complete on `security/uid-boundary`. Production SEC-01/02 remain open until staging acceptance and final rule switch.
