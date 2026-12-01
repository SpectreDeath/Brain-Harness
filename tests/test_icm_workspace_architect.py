"""Contract and hygiene test suite for icm-workspace-architect skill."""

from __future__ import annotations

import tempfile
from pathlib import Path
import pytest
import yaml

from harness.creator.skills import SkillValidator
from harness.services.icm_architect import DefaultIcmArchitectService, IcmAuditor, IcmFormType, IcmVerifier
from plugins.memory_and_epistemics.skill_knowledge_graph.parser import SkillCardParser


@pytest.fixture
def skill_dir() -> Path:
    p = Path(__file__).parent.parent / ".agents" / "skills" / "icm-workspace-architect"
    return p


def test_skill_files_exist(skill_dir: Path) -> None:
    assert skill_dir.exists()
    assert (skill_dir / "SKILL.md").exists()
    assert (skill_dir / "CARD.md").exists()
    assert (skill_dir / "config.default.yaml").exists()
    assert (skill_dir / "scripts" / "icm_links.py").exists()
    assert (skill_dir / "scripts" / "icm_index.py").exists()
    assert (skill_dir / "scripts" / "icm_quotes.py").exists()
    assert (skill_dir / "scripts" / "icm_viz.py").exists()


@pytest.mark.asyncio
async def test_skill_validator(skill_dir: Path) -> None:
    report = await SkillValidator.validate_async(skill_dir)
    assert report.valid is True, f"Skill validation failed: {report.errors}"


def test_card_parser(skill_dir: Path) -> None:
    card_def = SkillCardParser.parse_directory(skill_dir)
    assert card_def is not None
    assert card_def.name == "icm-workspace-architect"
    assert len(card_def.stages) >= 3


def test_config_defaults(skill_dir: Path) -> None:
    conf_path = skill_dir / "config.default.yaml"
    data = yaml.safe_load(conf_path.read_text(encoding="utf-8"))
    assert "budgets" in data
    assert data["budgets"]["max_step_tokens"] == 8000
    assert data["budgets"]["entry_file_max_lines"] == 60
    assert "forms" in data
    assert "pipeline" in data["forms"]["supported_forms"]


def test_walk_test_on_scaffolded_workspace() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        svc = DefaultIcmArchitectService()
        res = svc.scaffold_form(target_dir=tmpdir, form=IcmFormType.PIPELINE, name="Walk Test Workspace")
        assert res.status == "ok"

        # Walk Test 1: Where am I? (AGENTS.md exists and <60 lines)
        agents_file = Path(tmpdir) / "AGENTS.md"
        assert agents_file.exists()
        assert len(agents_file.read_text(encoding="utf-8").splitlines()) < 60

        # Walk Test 2: Exact Inputs?
        stage_contract = Path(tmpdir) / "stages" / "01_research" / "CONTEXT.md"
        assert stage_contract.exists()
        text = stage_contract.read_text(encoding="utf-8")
        assert "## Inputs" in text
        assert "## Process" in text
        assert "## Outputs" in text
        assert "## Check" in text

        # Walk Test 6: Links resolve?
        link_res = svc.verify_links(root=tmpdir)
        assert link_res.valid is True
        assert len(link_res.broken_links) == 0

        # Audit passes
        audit = svc.audit_workspace(root=tmpdir)
        assert audit.valid is True
        assert audit.invariants_passed == 10


def test_canonical_workspace_template_scaffolding() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        svc = DefaultIcmArchitectService()
        ws_res = svc.scaffold_workspace(
            target_dir=tmpdir,
            template_name="workspace-builder",
            name="Canonical Builder",
            variables={"BRAND_NAME": "ICM Builder"},
        )
        assert ws_res.status == "ok"
        assert len(ws_res.created_files) > 0
        agents_or_claude = (Path(tmpdir) / "AGENTS.md").exists() or (Path(tmpdir) / "CLAUDE.md").exists()
        assert agents_or_claude is True


@pytest.mark.unit
@pytest.mark.parametrize("form", list(IcmFormType))
def test_scaffold_form_all_five_canonical_forms_audit_clean(tmp_path: Path, form: IcmFormType) -> None:
    svc = DefaultIcmArchitectService()
    target = tmp_path / f"ws_{form.value}"
    res = svc.scaffold_form(target_dir=target, form=form, name=f"Harness {form.value}")

    assert res.status == "ok", res.error
    assert res.form == form.value
    assert (target / "AGENTS.md").is_file()
    assert (target / "CONTEXT.md").is_file()
    assert len((target / "AGENTS.md").read_text(encoding="utf-8").splitlines()) < 60
    assert len((target / "CONTEXT.md").read_text(encoding="utf-8").splitlines()) <= 80

    audit = IcmAuditor().audit_workspace(target)
    assert audit.valid is True, audit.violations
    assert audit.invariants_passed == 10
    assert audit.form_detected == form.value
    assert audit.violations == []
    assert audit.estimated_step_tokens, f"Expected non-empty estimated_step_tokens for {form.value}"
    assert all(v > 0 for v in audit.estimated_step_tokens.values())

    links = IcmVerifier().verify_links(target)
    assert links.valid is True, links.broken_links
    assert links.broken_links == []
    assert links.resolved_links >= 1

    quotes = IcmVerifier().verify_quotes(target)
    assert quotes.valid is True, quotes.broken_quotes
    assert quotes.broken_quotes == []
    assert quotes.keep_out_violations == []


@pytest.mark.unit
def test_audit_workspace_require_stage_verdicts_and_preserve_indexes(tmp_path: Path) -> None:
    svc = DefaultIcmArchitectService()
    pipe_dir = tmp_path / "pipe"
    svc.scaffold_form(target_dir=pipe_dir, form=IcmFormType.PIPELINE, name="Stage Verdict Pipe")
    assert IcmAuditor().audit_workspace(pipe_dir).valid is True
    strict_fail = IcmAuditor().audit_workspace(pipe_dir, require_stage_verdicts=True)
    assert strict_fail.valid is False

    for stage in ("01_research", "02_draft", "03_delivery"):
        (pipe_dir / "stages" / stage / "check.md").write_text("pass: verified\n", encoding="utf-8")
        (pipe_dir / "stages" / stage / "output" / "output.md").write_text("# Verified Output\n", encoding="utf-8")

    strict_pass = IcmAuditor().audit_workspace(pipe_dir, require_stage_verdicts=True)
    assert strict_pass.valid is True, strict_pass.violations

    rec_dir = tmp_path / "recs"
    svc.scaffold_form(target_dir=rec_dir, form=IcmFormType.RECORD_LIBRARY, name="Recs")
    idx = rec_dir / "records" / "_index.md"
    idx.write_text("# Custom Preserved Index\n", encoding="utf-8")
    svc.scaffold_form(target_dir=rec_dir, form=IcmFormType.RECORD_LIBRARY, name="Recs")
    assert idx.read_text(encoding="utf-8") == "# Custom Preserved Index\n"
