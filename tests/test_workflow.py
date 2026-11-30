import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from exam_agents.mock_harness import MockHarnessRunner
from exam_agents.deepseek_runner import InvalidAgentOutputError
from exam_agents.workflow import (
    WorkflowError,
    release_run,
    run_mock_workflow,
    run_real_workflow,
)


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()


def make_project(path: Path) -> Path:
    path.mkdir()
    git(path, "init", "-b", "main")
    git(path, "config", "user.name", "test")
    git(path, "config", "user.email", "test@example.com")
    (path / "input").mkdir()
    (path / "input" / "a.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    reviews = path / "docs" / "reviews"
    reviews.mkdir(parents=True)
    for name in (
        "1-题目说明.md",
        "2-题目要求.md",
        "难度设计检查.md",
        "数据真实性设计检查.md",
    ):
        (reviews / name).write_text(name, encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-m", "base")
    return path


def result(task_id="placeholder", status="passed", findings=None):
    return {
        "task_id": task_id,
        "status": status,
        "checked_items": ["checked"],
        "findings": findings or [],
        "commands_run": [],
        "artifacts_written": [],
        "output_hashes": {},
    }


REVIEW_AUDIT_EVIDENCE = {
    "material_review": {
        "checked_items": [
            "checked",
            "data_lineage",
            "data_realism_design",
            "data_realism_scan",
            "data_forgery_signals",
            "project_data_realism",
            "material_forensic_review:input/a.csv",
            "semantic:entity_relation",
            "semantic:temporal_order",
            "semantic:numeric_bounds",
            "semantic:aggregate_conservation",
            "semantic:status_transition",
            "semantic:period_unit_scope",
            "semantic:source_authority",
            "semantic:domain_invariant",
            "semantic:ai_style_obvious",
            "semantic:batch_generation_obvious",
        ],
        "commands_run": [
            "python3 audit_data_lineage.py --project-root .",
            "python3 check_data_realism_design.py",
            "python3 audit_data_realism.py",
            "python3 audit_data_forgery_signals.py",
            "python3 validate_data_realism.py",
        ],
    },
    "quality_review": {
        "checked_items": [
            "checked",
            "ai_style_markdown",
            "ai_style_project",
            "ai_style_structured",
        ],
        "commands_run": [
            "python3 audit_package_style.py",
            "python3 audit_project_style.py",
            "python3 audit_structured_style.py",
        ],
    },
}


def responses(review_status="passed", compliant=True):
    def review_result(stage, status):
        payload = result(status=status)
        if compliant:
            payload.update(deepcopy(REVIEW_AUDIT_EVIDENCE[stage]))
        return payload

    return {
        "coordinator_check": result(),
        "design": result(),
        "input": result(),
        "material_review": review_result(
            "material_review",
            status=review_status,
        ),
        "quality_review": review_result(
            "quality_review",
            status=review_status,
        ),
        "output_build": result(),
    }


def test_success_path_reaches_human_review_then_releases(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    manifest = run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(responses()),
        approve_input=True,
    )

    assert manifest["stage"] == "HUMAN_REVIEW"
    with pytest.raises(WorkflowError):
        release_run(project, runs, "q1", approved=False)
    released = release_run(project, runs, "q1", approved=True)
    assert released["stage"] == "RELEASED"


def test_material_high_finding_blocks_after_three_repair_rounds(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    manifest = run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(responses("changes_required")),
        approve_input=True,
    )

    assert manifest["stage"] == "BLOCKED"
    assert manifest["repair_rounds"] == 3
    assert not (runs / "q1" / "gates" / "input-freeze.json").exists()


def test_input_freeze_waits_for_approval(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    manifest = run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(responses()),
        approve_input=False,
    )

    assert manifest["stage"] == "INPUT_REVIEW"
    assert not (runs / "q1" / "gates" / "input-freeze.json").exists()


def test_release_detects_changed_frozen_input(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(responses()),
        approve_input=True,
    )
    author_input = runs / "q1" / "worktrees" / "author" / "input" / "a.csv"
    author_input.write_text("changed\n", encoding="utf-8")

    with pytest.raises(WorkflowError, match="frozen inputs changed"):
        release_run(project, runs, "q1", approved=True)

    manifest = json.loads(
        (runs / "q1" / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["stage"] == "INPUT_INVALIDATED"
    assert manifest["active"] is False


def test_reviewers_see_latest_author_draft(tmp_path):
    class WritingRunner(MockHarnessRunner):
        def run(self, task, workspace, home, timeout_seconds):
            result = super().run(task, workspace, home, timeout_seconds)
            if task["stage"] == "input" and workspace.name == "author":
                (workspace / "input" / "new.txt").write_text(
                    "new\n",
                    encoding="utf-8",
                )
            return result

    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    run_mock_workflow(
        project,
        runs,
        "q1",
        WritingRunner(responses()),
        approve_input=True,
    )

    assert (runs / "q1" / "worktrees" / "material-review" / "input" / "new.txt").is_file()
    assert (runs / "q1" / "worktrees" / "quality-review" / "input" / "new.txt").is_file()


def test_real_workflow_uses_agent_specific_runners(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "exam_agents.workflow.run_controller_audits",
        lambda agent, workspace: [],
    )
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    used = []

    class NamedRunner(MockHarnessRunner):
        def __init__(self, name):
            super().__init__(responses())
            self.name = name

        def run(self, task, workspace, home, timeout_seconds):
            used.append((self.name, task["stage"], workspace.name))
            return super().run(task, workspace, home, timeout_seconds)

    runners = {
        name: NamedRunner(name)
        for name in (
            "coordinator",
            "author",
            "material-reviewer",
            "quality-reviewer",
        )
    }
    manifest = run_real_workflow(
        project,
        runs,
        "q1",
        runners,
        approve_input=True,
    )

    assert manifest["stage"] == "HUMAN_REVIEW"
    assert ("coordinator", "coordinator_check", "project") in used
    assert ("author", "design", "author") in used
    assert ("material-reviewer", "material_review", "material-review") in used
    assert ("quality-reviewer", "quality_review", "quality-review") in used


def test_real_workflow_marks_blocked_after_invalid_agent_output(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"

    class FailingRunner(MockHarnessRunner):
        def run(self, task, workspace, home, timeout_seconds):
            raise InvalidAgentOutputError("invalid twice")

    runners = {name: FailingRunner({}) for name in (
        "coordinator",
        "author",
        "material-reviewer",
        "quality-reviewer",
    )}
    manifest = run_real_workflow(
        project,
        runs,
        "q1",
        runners,
        approve_input=True,
    )

    assert manifest["stage"] == "BLOCKED"
    assert manifest["active"] is False


def test_reviewer_tasks_list_required_style_and_realism_audits(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(responses()),
        approve_input=True,
    )

    material_task = json.loads(
        next((runs / "q1" / "tasks" / "material-reviewer").glob("*.json"))
        .read_text(encoding="utf-8")
    )
    quality_task = json.loads(
        next((runs / "q1" / "tasks" / "quality-reviewer").glob("*.json"))
        .read_text(encoding="utf-8")
    )

    assert {
        "data_lineage",
        "data_realism_design",
        "data_realism_scan",
        "data_forgery_signals",
        "project_data_realism",
    } <= set(material_task["instructions"].split())
    assert {
        "ai_style_markdown",
        "ai_style_project",
        "ai_style_structured",
    } <= set(quality_task["instructions"].split())
    assert "check_data_realism_design.py" in material_task["instructions"]
    assert "audit_data_lineage.py" in material_task["instructions"]
    assert "audit_data_realism.py" in material_task["instructions"]
    assert "audit_data_forgery_signals.py" in material_task["instructions"]
    assert "validate_data_realism.py" in material_task["instructions"]
    assert "material_forensic_review:input/a.csv" in material_task["instructions"]
    assert "input/a.csv" in material_task["required_files"]
    assert "FORENSIC_REVIEW.md" in material_task["instructions"]
    assert "semantic:temporal_order" in material_task["instructions"]
    assert "semantic:batch_generation_obvious" in material_task["instructions"]
    assert "audit_package_style.py" in quality_task["instructions"]
    assert "audit_project_style.py" in quality_task["instructions"]
    assert "audit_structured_style.py" in quality_task["instructions"]


def test_author_tasks_require_lineage_before_final_projection(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(responses()),
        approve_input=True,
    )
    author_tasks = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in (runs / "q1" / "tasks" / "author").glob("*.json")
    ]
    instructions = {
        task["stage"]: task["instructions"]
        for task in author_tasks
    }

    assert "docs/specs/数据血缘.json" in instructions["design"]
    assert "atomic_objects" in instructions["design"]
    assert "input/process" in instructions["input"]
    assert "audit_data_lineage.py" in instructions["input"]


def test_passed_review_without_required_audit_evidence_is_blocked(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"

    manifest = run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(responses(compliant=False)),
        approve_input=True,
    )

    assert manifest["stage"] == "BLOCKED"
    assert manifest["repair_rounds"] == 3


def test_controller_audit_failure_blocks_passed_review(tmp_path, monkeypatch):
    calls = []

    def failing_audit(agent, workspace):
        calls.append((agent, workspace.name))
        if agent != "quality-reviewer":
            return []
        return [
            {
                "id": "CTRL-1",
                "severity": "high",
                "classification": "material_defect",
                "file": "input/materials.csv",
                "field": "note",
                "evidence": "结构化字段仍含模板套话",
                "required_action": "改写并重新执行审计",
            }
        ]

    monkeypatch.setattr(
        "exam_agents.workflow.run_controller_audits",
        failing_audit,
        raising=False,
    )
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    runners = {
        name: MockHarnessRunner(responses())
        for name in (
            "coordinator",
            "author",
            "material-reviewer",
            "quality-reviewer",
        )
    }

    manifest = run_real_workflow(
        project,
        runs,
        "q1",
        runners,
        approve_input=True,
    )

    assert manifest["stage"] == "BLOCKED"
    assert manifest["repair_rounds"] == 3
    assert ("material-reviewer", "material-review") in calls
    assert ("quality-reviewer", "quality-review") in calls
