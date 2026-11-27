from exam_agents.mock_harness import MockHarnessRunner
from exam_agents.workflow import run_mock_workflow
from test_workflow import make_project, responses


def test_material_review_requires_evidence_for_each_input_file(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    payloads = responses()
    payloads["material_review"]["checked_items"].remove(
        "material_forensic_review:input/a.csv"
    )

    manifest = run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(payloads),
        approve_input=True,
    )

    assert manifest["stage"] == "BLOCKED"
    assert manifest["repair_rounds"] == 3
    assert any(
        finding["id"] == "AUD-material-reviewer-input-files"
        for finding in manifest["reviews"]["material-reviewer"]["findings"]
    )


def test_material_review_requires_all_generic_semantic_checks(tmp_path):
    project = make_project(tmp_path / "project")
    runs = tmp_path / "runs"
    payloads = responses()
    payloads["material_review"]["checked_items"].remove(
        "semantic:numeric_bounds"
    )

    manifest = run_mock_workflow(
        project,
        runs,
        "q1",
        MockHarnessRunner(payloads),
        approve_input=True,
    )

    assert manifest["stage"] == "BLOCKED"
    assert manifest["repair_rounds"] == 3
    assert any(
        finding["id"] == "AUD-material-reviewer-semantic-checks"
        for finding in manifest["reviews"]["material-reviewer"]["findings"]
    )
