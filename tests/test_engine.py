"""Core tests for the escrow engine."""

import pytest
import time

from py_escrow.crypto import generate_key, verify
from py_escrow.engine import EscrowEngine
from py_escrow.models import Milestone, MilestoneStatus, Party


def test_full_happy_path():
    engine = EscrowEngine()
    k1, k2, k3 = generate_key(), generate_key(), generate_key()
    parties = [
        Party("a", "payer", k1),
        Party("b", "payee", k2),
        Party("c", "arb", k3),
    ]
    milestones = [
        Milestone("m1", "Phase 1", 1000, required_approvals=2),
        Milestone("m2", "Phase 2", 2000, required_approvals=1),
    ]

    agr = engine.create_agreement("test-1", parties, milestones)
    assert agr.status.value == "draft"

    engine.activate("test-1", "a", k1)
    assert agr.status.value == "active"

    engine.fund_milestone("test-1", "m1", "a", k1)
    assert agr.milestones[0].status == MilestoneStatus.FUNDED

    engine.approve_milestone("test-1", "m1", "a", k1)
    engine.approve_milestone("test-1", "m1", "b", k2)
    assert agr.milestones[0].status == MilestoneStatus.APPROVED

    engine.release_milestone("test-1", "m1", "a", k1)
    assert agr.milestones[0].status == MilestoneStatus.RELEASED

    engine.fund_milestone("test-1", "m2", "a", k1)
    engine.approve_milestone("test-1", "m2", "b", k2)
    engine.release_milestone("test-1", "m2", "a", k1)
    assert agr.status.value == "completed"

    root = engine.update_merkle("test-1")
    assert len(root) == 32
    assert len(agr.events) >= 8
    assert engine.verify_event_signatures("test-1") is True


def test_dispute_flow():
    engine = EscrowEngine()
    k1, k2 = generate_key(), generate_key()
    parties = [Party("a", "payer", k1), Party("b", "payee", k2)]
    milestones = [Milestone("m1", "Work", 500, 1)]

    engine.create_agreement("d1", parties, milestones)
    engine.activate("d1", "a", k1)
    engine.open_dispute("d1", "m1", "a", "Quality issues", k1)

    agr = engine.agreements["d1"]
    assert agr.status.value == "disputed"
    assert agr.milestones[0].status == MilestoneStatus.DISPUTED
    assert engine.verify_event_signatures("d1") is True


def test_resolve_dispute_release():
    engine = EscrowEngine()
    k1, k2, k3 = generate_key(), generate_key(), generate_key()
    parties = [
        Party("a", "payer", k1),
        Party("b", "payee", k2),
        Party("c", "arbitrator", k3),
    ]
    milestones = [Milestone("m1", "Work", 1000, 1)]

    engine.create_agreement("r1", parties, milestones)
    engine.activate("r1", "a", k1)
    engine.open_dispute("r1", "m1", "a", "Incomplete delivery", k1)

    engine.resolve_dispute("r1", "m1", "c", "release", k3)

    agr = engine.agreements["r1"]
    assert agr.milestones[0].status == MilestoneStatus.RELEASED
    assert agr.status.value == "completed"
    assert engine.verify_event_signatures("r1") is True


def test_resolve_dispute_cancel():
    engine = EscrowEngine()
    k1, k2, k3 = generate_key(), generate_key(), generate_key()
    parties = [
        Party("a", "payer", k1),
        Party("b", "payee", k2),
        Party("c", "arbitrator", k3),
    ]
    milestones = [Milestone("m1", "Work", 1000, 1)]

    engine.create_agreement("r2", parties, milestones)
    engine.activate("r2", "a", k1)
    engine.open_dispute("r2", "m1", "b", "Non-payment", k2)

    engine.resolve_dispute("r2", "m1", "c", "cancel", k3)

    agr = engine.agreements["r2"]
    assert agr.milestones[0].status == MilestoneStatus.CANCELLED
    assert agr.status.value == "completed"


def test_resolve_dispute_requires_arbitrator():
    engine = EscrowEngine()
    k1, k2 = generate_key(), generate_key()
    parties = [Party("a", "payer", k1), Party("b", "payee", k2)]
    milestones = [Milestone("m1", "Work", 500, 1)]

    engine.create_agreement("r3", parties, milestones)
    engine.activate("r3", "a", k1)
    engine.open_dispute("r3", "m1", "a", "issue", k1)

    with pytest.raises(PermissionError):
        engine.resolve_dispute("r3", "m1", "a", "release", k1)


def test_unauthorized_rejected():
    engine = EscrowEngine()
    k1 = generate_key()
    parties = [Party("a", "payer", k1)]
    milestones = [Milestone("m1", "Work", 100, 1)]
    engine.create_agreement("u1", parties, milestones)

    with pytest.raises(PermissionError):
        engine.activate("u1", "stranger", generate_key())


def test_wrong_key_rejected():
    engine = EscrowEngine()
    k1 = generate_key()
    wrong_key = generate_key()
    parties = [Party("a", "payer", k1)]
    milestones = [Milestone("m1", "Work", 100, 1)]
    engine.create_agreement("u2", parties, milestones)

    with pytest.raises(PermissionError):
        engine.activate("u2", "a", wrong_key)


def test_fund_milestone():
    engine = EscrowEngine()
    k1 = generate_key()
    parties = [Party("a", "payer", k1)]
    milestones = [Milestone("m1", "Work", 100, 1)]
    engine.create_agreement("f1", parties, milestones)
    engine.activate("f1", "a", k1)
    engine.fund_milestone("f1", "m1", "a", k1)

    agr = engine.agreements["f1"]
    assert agr.milestones[0].status == MilestoneStatus.FUNDED
    assert engine.verify_event_signatures("f1") is True


def test_cancel_agreement_before_release():
    engine = EscrowEngine()
    k1, k2 = generate_key(), generate_key()
    parties = [Party("a", "payer", k1), Party("b", "payee", k2)]
    milestones = [Milestone("m1", "Work", 500, 1)]

    engine.create_agreement("c1", parties, milestones)
    engine.activate("c1", "a", k1)
    engine.fund_milestone("c1", "m1", "a", k1)

    engine.cancel_agreement("c1", "a", k1, reason="Mutual agreement to cancel")

    agr = engine.agreements["c1"]
    assert agr.status.value == "cancelled"
    assert agr.milestones[0].status == MilestoneStatus.CANCELLED
    assert engine.verify_event_signatures("c1") is True


def test_cancel_agreement_blocked_after_release():
    engine = EscrowEngine()
    k1, k2 = generate_key(), generate_key()
    parties = [Party("a", "payer", k1), Party("b", "payee", k2)]
    milestones = [Milestone("m1", "Work", 500, 1)]

    engine.create_agreement("c2", parties, milestones)
    engine.activate("c2", "a", k1)
    engine.fund_milestone("c2", "m1", "a", k1)
    engine.approve_milestone("c2", "m1", "b", k2)
    engine.release_milestone("c2", "m1", "a", k1)

    with pytest.raises(PermissionError):
        engine.cancel_agreement("c2", "a", k1, reason="Too late")


def test_arbitrator_can_cancel_after_release():
    engine = EscrowEngine()
    k1, k2, k3 = generate_key(), generate_key(), generate_key()
    parties = [
        Party("a", "payer", k1),
        Party("b", "payee", k2),
        Party("c", "arbitrator", k3),
    ]
    milestones = [
        Milestone("m1", "Phase 1", 1000, 1),
        Milestone("m2", "Phase 2", 2000, 1),
    ]

    engine.create_agreement("c3", parties, milestones)
    engine.activate("c3", "a", k1)
    engine.fund_milestone("c3", "m1", "a", k1)
    engine.approve_milestone("c3", "m1", "b", k2)
    engine.release_milestone("c3", "m1", "a", k1)

    engine.cancel_agreement("c3", "c", k3, reason="Force majeure - remaining work impossible")

    agr = engine.agreements["c3"]
    assert agr.status.value == "cancelled"
    assert agr.milestones[0].status == MilestoneStatus.RELEASED
    assert agr.milestones[1].status == MilestoneStatus.CANCELLED
    assert engine.verify_event_signatures("c3") is True


def test_serialization_roundtrip():
    engine = EscrowEngine()
    k1 = generate_key()
    parties = [Party("a", "payer", k1)]
    milestones = [Milestone("m1", "Work", 100, 1)]
    engine.create_agreement("ser-1", parties, milestones)
    engine.activate("ser-1", "a", k1)
    engine.fund_milestone("ser-1", "m1", "a", k1)

    exported = engine.export_agreement("ser-1")
    assert isinstance(exported, dict)
    assert exported["agreement_id"] == "ser-1"
    assert exported["status"] == "active"

    # Import into a fresh engine
    engine2 = EscrowEngine()
    imported = engine2.import_agreement(exported)
    assert imported.agreement_id == "ser-1"
    assert imported.status.value == "active"
    assert len(imported.milestones) == 1
    assert imported.milestones[0].status == MilestoneStatus.FUNDED
    assert engine2.verify_event_signatures("ser-1") is True


def test_milestone_deadline_expiry():
    engine = EscrowEngine()
    k1 = generate_key()
    parties = [Party("a", "payer", k1)]
    past_deadline = time.time() - 3600  # 1 hour ago
    future_deadline = time.time() + 3600  # 1 hour from now
    milestones = [
        Milestone("m1", "Overdue work", 1000, required_approvals=1, deadline=past_deadline),
        Milestone("m2", "Future work", 2000, required_approvals=1, deadline=future_deadline),
    ]

    engine.create_agreement("exp-1", parties, milestones)
    engine.activate("exp-1", "a", k1)

    expired = engine.expire_overdue("exp-1")
    assert "m1" in expired
    assert "m2" not in expired

    agr = engine.agreements["exp-1"]
    assert agr.milestones[0].status == MilestoneStatus.CANCELLED
    assert agr.milestones[1].status == MilestoneStatus.PENDING
    assert any(e.event_type == "milestone_expired" for e in agr.events)


def test_list_agreements_and_metadata():
    engine = EscrowEngine()
    k1 = generate_key()
    parties = [Party("a", "payer", k1)]
    m1 = Milestone("m1", "Work", 1000, metadata={"phase": 1, "ref": "INV-001"})
    engine.create_agreement(
        "list-1",
        parties,
        [m1],
        metadata={"external_id": "CONTRACT-42", "tags": ["freelance"]},
    )
    engine.activate("list-1", "a", k1)

    summaries = engine.list_agreements()
    assert len(summaries) == 1
    s = summaries[0]
    assert s["agreement_id"] == "list-1"
    assert s["status"] == "active"
    assert s["total_amount"] == 1000
    assert s["metadata"]["external_id"] == "CONTRACT-42"
    assert s["milestone_status_counts"]["pending"] == 1

    active_only = engine.list_agreements(status="active")
    assert len(active_only) == 1
    assert engine.list_agreements(status="completed") == []

    # Metadata survives export/import
    exported = engine.export_agreement("list-1")
    engine2 = EscrowEngine()
    imported = engine2.import_agreement(exported)
    assert imported.metadata["external_id"] == "CONTRACT-42"
    assert imported.milestones[0].metadata["ref"] == "INV-001"


def test_milestone_dependencies():
    engine = EscrowEngine()
    k1, k2 = generate_key(), generate_key()
    parties = [Party("a", "payer", k1), Party("b", "payee", k2)]
    milestones = [
        Milestone("m1", "Phase 1", 1000, required_approvals=1),
        Milestone("m2", "Phase 2", 2000, required_approvals=1, depends_on=["m1"]),
    ]

    engine.create_agreement("dep-1", parties, milestones)
    engine.activate("dep-1", "a", k1)

    # Cannot fund or approve m2 before m1 is released
    with pytest.raises(ValueError, match="depends on"):
        engine.fund_milestone("dep-1", "m2", "a", k1)

    with pytest.raises(ValueError, match="depends on"):
        engine.approve_milestone("dep-1", "m2", "b", k2)

    # Complete m1
    engine.fund_milestone("dep-1", "m1", "a", k1)
    engine.approve_milestone("dep-1", "m1", "b", k2)
    engine.release_milestone("dep-1", "m1", "a", k1)

    # Now m2 is allowed
    engine.fund_milestone("dep-1", "m2", "a", k1)
    engine.approve_milestone("dep-1", "m2", "b", k2)
    engine.release_milestone("dep-1", "m2", "a", k1)

    agr = engine.agreements["dep-1"]
    assert agr.status.value == "completed"
    assert agr.milestones[1].depends_on == ["m1"]
    assert engine.verify_event_signatures("dep-1") is True

    # Round-trip preserves depends_on
    exported = engine.export_agreement("dep-1")
    engine2 = EscrowEngine()
    imported = engine2.import_agreement(exported)
    assert imported.milestones[1].depends_on == ["m1"]


def test_financial_summary():
    engine = EscrowEngine()
    k1, k2 = generate_key(), generate_key()
    parties = [Party("a", "payer", k1), Party("b", "payee", k2)]
    milestones = [
        Milestone("m1", "Phase 1", 1000, required_approvals=1),
        Milestone("m2", "Phase 2", 2500, required_approvals=1),
        Milestone("m3", "Phase 3", 1500, required_approvals=1),
    ]

    engine.create_agreement("fin-1", parties, milestones)
    engine.activate("fin-1", "a", k1)

    # Initial: nothing funded or released
    fin = engine.financial_summary("fin-1")
    assert fin["total_amount"] == 5000
    assert fin["released_amount"] == 0
    assert fin["funded_amount"] == 0
    assert fin["pending_amount"] == 5000

    # Fund and release m1
    engine.fund_milestone("fin-1", "m1", "a", k1)
    engine.approve_milestone("fin-1", "m1", "b", k2)
    engine.release_milestone("fin-1", "m1", "a", k1)

    fin = engine.financial_summary("fin-1")
    assert fin["released_amount"] == 1000
    assert fin["funded_amount"] == 1000
    assert fin["pending_amount"] == 4000

    # Fund m2 (not yet released)
    engine.fund_milestone("fin-1", "m2", "a", k1)
    fin = engine.financial_summary("fin-1")
    assert fin["released_amount"] == 1000
    assert fin["funded_amount"] == 3500
    assert fin["pending_amount"] == 4000

    # Cancel remaining via arbitrator would adjust, but verify current state
    agr = engine.agreements["fin-1"]
    assert agr.released_amount() == 1000
    assert agr.funded_amount() == 3500
    assert agr.pending_amount() == 4000
    assert agr.summary()["released_amount"] == 1000


def test_create_agreement_validation():
    """Test robust validation on agreement creation."""
    engine = EscrowEngine()
    k1 = generate_key()
    parties = [Party("a", "payer", k1)]

    # Duplicate milestone ID
    with pytest.raises(ValueError, match="Duplicate milestone ID"):
        engine.create_agreement(
            "bad-dup",
            parties,
            [
                Milestone("m1", "Work", 100),
                Milestone("m1", "Other", 200),
            ],
        )

    # Non-positive amount
    with pytest.raises(ValueError, match="amount must be positive"):
        engine.create_agreement(
            "bad-amount",
            parties,
            [Milestone("m1", "Work", 0)],
        )

    with pytest.raises(ValueError, match="amount must be positive"):
        engine.create_agreement(
            "bad-amount2",
            parties,
            [Milestone("m1", "Work", -50)],
        )

    # Invalid required_approvals
    with pytest.raises(ValueError, match="required_approvals must be >= 1"):
        engine.create_agreement(
            "bad-approvals",
            parties,
            [Milestone("m1", "Work", 100, required_approvals=0)],
        )

    # Self-dependency
    with pytest.raises(ValueError, match="cannot depend on itself"):
        engine.create_agreement(
            "bad-self",
            parties,
            [Milestone("m1", "Work", 100, depends_on=["m1"])],
        )

    # Unknown dependency
    with pytest.raises(ValueError, match="depends on unknown milestone"):
        engine.create_agreement(
            "bad-unknown",
            parties,
            [Milestone("m1", "Work", 100, depends_on=["m99"])],
        )

    # Cycle: m1 -> m2 -> m1
    with pytest.raises(ValueError, match="Cyclic dependency"):
        engine.create_agreement(
            "bad-cycle",
            parties,
            [
                Milestone("m1", "A", 100, depends_on=["m2"]),
                Milestone("m2", "B", 200, depends_on=["m1"]),
            ],
        )

    # Longer cycle
    with pytest.raises(ValueError, match="Cyclic dependency"):
        engine.create_agreement(
            "bad-cycle2",
            parties,
            [
                Milestone("m1", "A", 100, depends_on=["m2"]),
                Milestone("m2", "B", 200, depends_on=["m3"]),
                Milestone("m3", "C", 300, depends_on=["m1"]),
            ],
        )

    # Valid complex graph should succeed
    valid = [
        Milestone("m1", "Root", 100),
        Milestone("m2", "Child", 200, depends_on=["m1"]),
        Milestone("m3", "Other", 300, depends_on=["m1"]),
    ]
    agr = engine.create_agreement("good", parties, valid)
    assert agr.agreement_id == "good"
    assert len(agr.milestones) == 3


def test_currency_support():
    """Test optional currency field on agreements."""
    engine = EscrowEngine()
    k1 = generate_key()
    parties = [Party("a", "payer", k1)]
    milestones = [Milestone("m1", "Work", 1000)]

    # Default currency
    agr = engine.create_agreement("cur-default", parties, milestones)
    assert agr.currency == "USD"
    assert engine.financial_summary("cur-default")["currency"] == "USD"
    assert agr.summary()["currency"] == "USD"

    # Custom currency
    agr2 = engine.create_agreement("cur-eur", parties, milestones, currency="EUR")
    assert agr2.currency == "EUR"
    fin = engine.financial_summary("cur-eur")
    assert fin["currency"] == "EUR"

    # Round-trip
    exported = engine.export_agreement("cur-eur")
    assert exported["currency"] == "EUR"
    engine2 = EscrowEngine()
    imported = engine2.import_agreement(exported)
    assert imported.currency == "EUR"
    assert engine2.financial_summary("cur-eur")["currency"] == "EUR"
