# SelfHeal auto-repair: Invoice.amount_cents type drift

## What happened
The upstream billing API changed `amount_cents` from `int` to `str`.

## Detection evidence
- drift kinds: ['type_mismatch']
- issues: 1

## Verification evidence
- patch applied: True
- drifted payload validates: True
- legacy payload still validates: True

## Review
Draft PR — human review required before merge.
Branch `selfheal/fix-invoice-drift` @ `2b91cd56`.
