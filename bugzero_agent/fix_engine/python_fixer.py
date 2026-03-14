from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from bugzero_agent.orchestrator.context import DiagnosisRecord, IncidentContext, FixProposal

from .git_adapter import (
    FixGuardrails,
    PatchApplicationError,
    PatchSafetyError,
    apply_diff,
    evaluate_guardrails,
)
from .llm_client import LLMClient
from .models import AppliedFix
from .pattern_fixer import propose_pattern_fix, to_fix_proposal


@dataclass
class PythonFixEngine:
    """
    Python‑specific fix engine that delegates patch generation to an `LLMClient`.

    The engine is intentionally conservative in this MVP:
    - It only attempts a fix when there is at least one diagnosis with an
      associated `file_path`.
    - It constrains the patch to the diagnosed file by validating the diff
      headers before invoking `git apply`.
    """

    llm_client: LLMClient
    guardrails: FixGuardrails | None = None

    def _select_primary_diagnosis(self, context: IncidentContext) -> Optional[DiagnosisRecord]:
        if not context.diagnoses:
            return None
        # Prefer the highest‑confidence diagnosis.
        return max(context.diagnoses, key=lambda d: d.confidence)

    def _build_incident_summary(self, context: IncidentContext) -> str:
        payload = context.payload
        pieces = []

        summary = payload.raw.get("summary") if isinstance(payload.raw, dict) else None
        if summary:
            pieces.append(str(summary))

        error_type = payload.error_type or (context.parsed_fields.error_type if context.parsed_fields else None)
        if error_type:
            pieces.append(f"error_type={error_type}")

        category = None
        if context.parsed_fields is not None:
            category = context.parsed_fields.category
        elif payload.category is not None:
            category = payload.category

        if category is not None:
            pieces.append(f"category={category}")

        if not pieces:
            return "Python incident with no additional normalized summary information."

        return " | ".join(pieces)

    def generate_fix_proposal(
        self,
        repo_root: str,
        context: IncidentContext,
    ) -> Optional[FixProposal]:
        """
        Ask the LLM to generate a patch for the primary diagnosis and return a proposal.

        The proposal is not applied to the working tree by this method; callers
        should use `apply_fix` to both generate and apply the patch.
        """

        diagnosis = self._select_primary_diagnosis(context)
        if diagnosis is None or not diagnosis.file_path:
            return None

        repo_root_path = Path(repo_root)
        target_path = repo_root_path / diagnosis.file_path
        if not target_path.is_file():
            return None

        original_content = target_path.read_text(encoding="utf-8")
        incident_summary = self._build_incident_summary(context)

        diff = self.llm_client.propose_patch(
            file_path=diagnosis.file_path,
            original_content=original_content,
            diagnosis_summary=diagnosis.summary,
            incident_summary=incident_summary,
        )

        if not diff or not diff.strip():
            return None

        proposal = FixProposal(
            description=f"LLM‑proposed fix for diagnosis: {diagnosis.summary}",
            target_files=[diagnosis.file_path],
            diff=diff,
            risk_notes=None,
        )

        # Stash the proposal on the context for downstream consumers even before
        # it is applied, which is useful for dry‑run scenarios.
        context.fix_proposal = proposal
        return proposal

    def apply_fix(
        self,
        repo_root: str,
        context: IncidentContext,
    ) -> Optional[AppliedFix]:
        """
        Generate and apply a fix for the current incident if possible.

        On success, updates `context.fix_proposal` and returns an `AppliedFix`
        describing which files were modified. If no suitable diagnosis is
        available, or the LLM declines to propose a patch, returns None.
        """

        diagnosis = self._select_primary_diagnosis(context)
        if diagnosis is None or not diagnosis.file_path:
            return None

        repo_root_path = Path(repo_root)
        target_path = repo_root_path / diagnosis.file_path
        if not target_path.is_file():
            return None

        original_content = target_path.read_text(encoding="utf-8")

        # Try deterministic fixes first (e.g., add a missing import) to avoid
        # unnecessary LLM calls for simple issues.
        pattern_fix = propose_pattern_fix(
            context=context,
            diagnosis=diagnosis,
            file_path=diagnosis.file_path,
            original_content=original_content,
        )
        if pattern_fix is not None:
            proposal = to_fix_proposal(pattern_fix)
            context.fix_proposal = proposal
        else:
            proposal = self.generate_fix_proposal(repo_root, context)
            if proposal is None or not proposal.diff:
                return None

        guardrails = self.guardrails or FixGuardrails.from_env()
        violations = evaluate_guardrails(proposal.diff, guardrails)
        if violations:
            note = "Fix guardrails blocked applying this patch:\n- " + "\n- ".join(violations)
            if proposal.risk_notes:
                proposal.risk_notes = f"{proposal.risk_notes}\n\n{note}"
            else:
                proposal.risk_notes = note
            context.fix_proposal = proposal
            return None

        allowed_files = set(proposal.target_files)

        try:
            modified = apply_diff(repo_root, proposal.diff, allowed_files=allowed_files)
        except (PatchSafetyError, PatchApplicationError):
            # In the MVP we surface failures by leaving `fix_proposal` present
            # but without an `AppliedFix` record. The orchestrator can inspect
            # logs or extend this behaviour later.
            return None

        return AppliedFix(proposal=proposal, modified_files=modified)

