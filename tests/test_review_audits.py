import os
from pathlib import Path

from exam_agents.review_audits import run_controller_audits


def write_success_script(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "import json\nprint(json.dumps({'status': 'passed'}))\n",
        encoding="utf-8",
    )


def test_controller_runs_audits_from_configured_skill_home(
    tmp_path,
    monkeypatch,
):
    workspace = tmp_path / "question"
    (workspace / "input").mkdir(parents=True)
    (workspace / "input" / "materials.csv").write_text(
        "object_id,note\nA-01,材料记录完整\n",
        encoding="utf-8",
    )
    (workspace / "docs" / "specs").mkdir(parents=True)
    (workspace / "docs" / "specs" / "数据血缘.json").write_text(
        "{}\n",
        encoding="utf-8",
    )
    for relative in (
        "scripts/validate_data_realism.py",
    ):
        write_success_script(workspace / relative)

    agents_home = tmp_path / "agents-home"
    skill_scripts = (
        agents_home
        / "skills"
        / "rubrics-growth-exam"
        / "scripts"
    )
    for name in (
        "audit_package_style.py",
        "audit_ai_style.py",
        "check_data_realism_design.py",
        "audit_data_realism.py",
    ):
        write_success_script(skill_scripts / name)

    exam_home = tmp_path / "exam-home"
    for name in (
        "audit_data_lineage.py",
        "audit_project_style.py",
        "audit_structured_style.py",
    ):
        write_success_script(exam_home / "scripts" / name)
    monkeypatch.setenv("DSH_AGENTS_HOME", str(agents_home))
    monkeypatch.setenv("EXAM_AGENTS_HOME", str(exam_home))

    assert run_controller_audits("quality-reviewer", workspace) == []
    assert run_controller_audits("material-reviewer", workspace) == []


def test_missing_project_realism_validator_blocks_material_review(tmp_path):
    workspace = tmp_path / "question"
    (workspace / "input").mkdir(parents=True)

    findings = run_controller_audits("material-reviewer", workspace)

    assert findings
    assert findings[-1]["field"] == "validate_data_realism.py"
    assert findings[-1]["classification"] == "specification_gap"


def test_missing_lineage_audit_blocks_material_review(tmp_path):
    workspace = tmp_path / "question"
    (workspace / "input").mkdir(parents=True)
    write_success_script(workspace / "scripts" / "validate_data_realism.py")

    findings = run_controller_audits("material-reviewer", workspace)

    assert findings
    assert any(
        finding["field"] == "audit_data_lineage.py"
        for finding in findings
    )


def test_controller_runs_project_markdown_style_audit(
    tmp_path,
    monkeypatch,
):
    workspace = tmp_path / "question"
    (workspace / "docs" / "reviews").mkdir(parents=True)
    (workspace / "docs" / "reviews" / "1-题目说明.md").write_text(
        "# 题目说明\n",
        encoding="utf-8",
    )
    agents_home = tmp_path / "agents-home"
    skill_scripts = (
        agents_home
        / "skills"
        / "rubrics-growth-exam"
        / "scripts"
    )
    for name in (
        "audit_package_style.py",
        "audit_structured_style.py",
    ):
        write_success_script(skill_scripts / name)
    marker = workspace / "project-markdown-audit-ran"
    write_success_script(skill_scripts / "audit_ai_style.py")
    (skill_scripts / "audit_ai_style.py").write_text(
        "from pathlib import Path\n"
        "Path('project-markdown-audit-ran').write_text('yes', encoding='utf-8')\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DSH_AGENTS_HOME", str(agents_home))

    run_controller_audits("quality-reviewer", workspace)

    assert marker.read_text(encoding="utf-8") == "yes"
