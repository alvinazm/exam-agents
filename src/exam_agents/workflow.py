import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from .dispatch import dispatch_stage
from .deepseek_runner import InvalidAgentOutputError
from .freeze import freeze_inputs, verify_hashes
from .gitops import GitRepo
from .review_audits import (
    apply_audit_evidence_gate,
    forensic_input_items,
    review_instructions,
    run_controller_audits,
)
from .run_store import RunStore
from .state import Stage, transition
from .submit import submit_result


class WorkflowError(RuntimeError):
    pass


def _runner_for(runner, agent: str):
    return runner[agent] if isinstance(runner, dict) else runner


def _has_blocking_findings(result: dict) -> bool:
    return result["status"] != "passed" or any(
        finding["severity"] in {"high", "medium"}
        for finding in result["findings"]
    )


def _execute_task(
    run_dir: Path,
    runner,
    agent: str,
    stage: str,
    instructions: str,
    workspace: Path,
    required_files: list[str] | None = None,
) -> dict:
    task_path = dispatch_stage(
        run_dir,
        agent=agent,
        stage=stage,
        instructions=instructions,
        required_files=required_files or [],
    )
    task = json.loads(task_path.read_text(encoding="utf-8"))
    home = run_dir / "homes" / agent
    home.mkdir(parents=True, exist_ok=True)
    result = _runner_for(runner, agent).run(task, workspace, home, 1800)
    result = dict(result)
    result["task_id"] = task["task_id"]
    return submit_result(run_dir, task["task_id"], result)


def _advance(
    store: RunStore,
    manifest: dict,
    event: str,
) -> dict:
    manifest["stage"] = transition(
        Stage(manifest["stage"]),
        event,
    ).value
    store.save(manifest)
    return manifest


def _record_reviews(
    manifest: dict,
    material: dict,
    quality: dict,
) -> None:
    manifest["reviews"]["material-reviewer"] = material
    manifest["reviews"]["quality-reviewer"] = quality


def _review_feedback(reviews: tuple[dict, dict]) -> str:
    payload = {
        "material-reviewer": reviews[0],
        "quality-reviewer": reviews[1],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _record_review_round(
    manifest: dict,
    material: dict,
    quality: dict,
    round_number: int,
) -> None:
    _record_reviews(manifest, material, quality)
    manifest["reviews"][f"round-{round_number}"] = {
        "material-reviewer": material,
        "quality-reviewer": quality,
    }


def _block_for_repeated_changes(
    store: RunStore,
    manifest: dict,
) -> dict:
    manifest["stage"] = Stage.BLOCKED.value
    manifest["active"] = False
    store.save(manifest)
    return manifest


def _run_input_review_loop(
    project_root: Path,
    run_dir: Path,
    question_id: str,
    store: RunStore,
    manifest: dict,
    runner,
    author: Path,
    input_commit: str,
    controller_audit,
) -> tuple[dict, str]:
    for round_number in range(1, 4):
        review_workspaces = _refresh_review_worktrees(
            project_root,
            run_dir,
            question_id,
            input_commit,
        )
        reviews = _run_review_round(
            run_dir,
            runner,
            review_workspaces,
            controller_audit,
        )
        _record_review_round(
            manifest,
            reviews[0],
            reviews[1],
            round_number,
        )
        if any(result["status"] == "blocked" for result in reviews):
            return _block_for_repeated_changes(store, manifest), input_commit
        if not any(_has_blocking_findings(result) for result in reviews):
            store.save(manifest)
            return manifest, input_commit

        manifest["repair_rounds"] += 1
        if round_number == 3:
            return _block_for_repeated_changes(store, manifest), input_commit

        manifest["stage"] = transition(
            Stage.INPUT_REVIEW,
            "changes_requested",
        ).value
        store.save(manifest)
        _advance(store, manifest, "input_resumed")
        repair = _execute_task(
            run_dir,
            runner,
            "author",
            "input",
            (
                "材料审查未通过。逐条修复以下 findings，保留有唯一规则和"
                "可验证证据的故意异常，并重新生成全部受影响文件。\n"
                + _review_feedback(reviews)
            ),
            author,
            forensic_input_items(author),
        )
        if (
            repair["status"] == "blocked"
            or repair["status"] == "changes_required"
        ):
            return _block_for_repeated_changes(store, manifest), input_commit
        input_commit = _commit_author_draft(
            store,
            manifest,
            author,
            f"input-repair-{round_number}",
        )
        _advance(store, manifest, "input_review_started")
    return _block_for_repeated_changes(store, manifest), input_commit


def _run_review_round(
    run_dir: Path,
    runner,
    workspaces: dict[str, Path],
    controller_audit=None,
) -> tuple[dict, dict]:
    jobs = (
        (
            "material-reviewer",
            review_instructions(
                "material-reviewer",
                "Evaluate materials.",
                workspaces["material-reviewer"],
            ),
            "material_review",
            forensic_input_items(workspaces["material-reviewer"]),
        ),
        (
            "quality-reviewer",
            review_instructions("quality-reviewer", "Evaluate exam quality."),
            "quality_review",
            [],
        ),
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = {
            executor.submit(
                _execute_task,
                run_dir,
                runner,
                agent,
                stage,
                instructions,
                workspaces[agent],
                required_files,
            ): agent
            for agent, instructions, stage, required_files in jobs
        }
        results = {
            futures[future]: future.result() for future in futures
        }
    gated = {}
    for agent, result in results.items():
        updated = apply_audit_evidence_gate(
            agent,
            result,
            workspaces[agent],
        )
        if controller_audit is not None:
            control_findings = controller_audit(agent, workspaces[agent])
            updated = dict(updated)
            updated["findings"] = [
                *updated["findings"],
                *control_findings,
            ]
            if control_findings:
                updated["status"] = "changes_required"
        submit_result(run_dir, updated["task_id"], updated)
        gated[agent] = updated
    return gated["material-reviewer"], gated["quality-reviewer"]


def _blocked_or_changed(
    store: RunStore,
    manifest: dict,
    results: tuple[dict, dict],
) -> dict | None:
    if any(result["status"] == "blocked" for result in results):
        return _advance(store, manifest, "blocked")
    if any(_has_blocking_findings(result) for result in results):
        manifest["repair_rounds"] += 1
        manifest["stage"] = transition(
            Stage(manifest["stage"]),
            "changes_requested",
        ).value
        store.save(manifest)
        return manifest
    return None


def _create_author_worktree(
    project: Path,
    run_dir: Path,
    question_id: str,
) -> Path:
    repo = GitRepo(project)
    return repo.create_worktree(
        f"exam/{question_id}/author",
        run_dir / "worktrees" / "author",
    )


def _refresh_review_worktrees(
    project: Path,
    run_dir: Path,
    question_id: str,
    commit: str,
) -> dict[str, Path]:
    repo = GitRepo(project)
    paths = {
        "material-reviewer": run_dir / "worktrees" / "material-review",
        "quality-reviewer": run_dir / "worktrees" / "quality-review",
    }
    for path in paths.values():
        if path.exists():
            repo.remove_worktree(path)
    suffix = f"{commit[:8]}-{uuid4().hex[:6]}"
    repo.create_worktree(
        f"exam/{question_id}/material-review-{suffix}",
        paths["material-reviewer"],
        commit,
    )
    repo.create_worktree(
        f"exam/{question_id}/quality-review-{suffix}",
        paths["quality-reviewer"],
        commit,
    )
    return paths


def _commit_author_draft(
    store: RunStore,
    manifest: dict,
    author: Path,
    label: str,
) -> str:
    commit = GitRepo(author).commit_all(f"draft: {manifest['question_id']} {label}")
    manifest["base_commit"] = commit
    store.save(manifest)
    return commit


def _run_workflow_impl(
    project_root: Path,
    runs_root: Path,
    question_id: str,
    runner,
    approve_input: bool,
    coordinator_check: bool,
    controller_audit=None,
) -> dict:
    project_root = project_root.resolve()
    store = RunStore(runs_root)
    manifest = store.create(
        question_id,
        project_root,
        GitRepo(project_root).head(),
    )
    run_dir = runs_root.resolve() / question_id
    author = _create_author_worktree(
        project_root,
        run_dir,
        question_id,
    )
    if coordinator_check:
        coordinator = _execute_task(
            run_dir,
            runner,
            "coordinator",
            "coordinator_check",
            "Check that the run manifest, worktrees, and stage sequence are ready.",
            project_root,
        )
        if _has_blocking_findings(coordinator):
            manifest["stage"] = Stage.BLOCKED.value
            manifest["active"] = False
            store.save(manifest)
            return manifest
    _advance(store, manifest, "design_started")
    design = _execute_task(
        run_dir,
        runner,
        "author",
        "design",
        (
            "Create the difficulty and realism designs. Also create "
            "docs/specs/数据血缘.json with atomic_objects, events, "
            "final_files, references, process_dir, and validation commands."
        ),
        author,
    )
    if _has_blocking_findings(design):
        manifest["repair_rounds"] += 1
        manifest["stage"] = Stage.CHANGES_REQUIRED.value
        store.save(manifest)
        return manifest
    design_commit = _commit_author_draft(store, manifest, author, "design")
    _advance(store, manifest, "design_passed")
    _advance(store, manifest, "input_started")
    input_result = _execute_task(
        run_dir,
        runner,
        "author",
        "input",
        (
            "Create atomic dependencies in input/process first, then project "
            "final input files into the input/ root. Create Query and task "
            "brief, and run audit_data_lineage.py before returning."
        ),
        author,
    )
    if _has_blocking_findings(input_result):
        manifest["repair_rounds"] += 1
        manifest["stage"] = Stage.CHANGES_REQUIRED.value
        store.save(manifest)
        return manifest
    input_commit = _commit_author_draft(store, manifest, author, "input")
    _advance(store, manifest, "input_review_started")
    manifest, input_commit = _run_input_review_loop(
        project_root,
        run_dir,
        question_id,
        store,
        manifest,
        runner,
        author,
        input_commit,
        controller_audit,
    )
    if not manifest["active"]:
        return manifest
    if not approve_input:
        store.save(manifest)
        return manifest
    manifest["approvals"]["input_frozen"] = True
    manifest = freeze_inputs(run_dir, author, manifest)
    repo = GitRepo(project_root)
    repo.tag(f"exam/{question_id}/input-frozen", input_commit)
    _advance(store, manifest, "input_frozen")
    _advance(store, manifest, "output_started")
    output = _execute_task(
        run_dir,
        runner,
        "author",
        "output_build",
        "Create answer, Rubrics, and output audit.",
        author,
    )
    if _has_blocking_findings(output):
        manifest["repair_rounds"] += 1
        manifest["stage"] = Stage.CHANGES_REQUIRED.value
        store.save(manifest)
        return manifest
    output_commit = _commit_author_draft(store, manifest, author, "output")
    _advance(store, manifest, "output_review_started")
    review_workspaces = _refresh_review_worktrees(
        project_root,
        run_dir,
        question_id,
        output_commit,
    )
    reviews = _run_review_round(
        run_dir,
        runner,
        review_workspaces,
        controller_audit,
    )
    _record_reviews(manifest, *reviews)
    changed = _blocked_or_changed(store, manifest, reviews)
    if changed:
        return changed
    _advance(store, manifest, "output_passed")
    return _advance(store, manifest, "human_review_started")


def _run_workflow(
    project_root: Path,
    runs_root: Path,
    question_id: str,
    runner,
    approve_input: bool,
    coordinator_check: bool,
    controller_audit=None,
) -> dict:
    try:
        return _run_workflow_impl(
            project_root,
            runs_root,
            question_id,
            runner,
            approve_input,
            coordinator_check,
            controller_audit,
        )
    except InvalidAgentOutputError as exc:
        store = RunStore(runs_root)
        manifest = store.load(question_id)
        manifest["stage"] = Stage.BLOCKED.value
        manifest["active"] = False
        manifest["reviews"]["agent-output-error"] = str(exc)
        store.save(manifest)
        return manifest


def run_mock_workflow(
    project_root: Path,
    runs_root: Path,
    question_id: str,
    runner,
    approve_input: bool,
) -> dict:
    return _run_workflow(
        project_root,
        runs_root,
        question_id,
        runner,
        approve_input,
        coordinator_check=False,
        controller_audit=None,
    )


def run_real_workflow(
    project_root: Path,
    runs_root: Path,
    question_id: str,
    runners: dict,
    approve_input: bool,
) -> dict:
    if set(runners) != {
        "coordinator",
        "author",
        "material-reviewer",
        "quality-reviewer",
    }:
        raise WorkflowError("real workflow requires all four agent runners")
    return _run_workflow(
        project_root,
        runs_root,
        question_id,
        runners,
        approve_input,
        coordinator_check=True,
        controller_audit=run_controller_audits,
    )


def release_run(
    project_root: Path,
    runs_root: Path,
    question_id: str,
    approved: bool,
) -> dict:
    if not approved:
        raise WorkflowError("final release requires explicit human approval")
    store = RunStore(runs_root)
    manifest = store.load(question_id)
    run_dir = runs_root.resolve() / question_id
    author = run_dir / "worktrees" / "author"
    if not verify_hashes(run_dir, author, manifest):
        manifest["stage"] = Stage.INPUT_INVALIDATED.value
        manifest["active"] = False
        store.save(manifest)
        raise WorkflowError("frozen inputs changed before release")
    if Stage(manifest["stage"]) != Stage.HUMAN_REVIEW:
        raise WorkflowError("run is not ready for release")
    manifest["approvals"]["final_release"] = True
    manifest["stage"] = transition(
        Stage.HUMAN_REVIEW,
        "released",
    ).value
    manifest["active"] = False
    store.save(manifest)
    GitRepo(project_root).tag(
        f"exam/{question_id}/released",
        manifest["base_commit"],
    )
    return manifest
