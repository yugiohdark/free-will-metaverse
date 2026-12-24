"""Reconcile an operator-trusted settlement inbox into a bounded allowance.

This is a reusable adapter boundary, NOT bank/Roblox/YouTube payment verification.
An authorized payment service or operator supplies already-verified net settlement
records to an owner-private inbox outside agent workspaces. Agents have no route
or credential for this operation. Project caps never change when funds arrive.
"""
from pathlib import Path
import os
import stat

from pydantic import Field

from .harness_types import HarnessError, Settlement, Strict
from .place_publish import _read_file


class FundingPolicy(Strict):
    allowed_sources: list[str] = Field(min_length=1, max_length=16)
    allocation_basis_points: int = Field(default=10000, ge=0, le=10000)
    max_receipt_allocation_micro_usd: int = Field(default=1000000, ge=1, le=1000000000000)
    max_records_per_pass: int = Field(default=100, ge=1, le=1000)


def reconcile_inbox(store, project_id: str, inbox: Path, policy: FundingPolicy) -> dict:
    """Read immutable/updated receipts; dedupe and monetary authority live in store.

    Pending income never becomes credit. Reversals go through the core's debt and
    pause handling. Errors do not echo filenames, receipt text or financial details.
    The inbox is trusted operator input, not proof of authenticity by itself.
    """
    inbox = Path(inbox).absolute()
    try:
        if any(path.is_symlink() for path in (inbox, *inbox.parents)):
            raise HarnessError("Unsafe funding inbox")
        info = inbox.stat()
        if (os.name != "posix" or not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise HarnessError("Funding inbox requires an owner-private POSIX directory")
        # An inbox must never be inside the generated artifact subtree.
        artifacts = Path(store.root).absolute() / "artifacts"
        if inbox == artifacts or artifacts in inbox.parents:
            raise HarnessError("Funding inbox cannot be an artifact workspace")
        entries = sorted(inbox.glob("*.json"))
        if len(entries) > policy.max_records_per_pass:
            raise HarnessError("Funding inbox exceeds per-pass record limit")
    except OSError:
        raise HarnessError("Funding inbox unavailable") from None
    counts = {"processed": 0, "settled_records": 0, "pending_records": 0,
              "reversed_records": 0, "rejected": 0}
    for path in entries:
        try:
            receipt = Settlement.model_validate_json(_read_file(path, 16384, private=True))
            if receipt.source not in policy.allowed_sources:
                raise HarnessError("Unapproved settlement source")
            store.record_settlement(project_id, receipt)
            if receipt.status == "settled":
                amount = min(receipt.amount_micro_usd * policy.allocation_basis_points // 10000,
                             policy.max_receipt_allocation_micro_usd)
                if amount:
                    store.allocate(project_id, receipt.source, receipt.receipt_id, amount)
            counts[receipt.status + "_records"] += 1
            counts["processed"] += 1
        except Exception:
            counts["rejected"] += 1
    return {**counts, "payment_verification": "trusted_upstream_required",
            "money_transferred": False, "caps_modified": False}
