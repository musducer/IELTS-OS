# Remediation roadmap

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
