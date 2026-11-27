from copy import deepcopy
from pathlib import Path

from test_workflow import REVIEW_AUDIT_EVIDENCE, make_project, result

from exam_agents.workflow import run_mock_workflow


def review_result(stage, status="passed", findings=None):
    payload = result(status=status, findings=findings)
    payload.update(deepcopy(REVIEW_AUDIT_EVIDENCE[stage]))
    return payload


class SequencedReviewRunner:
    def __init__(self, material_statuses):
        self.material_statuses = list(material_statuses)
        self.calls = []

    def run(self, task, workspace, home, timeout_seconds):
        self.calls.append((task["stage"], workspace.name, task["instructions"]))
        if task["stage"] == "material_review":
            status = self.material_statuses.pop(0)
            findings = (
                [
                    {
                        "id": "F-1",
                        "severity": "high",
                        "classification": "material_defect",
                        "file": "input/a.csv",
                        "field": "a",
                        "evidence": "impossible value",
                        "required_action": "repair",
                    }
                ]
                if status == "changes_required"
                else []
            )
            return review_result("material_review", status, findings)
        if task["stage"] == "quality_review":
            return review_result("quality_review")
        if task["stage"] == "input" and workspace.name == "author":
            (workspace / "input" / "a.csv").write_text(
                f"a,b\n{len(self.calls)},2\n",
                encoding="utf-8",
            )
        return result()


def test_input_review_findings_are_returned_to_author_until_pass(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    runner = SequencedReviewRunner(
        ["changes_required", "passed", "passed"]
    )

    manifest = run_mock_workflow(
        project,
        runs,
        "q1",
        runner,
        approve_input=True,
    )

    assert manifest["stage"] == "HUMAN_REVIEW"
    assert manifest["repair_rounds"] == 1
    input_calls = [
        call for call in runner.calls
        if call[0] == "input" and call[1] == "author"
    ]
    review_calls = [
        call for call in runner.calls
        if call[0] == "material_review"
    ]
    assert len(input_calls) == 2
    assert len(review_calls) == 3
    assert "impossible value" in input_calls[-1][2]


def test_input_review_blocks_after_three_failed_repair_rounds(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    runner = SequencedReviewRunner(
        ["changes_required", "changes_required", "changes_required"]
    )

    manifest = run_mock_workflow(
        project,
        runs,
        "q1",
        runner,
        approve_input=True,
    )

    assert manifest["stage"] == "BLOCKED"
    assert manifest["active"] is False
    assert manifest["repair_rounds"] == 3
