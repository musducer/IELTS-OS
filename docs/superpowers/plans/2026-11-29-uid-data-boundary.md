# UID Data Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A signed-in student can access only their own profile, authorized exam content, attempts, drafts, cards and rewards; another student's UID and teacher answers/finance remain inaccessible, while the existing exam lifecycle keeps working.

**Architecture:** Keep the legacy workspace teacher-only during rollout. Build server-authoritative per-UID read models and mutation commands behind verified Firebase ID tokens; the browser uses only its UID-scoped paths and authenticated commands. Migrate without deleting the legacy source, then activate deny-by-default Firestore rules after two-account emulator and staging acceptance.

**Tech Stack:** React/TypeScript, Firebase Auth/Firestore/Admin, FastAPI/Python, Firebase Rules Emulator, existing unittest/Node/browser tests.

**Spec:** `docs/audit/SECURITY_MIGRATION.md` and `docs/audit/REMEDIATION_STATUS.md`.

## Global constraints

- No production migration, rule switch, cleanup or data writes before a verified staging export/restore and explicit rollout.
- All student mutation commands derive UID from verified token; never trust client `studentId`, score, coin delta, entitlement or answer key.
- Student exam view uses an explicit allow-list for nested fields, with private answers stored only in teacher/server documents.
- Teacher roles require a verified custom claim; email suffix is not an authorization boundary.
- Legacy data remains read-only for rollback until all clients have switched and counts/digests match.

## Review focus

- Account switching during pending write/replay must not update another UID.
- Missing/duplicate Auth mappings stop migration without a partial plan.
- Results and keys remain hidden before authorized submission/review.
- Multiple tabs/retries cannot double-award rewards or double-submit an attempt.
- Old client versions must fail closed when shared-document reads are removed.

## Task 1 — ownership and migration source

- [ ] Add two synthetic Auth accounts, teacher claim, workspace, drafts/cards/exams fixture; demonstrate old rules permit A to read/write B in Emulator (red).
- [ ] Extend offline planner to validate all owner mappings, per-exam audiences and nested secrets; add idempotent apply/dry-run command limited to staging service account and source digest.
- [ ] Verify no source deletion, destination path collisions or raw PII in stdout; test snapshot/restore on staging.

## Task 2 — server read models and exam commands

- [ ] Add authenticated `/api/student/bootstrap` that fetches only token UID's profile/history/results/exam catalogue and checks schema version.
- [ ] Add server-owned attempt start, autosave, submit and review commands with idempotent receipts and a grading boundary that never accepts client score/key.
- [ ] Add server-owned reward, purchase, Quest and Live Arena commands; test forged `studentId`/coins/answers, retries, stale versions and multi-account access.

## Task 3 — browser cutover

- [ ] Replace student listeners on `DB_DOC_REF`, `QUIZZES_COLLECTION_REF` and `LIVE_DOC_REF` with UID-only read models and commands; retain teacher path during migration.
- [ ] Move Writing drafts and vocabulary cards to UID paths; preserve local journal and owner-verified recovery.
- [ ] Remove student `syncData` writes to shared workspace; route each current mutation kind to a narrow server command, with logout/epoch guards and visible retry/error.

## Task 4 — rules and acceptance

- [ ] Test staged rules in Emulator: anonymous, student A, student B, claimed teacher, forged client scores/coins, exam answer-key reads, drafts/cards ownership and old client access.
- [ ] Run full browser lifecycle against staging with synthetic identities: login, teacher assignment, Listening/Reading/Writing/Integrated, Quest, offline/reconnect, purchase/reward and account switch.
- [ ] Compare source/target counts and hashes, restore drill, billing/AI alerts, then switch `firebase.json` to the tested rules and deploy in a reversible maintenance window.

## Current checkpoint

As of 2026-11-29, this is a work plan on `security/uid-boundary`. The production deployment is `main` commit `722a318`; it still uses the legacy shared rules. No task above is accepted as complete by the local tests already run for the earlier remediation.
