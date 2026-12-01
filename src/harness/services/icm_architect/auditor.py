"""Workspace audit engine for Interpretable Context Methodology (ICM)."""

from __future__ import annotations

from pathlib import Path

from .models import (
    IcmFormType,
    IcmInvariantViolation,
    IcmWorkspaceAuditReport,
    IcmWorkspaceRole,
)

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", ".gemini", "_archive", ".agents", ".harness"}
CATALOG_FILENAMES = {"agents.md", "claude.md", "gemini.md", "index.md", "_index.md", "log.md"}
FACTORY_FOLDERS = {"_shared", "_tools", "_templates", "_meta", "setup"}


class IcmAuditor:
    """Audits workspace against 10 ICM invariants and classifies files."""

    def audit_workspace(
        self,
        root: str | Path = ".",
        *,
        require_stage_verdicts: bool = False,
    ) -> IcmWorkspaceAuditReport:
        root_path = Path(root).resolve()
        if not root_path.exists():
            return IcmWorkspaceAuditReport(
                root=str(root_path),
                form_detected="unknown",
                total_files=0,
                files_by_role={},
                invariants_passed=0,
                invariants_total=10,
                violations=[
                    IcmInvariantViolation(
                        invariant_number=1,
                        name="Workspace Path Not Found",
                        description=f"Directory does not exist: {root_path}",
                        path=str(root_path),
                        severity="error",
                    )
                ],
            )

        files_by_role: dict[str, int] = {r.value: 0 for r in IcmWorkspaceRole}
        violations: list[IcmInvariantViolation] = []
        total_files = 0
        md_files: list[Path] = []

        for p in root_path.rglob("*"):
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            if p.is_file():
                total_files += 1
                rel_parts = p.relative_to(root_path).parts
                lower_name = p.name.lower()

                if lower_name in CATALOG_FILENAMES:
                    files_by_role[IcmWorkspaceRole.CATALOG.value] += 1
                elif lower_name == "context.md":
                    files_by_role[IcmWorkspaceRole.CONTRACT.value] += 1
                elif any(part in FACTORY_FOLDERS for part in rel_parts):
                    files_by_role[IcmWorkspaceRole.FACTORY.value] += 1
                elif "_archive" in rel_parts:
                    files_by_role[IcmWorkspaceRole.DEAD.value] += 1
                else:
                    files_by_role[IcmWorkspaceRole.PRODUCT.value] += 1

                if p.suffix.lower() == ".md":
                    md_files.append(p)

        form_detected = self._detect_form(root_path)

        # Invariant 2: Small, stable entry file (AGENTS.md or CLAUDE.md <= 80 lines)
        entry_file = root_path / "AGENTS.md" if (root_path / "AGENTS.md").exists() else root_path / "CLAUDE.md"
        if not entry_file.exists():
            violations.append(
                IcmInvariantViolation(
                    invariant_number=2,
                    name="Missing Root Entry File",
                    description="Workspace must have an AGENTS.md or CLAUDE.md entry file at the root (<80 lines).",
                    path=str(entry_file),
                    severity="error",
                )
            )
        else:
            lines = entry_file.read_text(encoding="utf-8", errors="replace").splitlines()
            if len(lines) > 80:
                violations.append(
                    IcmInvariantViolation(
                        invariant_number=2,
                        name="Entry File Bloat",
                        description=f"{entry_file.name} has {len(lines)} lines; must stay under ~80 lines to serve purely as routing catalog.",
                        path=str(entry_file),
                        severity="warning",
                    )
                )

        # Invariant 4 & 6: Every working folder has a contract; every step ends at a check/audit
        stage_dir = root_path / "stages"
        estimated_step_tokens: dict[str, int] = {}
        if stage_dir.exists() and stage_dir.is_dir():
            for s in sorted(stage_dir.iterdir()):
                if s.is_dir() and not s.name.startswith("."):
                    contract = s / "CONTEXT.md"
                    if not contract.exists():
                        violations.append(
                            IcmInvariantViolation(
                                invariant_number=4,
                                name="Missing Stage Contract",
                                description=f"Working stage {s.name} is missing a CONTEXT.md contract.",
                                path=str(contract),
                                severity="error",
                            )
                        )
                    else:
                        text = contract.read_text(encoding="utf-8", errors="replace")
                        text_lower = text.lower()
                        has_check = any(
                            h in text_lower
                            for h in ("## check", "## audit", "## stage audit", "## checkpoints", "## verification")
                        )
                        if not has_check:
                            violations.append(
                                IcmInvariantViolation(
                                    invariant_number=6,
                                    name="Stage Contract Missing Check",
                                    description=f"Stage contract {contract.name} must declare a '## Check', '## Audit', or '## Checkpoints' section.",
                                    path=str(contract),
                                    severity="warning",
                                )
                            )

                        # Invariant: CONTEXT.md line count guardrail (Pattern Quality Guardrail: <= 80 lines)
                        contract_lines = text.splitlines()
                        if len(contract_lines) > 80:
                            violations.append(
                                IcmInvariantViolation(
                                    invariant_number=4,
                                    name="Stage Contract Line Bloat",
                                    description=f"Stage contract {s.name}/CONTEXT.md has {len(contract_lines)} lines; must stay under <= 80 lines.",
                                    path=str(contract),
                                    severity="warning",
                                )
                            )

                        char_count = len(text)
                        ref_dir = s / "references"
                        if ref_dir.exists():
                            for rf in ref_dir.glob("*.md"):
                                char_count += rf.stat().st_size
                                rf_lines = len(rf.read_text(encoding="utf-8", errors="replace").splitlines())
                                if rf_lines > 200:
                                    violations.append(
                                        IcmInvariantViolation(
                                            invariant_number=5,
                                            name="Reference File Line Bloat",
                                            description=f"Reference file {rf.name} has {rf_lines} lines; must stay under <= 200 lines.",
                                            path=str(rf),
                                            severity="warning",
                                        )
                                    )
                        est_tokens = char_count // 4
                        estimated_step_tokens[s.name] = est_tokens
                        if est_tokens > 8000:
                            violations.append(
                                IcmInvariantViolation(
                                    invariant_number=7,
                                    name="Step Token Context Bloat",
                                    description=f"Stage {s.name} context exceeds 8,000 token limit (~{est_tokens} tokens).",
                                    path=str(contract),
                                    severity="warning",
                                )
                            )

                    if require_stage_verdicts:
                        check_fp = s / "check.md"
                        check_txt = (
                            check_fp.read_text(encoding="utf-8", errors="replace").strip()
                            if check_fp.is_file()
                            else ""
                        )
                        if not check_txt.lower().startswith("pass:"):
                            violations.append(
                                IcmInvariantViolation(
                                    invariant_number=6,
                                    name="Missing or Failing Stage Verdict",
                                    description=f"Stage {s.name}/check.md must exist and begin with 'pass:'.",
                                    path=str(check_fp),
                                    severity="error",
                                )
                            )
                        out_dir = s / "output"
                        has_nonempty_output = out_dir.is_dir() and any(
                            fp.is_file() and fp.stat().st_size > 0 for fp in out_dir.rglob("*")
                        )
                        if not has_nonempty_output:
                            violations.append(
                                IcmInvariantViolation(
                                    invariant_number=6,
                                    name="Empty Stage Output",
                                    description=f"Stage {s.name}/output/ must contain at least one non-empty output file.",
                                    path=str(out_dir),
                                    severity="error",
                                )
                            )

        if not estimated_step_tokens:
            estimated_step_tokens = self._estimate_non_pipeline_tokens(root_path)

        failed_invs = {v.invariant_number for v in violations if v.severity == "error"}
        passed = 10 - len(failed_invs)

        return IcmWorkspaceAuditReport(
            root=str(root_path),
            form_detected=form_detected.value if isinstance(form_detected, IcmFormType) else str(form_detected),
            total_files=total_files,
            files_by_role=files_by_role,
            invariants_passed=passed,
            invariants_total=10,
            violations=violations,
            estimated_step_tokens=estimated_step_tokens,
        )

    def _estimate_non_pipeline_tokens(self, root_path: Path) -> dict[str, int]:
        """Estimate cold-read token budgets per working folder for non-pipeline ICM forms."""
        tokens: dict[str, int] = {}
        for folder in ("objects", "processes", "teams", "records", "concepts", "sources"):
            folder_path = root_path / folder
            if not folder_path.is_dir():
                continue
            chars = sum(
                len(fp.read_text(encoding="utf-8", errors="replace"))
                for fp in folder_path.rglob("*.md")
                if fp.is_file()
            )
            if chars > 0:
                tokens[folder] = chars // 4
        if not tokens:
            root_chars = sum(
                len((root_path / fn).read_text(encoding="utf-8", errors="replace"))
                for fn in ("AGENTS.md", "CONTEXT.md")
                if (root_path / fn).is_file()
            )
            if root_chars > 0:
                tokens["root_context"] = root_chars // 4
        return tokens

    def _detect_form(self, root_path: Path) -> IcmFormType:
        if (root_path / "stages").exists():
            return IcmFormType.PIPELINE
        if (root_path / "records").exists():
            return IcmFormType.RECORD_LIBRARY
        if (root_path / "sources" / "raw").exists() or (root_path / "concepts").exists():
            return IcmFormType.KNOWLEDGE_BUNDLE
        if (root_path / "teams").exists():
            return IcmFormType.CONTEXT_MAP
        if (root_path / "objects").exists() or (root_path / "processes").exists():
            return IcmFormType.SYSTEM_MAP
        return IcmFormType.PIPELINE
