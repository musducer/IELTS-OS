# Remediation roadmap — 11 December 2026

The plan below is the current audit roadmap. The older roadmap retained farther down is historical and describes a previous Firestore authorization model; do not treat its SEC-01/SEC-02 as open without rechecking the active rules. The user subsequently authorized deployment after a safe cutover; staging acceptance remains a gate for security changes.

| Order | Work | Acceptance / release guard |
|---|---|---|
| 1 — Localized fixes in this branch | UI-01, ED-01, PAR-01, CNT-01 | Python/Node/Playwright regression, type check and build; teacher save/reopen and student Flow-chart real-DOCX smoke tests in staging. |
| 2 — Score and answer durability | SC-01, DATA-03, UI-02 | Local fixes and regressions pass. Verify real DOCX, same-attempt reload, notes edit/remove, teacher preview and student attempt on staging. Legacy groups with identical metadata need teacher review. |
| 3 — Security cutover | SEC-03, SEC-04, AUTH-03 | Live production Storage source was compared; revised read access is compatible and teacher claims verified. Storage emulator and dry run pass, rollback ruleset saved; verify audio after rule publish. Vocab game and claim-driven UI still need authenticated student/teacher acceptance before application rollout. |
| 4 — Recovery and operations | REL-02, OPS-02 | Cross-device resume requires a new API and UX; do not ship a partial annotation migration. Cache-empty mitigation is local; reproduce the Edge incident with protected pending work. |
| 5 — Broad acceptance | All modules in [full audit](FULL_SYSTEM_AUDIT.md) | Authenticated teacher/student workflows on staging, responsive and accessibility checks, real DOCX corpus comparison. |

No destructive data migration is part of this branch. Staging has no Storage bucket and the user does not want new billing; the Storage rule can be released separately only with its emulator/production-compatibility evidence and rollback. Do not infer that this validates the application reward or exam UX. The remaining cross-device resume and startup profiling observations are separately tracked.

## Historical plan (prior audit)

Chỉ là kế hoạch có thể review, chưa sửa code/deploy. Mỗi phase cần staging acceptance trước rollout.

| Phase | Actions / finding IDs | Dependency / acceptance |
|---|---|---|
| 0 — Immediate containment | DATA-01, SEC-01/02, OPS-01: bảo toàn pending work; xác minh deployed rules/backup; hạn chế thao tác ghi từ phiên zero; rà IAM/provider usage bằng operator | Không clear storage hay siết toàn shared doc tức thì; lưu metadata baseline, có phương án restore |
| 1 — Critical security/data loss | DATA-01: server-only ID preservation + explicit delete/revision; SEC-01/02: migrate private/public/per-UID read models và trusted score/coin commands | REG-01..05/12 PASS emulator; old client không bypass; rollback không mở lại toàn DB |
| 2 — Auth hardening | AUTH-01/02, REL-01: fail-closed token/role, sync caller headers, UID epoch/cancel/reset, guarded storage | REG-06/07/10/11; teacher/student login và WritingFeedback không bị chặn oan |
| Upload containment song song phase 0–2 | DEP-01: kiểm version live, upgrade stack có regression; request/concurrency limits trước multipart parsing | REG-19 + parser/audio/batch suites; không thực thi DoS production |
| 3 — Reliability/regression | SYNC-01, DATA-02, API-01: hydrate/error state; quarantine intents; durable idempotency; media typo+SSRF tests; real Edge root cause | REG-05/09/13/14/15; đủ acceptance Edge; không đổi cache policy Range |
| 4 — Performance/architecture | AI-01, ARCH-01: quota atomic; đo bundle/listener/write amplification, tách sync/auth và contract dần; xử lý lint có ưu tiên | Load/cost fixtures REG-08/16/18; measurement trước tối ưu, không rewrite toàn app |
| 5 — Operational resilience | OPS-01, AI-01: backup/restore drill, auth/write/zero/spend alerts, release rollback, dependency/secret scans CI | REG-17; operator xác minh RPO/RTO, hosting headers/retention, provider policy |

Thứ tự thực thi quan trọng nhất: backup/evidence → chặn semantic overwrite → quyền dữ liệu/answer separation → API auth và upload dependency → account epoch → hydration/Edge → journals/quotas → external media/regressions → incremental architecture → monitoring/restore. Việc đã có unit tests hoặc build PASS không cho phép bỏ bước emulator/browser và data migration review.
