"""Escrow state machine."""

from typing import Dict, List, Optional, Any, Set
import time

from .crypto import merkle_root, sign, verify
from .models import (
    Agreement,
    AgreementStatus,
    Event,
    Milestone,
    MilestoneStatus,
    Party,
)


class EscrowEngine:
    def __init__(self):
        self.agreements: Dict[str, Agreement] = {}

    def create_agreement(
        self,
        agreement_id: str,
        parties: List[Party],
        milestones: List[Milestone],
        metadata: Optional[Dict[str, Any]] = None,
        currency: str = "USD",
    ) -> Agreement:
        if agreement_id in self.agreements:
            raise ValueError("Agreement ID already exists")
        if not parties:
            raise ValueError("At least one party is required")
        if not milestones:
            raise ValueError("At least one milestone is required")

        self._validate_milestones(milestones)

        agreement = Agreement(
            agreement_id=agreement_id,
            parties=parties,
            milestones=milestones,
            metadata=metadata or {},
            currency=currency,
        )
        self.agreements[agreement_id] = agreement
        self._append_event(agreement, "agreement_created", {"id": agreement_id, "currency": currency})
        return agreement

    def list_agreements(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """Return lightweight summaries of agreements.

        Optional status filter (e.g. "active", "completed"). Case-insensitive.
        """
        results = []
        target = status.lower() if status else None
        for agr in self.agreements.values():
            if target is None or agr.status.value == target:
                results.append(agr.summary())
        return results

    def financial_summary(self, agreement_id: str) -> Dict[str, Any]:
        """Return a detailed financial breakdown for an agreement.

        Includes total, released, funded, and pending amounts plus status counts and currency.
        """
        agreement = self._get(agreement_id)
        return {
            "agreement_id": agreement.agreement_id,
            "status": agreement.status.value,
            "total_amount": agreement.total_amount(),
            "released_amount": agreement.released_amount(),
            "funded_amount": agreement.funded_amount(),
            "pending_amount": agreement.pending_amount(),
            "currency": agreement.currency,
            "milestone_status_counts": agreement.summary()["milestone_status_counts"],
        }

    def activate(self, agreement_id: str, signer_id: str, key: bytes) -> Agreement:
        agreement = self._get(agreement_id)
        if agreement.status != AgreementStatus.DRAFT:
            raise ValueError("Only draft agreements can be activated")
        self._verify_signer(agreement, signer_id, key)
        self._append_event(
            agreement,
            "activated",
            {"by": signer_id},
            signer_id=signer_id,
            key=key,
        )
        agreement.status = AgreementStatus.ACTIVE
        return agreement

    def fund_milestone(
        self,
        agreement_id: str,
        milestone_id: str,
        signer_id: str,
        key: bytes,
    ) -> Agreement:
        """Mark a milestone as funded (typically by the payer)."""
        agreement = self._get(agreement_id)
        if agreement.status != AgreementStatus.ACTIVE:
            raise ValueError("Agreement is not active")
        milestone = self._get_milestone(agreement, milestone_id)
        if milestone.status != MilestoneStatus.PENDING:
            raise ValueError("Only pending milestones can be funded")
        self._check_dependencies(agreement, milestone)
        self._verify_signer(agreement, signer_id, key)
        milestone.status = MilestoneStatus.FUNDED
        self._append_event(
            agreement,
            "milestone_funded",
            {"milestone": milestone_id, "by": signer_id, "amount": milestone.amount},
            signer_id=signer_id,
            key=key,
        )
        return agreement

    def approve_milestone(
        self,
        agreement_id: str,
        milestone_id: str,
        signer_id: str,
        key: bytes,
    ) -> Agreement:
        agreement = self._get(agreement_id)
        if agreement.status != AgreementStatus.ACTIVE:
            raise ValueError("Agreement is not active")
        milestone = self._get_milestone(agreement, milestone_id)
        if milestone.status not in (MilestoneStatus.PENDING, MilestoneStatus.FUNDED):
            raise ValueError("Milestone not in approvable state")
        if signer_id in milestone.approvals:
            raise ValueError("Already approved by this party")

        self._check_dependencies(agreement, milestone)
        self._verify_signer(agreement, signer_id, key)
        milestone.approvals.append(signer_id)
        self._append_event(
            agreement,
            "milestone_approved",
            {"milestone": milestone_id, "by": signer_id},
            signer_id=signer_id,
            key=key,
        )

        if len(milestone.approvals) >= milestone.required_approvals:
            milestone.status = MilestoneStatus.APPROVED
            self._append_event(
                agreement,
                "milestone_ready",
                {"milestone": milestone_id},
            )
        return agreement

    def release_milestone(
        self,
        agreement_id: str,
        milestone_id: str,
        signer_id: str,
        key: bytes,
    ) -> Agreement:
        agreement = self._get(agreement_id)
        milestone = self._get_milestone(agreement, milestone_id)
        if milestone.status != MilestoneStatus.APPROVED:
            raise ValueError("Milestone must be approved before release")
        self._verify_signer(agreement, signer_id, key)

        milestone.status = MilestoneStatus.RELEASED
        milestone.released_at = time.time()
        self._append_event(
            agreement,
            "milestone_released",
            {"milestone": milestone_id, "amount": milestone.amount, "by": signer_id},
            signer_id=signer_id,
            key=key,
        )

        if all(m.status == MilestoneStatus.RELEASED for m in agreement.milestones):
            agreement.status = AgreementStatus.COMPLETED
            self._append_event(agreement, "agreement_completed", {})
        return agreement

    def open_dispute(
        self,
        agreement_id: str,
        milestone_id: str,
        signer_id: str,
        reason: str,
        key: bytes,
    ) -> Agreement:
        agreement = self._get(agreement_id)
        milestone = self._get_milestone(agreement, milestone_id)
        self._verify_signer(agreement, signer_id, key)
        milestone.status = MilestoneStatus.DISPUTED
        agreement.status = AgreementStatus.DISPUTED
        self._append_event(
            agreement,
            "dispute_opened",
            {"milestone": milestone_id, "reason": reason, "by": signer_id},
            signer_id=signer_id,
            key=key,
        )
        return agreement

    def resolve_dispute(
        self,
        agreement_id: str,
        milestone_id: str,
        arbitrator_id: str,
        outcome: str,  # "release" or "cancel"
        key: bytes,
    ) -> Agreement:
        """Arbitrator resolves a disputed milestone.

        outcome="release" marks it RELEASED and continues the agreement.
        outcome="cancel" marks it CANCELLED and may complete or keep the agreement disputed.
        """
        if outcome not in ("release", "cancel"):
            raise ValueError("outcome must be 'release' or 'cancel'")

        agreement = self._get(agreement_id)
        milestone = self._get_milestone(agreement, milestone_id)
        if milestone.status != MilestoneStatus.DISPUTED:
            raise ValueError("Milestone is not in disputed state")

        arb = self._verify_signer(agreement, arbitrator_id, key)
        if arb.role != "arbitrator":
            raise PermissionError("Only an arbitrator can resolve disputes")

        if outcome == "release":
            milestone.status = MilestoneStatus.RELEASED
            milestone.released_at = time.time()
            event_type = "dispute_resolved_release"
        else:
            milestone.status = MilestoneStatus.CANCELLED
            event_type = "dispute_resolved_cancel"

        self._append_event(
            agreement,
            event_type,
            {"milestone": milestone_id, "by": arbitrator_id, "outcome": outcome},
            signer_id=arbitrator_id,
            key=key,
        )

        # If all milestones are now terminal (RELEASED or CANCELLED), mark agreement completed
        terminal = {MilestoneStatus.RELEASED, MilestoneStatus.CANCELLED}
        if all(m.status in terminal for m in agreement.milestones):
            agreement.status = AgreementStatus.COMPLETED
            self._append_event(agreement, "agreement_completed", {})
        else:
            # Restore to ACTIVE if no other open disputes
            if not any(m.status == MilestoneStatus.DISPUTED for m in agreement.milestones):
                agreement.status = AgreementStatus.ACTIVE

        return agreement

    def cancel_agreement(
        self,
        agreement_id: str,
        signer_id: str,
        key: bytes,
        reason: str = "",
    ) -> Agreement:
        """Cancel the entire agreement.

        Parties may cancel only if no milestones have been released.
        Arbitrators may cancel at any time (useful for force-majeure or mutual agreement).
        All non-terminal milestones are marked CANCELLED.
        """
        agreement = self._get(agreement_id)
        if agreement.status in (AgreementStatus.COMPLETED, AgreementStatus.CANCELLED):
            raise ValueError("Agreement is already in a terminal state")

        party = self._verify_signer(agreement, signer_id, key)

        has_releases = any(
            m.status == MilestoneStatus.RELEASED for m in agreement.milestones
        )
        if has_releases and party.role != "arbitrator":
            raise PermissionError(
                "Cannot cancel an agreement with released milestones unless you are an arbitrator"
            )

        agreement.status = AgreementStatus.CANCELLED
        for m in agreement.milestones:
            if m.status not in (MilestoneStatus.RELEASED, MilestoneStatus.CANCELLED):
                m.status = MilestoneStatus.CANCELLED

        self._append_event(
            agreement,
            "agreement_cancelled",
            {"by": signer_id, "reason": reason},
            signer_id=signer_id,
            key=key,
        )
        return agreement

    def expire_overdue(self, agreement_id: str, now: Optional[float] = None) -> List[str]:
        """Cancel non-terminal milestones whose deadline has passed.

        Returns the list of milestone IDs that were expired.
        Updates agreement status to COMPLETED if all milestones become terminal.
        Events are unsigned (system-generated).
        """
        agreement = self._get(agreement_id)
        if now is None:
            now = time.time()

        expired_ids: List[str] = []
        terminal = {MilestoneStatus.RELEASED, MilestoneStatus.CANCELLED}

        for milestone in agreement.milestones:
            if (
                milestone.deadline is not None
                and milestone.deadline < now
                and milestone.status not in terminal
            ):
                milestone.status = MilestoneStatus.CANCELLED
                expired_ids.append(milestone.milestone_id)
                self._append_event(
                    agreement,
                    "milestone_expired",
                    {
                        "milestone": milestone.milestone_id,
                        "deadline": milestone.deadline,
                        "at": now,
                    },
                )

        if expired_ids and all(m.status in terminal for m in agreement.milestones):
            agreement.status = AgreementStatus.COMPLETED
            self._append_event(agreement, "agreement_completed", {"reason": "all_milestones_terminal"})

        return expired_ids

    def update_merkle(self, agreement_id: str) -> bytes:
        agreement = self._get(agreement_id)
        leaves = [
            f"{e.timestamp}|{e.event_type}|{e.signer_id or ''}|{e.data}".encode()
            for e in agreement.events
        ]
        root = merkle_root(leaves)
        agreement.merkle_root = root
        return root

    def verify_event_signatures(self, agreement_id: str) -> bool:
        """Verify all signed events in the agreement's event log.

        Reconstructs the signed message for each event that has a signature
        and checks it against the party's registered key.
        Returns True if all signatures are valid (or no signed events).
        Raises ValueError on invalid signature.
        """
        agreement = self._get(agreement_id)
        for event in agreement.events:
            if event.signature is None or event.signer_id is None:
                continue
            party = self._require_party(agreement, event.signer_id)
            # Reconstruct the message exactly as signed in _append_event
            message = f"{event.event_type}|{event.data}|{event.timestamp}".encode()
            if not verify(party.public_key, message, event.signature):
                raise ValueError(
                    f"Invalid signature on event {event.event_type} by {event.signer_id}"
                )
        return True

    def export_agreement(self, agreement_id: str) -> Dict[str, Any]:
        """Export an agreement to a serializable dictionary (JSON-friendly)."""
        agreement = self._get(agreement_id)
        return agreement.to_dict()

    def import_agreement(self, data: Dict[str, Any]) -> Agreement:
        """Import an agreement from a dictionary (e.g. loaded from JSON)."""
        agreement = Agreement.from_dict(data)
        if agreement.agreement_id in self.agreements:
            raise ValueError("Agreement ID already exists")
        self.agreements[agreement.agreement_id] = agreement
        return agreement

    # --- internals ---

    def _validate_milestones(self, milestones: List[Milestone]) -> None:
        """Validate milestone structure before agreement creation."""
        seen_ids: Set[str] = set()
        id_to_milestone: Dict[str, Milestone] = {}

        for m in milestones:
            if m.milestone_id in seen_ids:
                raise ValueError(f"Duplicate milestone ID: {m.milestone_id}")
            seen_ids.add(m.milestone_id)
            id_to_milestone[m.milestone_id] = m

            if m.amount <= 0:
                raise ValueError(f"Milestone {m.milestone_id} amount must be positive")
            if m.required_approvals < 1:
                raise ValueError(f"Milestone {m.milestone_id} required_approvals must be >= 1")

            for dep_id in m.depends_on:
                if dep_id == m.milestone_id:
                    raise ValueError(f"Milestone {m.milestone_id} cannot depend on itself")
                if dep_id not in id_to_milestone and dep_id not in seen_ids:
                    # Will check fully after collecting all
                    pass

        # Second pass: ensure all depends_on exist
        for m in milestones:
            for dep_id in m.depends_on:
                if dep_id not in id_to_milestone:
                    raise ValueError(
                        f"Milestone {m.milestone_id} depends on unknown milestone {dep_id}"
                    )

        # Cycle detection
        self._detect_cycles(milestones, id_to_milestone)

    def _detect_cycles(self, milestones: List[Milestone], id_to_milestone: Dict[str, Milestone]) -> None:
        """Detect cycles in the depends_on graph using DFS."""
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {m.milestone_id: WHITE for m in milestones}

        def dfs(node_id: str) -> None:
            color[node_id] = GRAY
            node = id_to_milestone[node_id]
            for dep_id in node.depends_on:
                if color[dep_id] == GRAY:
                    raise ValueError(f"Cyclic dependency detected involving milestone {node_id} -> {dep_id}")
                if color[dep_id] == WHITE:
                    dfs(dep_id)
            color[node_id] = BLACK

        for m in milestones:
            if color[m.milestone_id] == WHITE:
                dfs(m.milestone_id)

    def _get(self, agreement_id: str) -> Agreement:
        if agreement_id not in self.agreements:
            raise KeyError("Agreement not found")
        return self.agreements[agreement_id]

    def _get_milestone(self, agreement: Agreement, milestone_id: str) -> Milestone:
        for m in agreement.milestones:
            if m.milestone_id == milestone_id:
                return m
        raise KeyError("Milestone not found")

    def _check_dependencies(self, agreement: Agreement, milestone: Milestone) -> None:
        """Raise ValueError if any dependency is not yet RELEASED."""
        for dep_id in milestone.depends_on:
            dep = self._get_milestone(agreement, dep_id)
            if dep.status != MilestoneStatus.RELEASED:
                raise ValueError(
                    f"Milestone {milestone.milestone_id} depends on {dep_id} which is not yet RELEASED"
                )

    def _verify_signer(self, agreement: Agreement, signer_id: str, key: bytes) -> Party:
        """Require the signer is a party and the provided key matches their registered key."""
        party = self._require_party(agreement, signer_id)
        if key != party.public_key:
            raise PermissionError("Signing key does not match the party's registered key")
        return party

    def _require_party(self, agreement: Agreement, party_id: str) -> Party:
        for p in agreement.parties:
            if p.party_id == party_id:
                return p
        raise PermissionError("Not a party to this agreement")

    def _append_event(
        self,
        agreement: Agreement,
        event_type: str,
        data: dict,
        signer_id: Optional[str] = None,
        key: Optional[bytes] = None,
    ) -> None:
        ts = time.time()
        message = f"{event_type}|{data}|{ts}".encode()
        signature = None
        if key is not None and signer_id is not None:
            signature = sign(key, message)
        event = Event(
            timestamp=ts,
            event_type=event_type,
            data=data,
            signature=signature,
            signer_id=signer_id,
        )
        agreement.events.append(event)
