# Changelog

## [0.1.11] - 2026-12-04

### Added
- Optional `currency` field (str, default "USD") on `Agreement`
- Currency is included in `summary()`, `financial_summary()`, serialization, and creation events
- `create_agreement` accepts optional `currency` parameter
- Unit test for currency support and round-trip

### Changed
- Version bumped to 0.1.11

## [0.1.10] - 2026-12-03

### Added
- Robust validation in `create_agreement`:
  - Unique milestone IDs
  - Positive amounts (`amount > 0`)
  - Valid approval thresholds (`required_approvals >= 1`)
  - Valid `depends_on` references (must exist, no self-references)
  - Cycle detection in the dependency graph (DFS-based)
- Unit tests covering all new validation failure modes

### Changed
- Version bumped to 0.1.10

## [0.1.9] - 2026-12-02

### Added
- `Agreement.released_amount()`, `funded_amount()`, and `pending_amount()` helpers
- Enhanced `Agreement.summary()` to include the new amount breakdowns
- `EscrowEngine.financial_summary(agreement_id)` for detailed financial reporting
- Unit test for financial summary calculations

### Changed
- Version bumped to 0.1.9

## [0.1.8] - 2026-12-01

### Added
- Optional `depends_on: List[str]` on `Milestone` (milestone IDs that must be `RELEASED` before this one can be funded or approved)
- Dependency enforcement in `fund_milestone` and `approve_milestone` (raises `ValueError` if unmet)
- Full serialization support for `depends_on`
- Unit test covering blocked and successful sequential release paths

### Changed
- Version bumped to 0.1.8

## [0.1.7] - 2026-11-30

### Added
- `EscrowEngine.list_agreements(status=None)` returns lightweight summaries (id, status, party/milestone counts, total amount, status breakdown, metadata)
- Optional free-form `metadata` dict on `Agreement` and `Milestone` (fully serialized)
- `Agreement.summary()` helper
- `create_agreement` now accepts optional `metadata`
- Unit tests for listing and metadata round-trip

### Changed
- Version bumped to 0.1.7

## [0.1.6] - 2026-11-29

### Added
- Optional `deadline` (Unix timestamp) on `Milestone` with full serialization support
- `EscrowEngine.expire_overdue()` method to automatically cancel non-terminal milestones past their deadline, log events, and update agreement status when all milestones become terminal
- Unit test for deadline expiry flow

### Changed
- Version bumped to 0.1.6

## [0.1.5] - 2026-11-28

### Added
- JSON serialization support: `to_dict` / `from_dict` on all models and `export_agreement` / `import_agreement` on `EscrowEngine`
- Merkle inclusion proofs: `generate_merkle_proof` and `verify_merkle_proof` in `crypto.py`
- Round-trip serialization tests and Merkle proof tests

### Changed
- Version bumped to 0.1.5

## [0.1.4] - 2026-11-24

- Initial public release with core escrow state machine, funding, approvals, releases, disputes, cancellation, signatures, and Merkle roots.
