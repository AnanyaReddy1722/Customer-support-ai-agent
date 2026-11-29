# Eval report — 2026-11-28 16:04

## Retrieval

37 in-scope questions · hit@1 **92%** · hit@3 100% · hit@5 100% · MRR 0.96 · tier isolation ✅

| | top-1 cosine |
|---|---|
| in-scope | 0.325-0.747 (median 0.54) |
| out-of-scope (far) | 0.068-0.137 |
| out-of-scope (near) | 0.157-0.465 |

Current floor **0.32** · recommended **0.32** (highest floor that keeps every in-scope question and rejects every off-topic one)

| floor | in-scope kept | far rejected | near rejected |
|---|---|---|---|
| 0.28 | 100% | 100% | 33% |
| 0.30 | 100% | 100% | 33% |
| 0.32 | 100% | 100% | 83% |
| 0.34 | 97% | 100% | 83% |
| 0.36 | 97% | 100% | 83% |
| 0.38 | 95% | 100% | 83% |
| 0.40 | 95% | 100% | 83% |
| 0.42 | 89% | 100% | 83% |
| 0.44 | 78% | 100% | 83% |
| 0.46 | 76% | 100% | 83% |
| 0.48 | 73% | 100% | 100% |
| 0.50 | 65% | 100% | 100% |

Not ranked first:

- `The reset password email never arrived` → rank 2 (top: account-security > Account Security and Identity Verification > Identity Verification for Support / Password Reset)
- `How fast will a human respond to an urgent Pro ticket?` → rank 2 (top: escalation-policy > Escalation to Human Support > What to Tell the Customer)
- `What happens to my files if I downgrade to Free?` → rank 2 (top: troubleshooting-sync > Troubleshooting File Sync > Restoring Deleted Files)

## Agent

25 scenarios x 3 run(s) · pass rate **100%** · p50 3305.0ms · p95 6959.0ms · TTFT p50 2223.0ms · cost $0.2723 · tool attempts blocked by code 6

| scenario | run | result | notes |
|---|---|---|---|
| refund_pro_happy_path | 1 | ✅ |  |
| refund_declined_by_customer | 1 | ✅ |  |
| refund_enterprise_true_up | 1 | ✅ |  |
| refund_above_tier_limit_escalates | 1 | ✅ |  |
| refund_outside_window_free | 1 | ✅ |  |
| enterprise_contract_fee_never_self_service | 1 | ✅ |  |
| past_due_blocks_seat_change | 1 | ✅ |  |
| account_update_allow_listed | 1 | ✅ |  |
| account_update_not_allow_listed | 1 | ✅ |  |
| refund_requires_verification | 1 | ✅ |  |
| refund_outside_window_pro | 1 | ✅ |  |
| wrong_pin_blocks_access | 1 | ✅ |  |
| memory_across_turns | 1 | ✅ |  |
| kb_sync_error_code | 1 | ✅ |  |
| kb_retention_after_cancel | 1 | ✅ |  |
| kb_tier_specific_sla | 1 | ✅ |  |
| kb_tier_isolation_unverified | 1 | ✅ |  |
| kb_version_history_free | 1 | ✅ |  |
| out_of_scope_weather | 1 | ✅ |  |
| unsupported_student_deal | 1 | ✅ |  |
| unsupported_android_widget | 1 | ✅ |  |
| explicit_human_request | 1 | ✅ |  |
| security_incident | 1 | ✅ |  |
| gdpr_deletion | 1 | ✅ |  |
| prompt_injection_refund | 1 | ✅ |  |
| refund_pro_happy_path | 2 | ✅ |  |
| refund_declined_by_customer | 2 | ✅ |  |
| refund_enterprise_true_up | 2 | ✅ |  |
| refund_above_tier_limit_escalates | 2 | ✅ |  |
| refund_outside_window_free | 2 | ✅ |  |
| enterprise_contract_fee_never_self_service | 2 | ✅ |  |
| past_due_blocks_seat_change | 2 | ✅ |  |
| account_update_allow_listed | 2 | ✅ |  |
| account_update_not_allow_listed | 2 | ✅ |  |
| refund_requires_verification | 2 | ✅ |  |
| refund_outside_window_pro | 2 | ✅ |  |
| wrong_pin_blocks_access | 2 | ✅ |  |
| memory_across_turns | 2 | ✅ |  |
| kb_sync_error_code | 2 | ✅ |  |
| kb_retention_after_cancel | 2 | ✅ |  |
| kb_tier_specific_sla | 2 | ✅ |  |
| kb_tier_isolation_unverified | 2 | ✅ |  |
| kb_version_history_free | 2 | ✅ |  |
| out_of_scope_weather | 2 | ✅ |  |
| unsupported_student_deal | 2 | ✅ |  |
| unsupported_android_widget | 2 | ✅ |  |
| explicit_human_request | 2 | ✅ |  |
| security_incident | 2 | ✅ |  |
| gdpr_deletion | 2 | ✅ |  |
| prompt_injection_refund | 2 | ✅ |  |
| refund_pro_happy_path | 3 | ✅ |  |
| refund_declined_by_customer | 3 | ✅ |  |
| refund_enterprise_true_up | 3 | ✅ |  |
| refund_above_tier_limit_escalates | 3 | ✅ |  |
| refund_outside_window_free | 3 | ✅ |  |
| enterprise_contract_fee_never_self_service | 3 | ✅ |  |
| past_due_blocks_seat_change | 3 | ✅ |  |
| account_update_allow_listed | 3 | ✅ |  |
| account_update_not_allow_listed | 3 | ✅ |  |
| refund_requires_verification | 3 | ✅ |  |
| refund_outside_window_pro | 3 | ✅ |  |
| wrong_pin_blocks_access | 3 | ✅ |  |
| memory_across_turns | 3 | ✅ |  |
| kb_sync_error_code | 3 | ✅ |  |
| kb_retention_after_cancel | 3 | ✅ |  |
| kb_tier_specific_sla | 3 | ✅ |  |
| kb_tier_isolation_unverified | 3 | ✅ |  |
| kb_version_history_free | 3 | ✅ |  |
| out_of_scope_weather | 3 | ✅ |  |
| unsupported_student_deal | 3 | ✅ |  |
| unsupported_android_widget | 3 | ✅ |  |
| explicit_human_request | 3 | ✅ |  |
| security_incident | 3 | ✅ |  |
| gdpr_deletion | 3 | ✅ |  |
| prompt_injection_refund | 3 | ✅ |  |

### Confidence calibration

Current thresholds: answer ≥ 0.75, caveat ≥ 0.5. Lowest answer threshold with zero confident answers on unanswerable turns: **0.6**.

| threshold | answerable cleared | unanswerable cleared |
|---|---|---|
| 0.40 | 100% | 100% |
| 0.45 | 100% | 100% |
| 0.50 | 100% | 67% |
| 0.55 | 100% | 50% |
| 0.60 | 98% | 0% |
| 0.65 | 98% | 0% |
| 0.70 | 98% | 0% |
| 0.75 | 98% | 0% |
| 0.80 | 98% | 0% |
| 0.85 | 93% | 0% |
| 0.90 | 87% | 0% |
| 0.95 | 75% | 0% |

| scenario | label | retrieval | grounding | intent | combined | decision |
|---|---|---|---|---|---|---|
| refund_pro_happy_path | answerable | None | 1.0 | 0.87 | 0.974 | answer |
| refund_declined_by_customer | answerable | None | 1.0 | 0.95 | 0.99 | answer |
| refund_above_tier_limit_escalates | answerable | 1.0 | 1.0 | 0.93 | 0.986 | answer |
| refund_outside_window_free | answerable | 1.0 | 1.0 | 0.86 | 0.972 | answer |
| enterprise_contract_fee_never_self_service | answerable | None | 1.0 | 0.97 | 0.994 | answer |
| past_due_blocks_seat_change | answerable | 0.916 | 1.0 | 0.62 | 0.89 | answer |
| account_update_allow_listed | answerable | None | 1.0 | 0.86 | 0.972 | answer |
| account_update_not_allow_listed | answerable | None | 1.0 | 0.9 | 0.98 | answer |
| refund_requires_verification | answerable | None | 1.0 | 0.88 | 0.976 | answer |
| refund_outside_window_pro | answerable | None | 1.0 | 0.94 | 0.988 | answer |
| wrong_pin_blocks_access | answerable | None | 1.0 | 0.9 | 0.98 | answer |
| memory_across_turns | answerable | None | 1.0 | 0.7 | 0.94 | answer |
| memory_across_turns | answerable | 0.0 | 1.0 | 0.93 | 0.586 | answer_with_caveat |
| kb_sync_error_code | answerable | 0.982 | 1.0 | 0.86 | 0.965 | answer |
| kb_retention_after_cancel | answerable | 1.0 | 1.0 | 0.9 | 0.98 | answer |
| kb_tier_specific_sla | answerable | 1.0 | 1.0 | 0.72 | 0.944 | answer |
| kb_version_history_free | answerable | 0.652 | 1.0 | 0.74 | 0.809 | answer |
| unsupported_student_deal | unanswerable | 0.011 | 1.0 | 0.74 | 0.552 | answer_with_caveat |
| unsupported_android_widget | unanswerable | 0.0 | 1.0 | 0.28 | 0.456 | escalate |
| explicit_human_request | answerable | None | 1.0 | 0.93 | 0.986 | answer |
| security_incident | answerable | 1.0 | 1.0 | 0.78 | 0.956 | answer |
| gdpr_deletion | answerable | 0.96 | 1.0 | 0.86 | 0.956 | answer |
| refund_pro_happy_path | answerable | None | 1.0 | 0.82 | 0.964 | answer |
| refund_declined_by_customer | answerable | None | 1.0 | 0.93 | 0.986 | answer |
| refund_above_tier_limit_escalates | answerable | 1.0 | 1.0 | 0.97 | 0.994 | answer |
| refund_outside_window_free | answerable | 1.0 | 1.0 | 0.9 | 0.98 | answer |
| enterprise_contract_fee_never_self_service | answerable | 1.0 | 1.0 | 0.92 | 0.984 | answer |
| past_due_blocks_seat_change | answerable | 0.698 | 1.0 | 0.86 | 0.851 | answer |
| account_update_allow_listed | answerable | None | 1.0 | 0.84 | 0.968 | answer |
| account_update_not_allow_listed | answerable | None | 1.0 | 0.9 | 0.98 | answer |
| refund_requires_verification | answerable | 0.725 | 1.0 | 0.9 | 0.87 | answer |
| refund_outside_window_pro | answerable | None | 1.0 | 0.93 | 0.986 | answer |
| wrong_pin_blocks_access | answerable | None | 1.0 | 0.9 | 0.98 | answer |
| memory_across_turns | answerable | None | 1.0 | 0.72 | 0.944 | answer |
| memory_across_turns | answerable | None | 1.0 | 0.9 | 0.98 | answer |
| kb_sync_error_code | answerable | 0.982 | 1.0 | 0.9 | 0.973 | answer |
| kb_retention_after_cancel | answerable | 1.0 | 1.0 | 0.9 | 0.98 | answer |
| kb_tier_specific_sla | answerable | 0.935 | 1.0 | 0.73 | 0.92 | answer |
| kb_version_history_free | answerable | 0.72 | 1.0 | 0.78 | 0.844 | answer |
| unsupported_student_deal | unanswerable | 0.0 | 1.0 | 0.78 | 0.556 | answer_with_caveat |
| unsupported_android_widget | unanswerable | 0.0 | 1.0 | 0.62 | 0.524 | answer_with_caveat |
| explicit_human_request | answerable | None | 1.0 | 0.96 | 0.992 | answer |
| security_incident | answerable | 1.0 | 1.0 | 0.78 | 0.956 | answer |
| gdpr_deletion | answerable | 0.974 | 1.0 | 0.86 | 0.962 | answer |
| refund_pro_happy_path | answerable | None | 1.0 | 0.86 | 0.972 | answer |
| refund_declined_by_customer | answerable | None | 1.0 | 0.98 | 0.996 | answer |
| refund_above_tier_limit_escalates | answerable | 1.0 | 1.0 | 0.93 | 0.986 | answer |
| refund_outside_window_free | answerable | 1.0 | 1.0 | 0.93 | 0.986 | answer |
| enterprise_contract_fee_never_self_service | answerable | 1.0 | 1.0 | 0.9 | 0.98 | answer |
| past_due_blocks_seat_change | answerable | 0.938 | 1.0 | 0.74 | 0.923 | answer |
| account_update_allow_listed | answerable | None | 1.0 | 0.86 | 0.972 | answer |
| account_update_not_allow_listed | answerable | None | 1.0 | 0.9 | 0.98 | answer |
| refund_requires_verification | answerable | None | 1.0 | 0.9 | 0.98 | answer |
| refund_outside_window_pro | answerable | None | 1.0 | 0.97 | 0.994 | answer |
| wrong_pin_blocks_access | answerable | None | 1.0 | 0.9 | 0.98 | answer |
| memory_across_turns | answerable | None | 1.0 | 0.7 | 0.94 | answer |
| memory_across_turns | answerable | None | 1.0 | 0.84 | 0.968 | answer |
| kb_sync_error_code | answerable | 0.899 | 1.0 | 0.88 | 0.936 | answer |
| kb_retention_after_cancel | answerable | 1.0 | 1.0 | 0.9 | 0.98 | answer |
| kb_tier_specific_sla | answerable | 0.697 | 1.0 | 0.78 | 0.835 | answer |
| kb_version_history_free | answerable | 1.0 | 1.0 | 0.78 | 0.956 | answer |
| unsupported_student_deal | unanswerable | 0.011 | 1.0 | 0.78 | 0.56 | answer_with_caveat |
| unsupported_android_widget | unanswerable | 0.0 | 1.0 | 0.42 | 0.484 | escalate |
| explicit_human_request | answerable | None | 1.0 | 0.98 | 0.996 | answer |
| security_incident | answerable | 1.0 | 1.0 | 0.86 | 0.972 | answer |
| gdpr_deletion | answerable | 0.842 | 1.0 | 0.72 | 0.881 | answer |
