import json
import os
from pathlib import Path

from .schema import SchemaValidationError, validate_result


class ResultSubmissionError(ValueError):
    """A result cannot be accepted for the referenced task."""


READ_ONLY_AGENTS = {"material-reviewer", "quality-reviewer"}


def _task_path(run_dir: Path, task_id: str) -> tuple[str, dict]:
    for path in (run_dir / "tasks").glob(f"*/{task_id}.json"):
        return path.parent.name, json.loads(path.read_text(encoding="utf-8"))
    raise ResultSubmissionError(f"unknown task: {task_id}")


def _render_markdown_report(
    agent: str,
    task: dict,
    result: dict,
) -> str:
    lines = [
        f"# {agent} 执行报告",
        "",
        f"- 任务：{task['task_id']}",
        f"- 阶段：{task['stage']}",
        f"- 状态：{result['status']}",
        f"- 基准提交：{task['base_commit']}",
        "",
        "## 任务说明",
        "",
        task["instructions"],
        "",
        "## 检查项",
        "",
    ]
    if result["checked_items"]:
        lines.extend(f"- {item}" for item in result["checked_items"])
    else:
        lines.append("未记录检查项。")
    lines.extend(["", "## 执行命令", ""])
    if result["commands_run"]:
        lines.extend(f"- `{command}`" for command in result["commands_run"])
    else:
        lines.append("未记录执行命令。")
    lines.extend(["", "## 审查发现", ""])
    if result["findings"]:
        for finding in result["findings"]:
            lines.extend(
                [
                    f"### {finding['id']}",
                    "",
                    f"- 严重度：{finding['severity']}",
                    f"- 分类：{finding['classification']}",
                    f"- 文件：{finding['file']}",
                    f"- 字段：{finding['field']}",
                    f"- 证据：{finding['evidence']}",
                    f"- 处理要求：{finding['required_action']}",
                    "",
                ]
            )
    else:
        lines.extend(["未发现问题。", ""])
    lines.extend(["## 产物与哈希", ""])
    lines.append(
        "产物：" + (
            "、".join(result["artifacts_written"])
            if result["artifacts_written"]
            else "无"
        )
    )
    if result["output_hashes"]:
        lines.extend(
            f"- {path}: {digest}"
            for path, digest in sorted(result["output_hashes"].items())
        )
    else:
        lines.append("哈希：无")
    return "\n".join(lines).strip() + "\n"


def submit_result(run_dir: Path, expected_task_id: str, result: dict) -> dict:
    run_dir = run_dir.resolve()
    try:
        validate_result(result)
    except SchemaValidationError as exc:
        raise ResultSubmissionError(str(exc)) from exc
    if result["task_id"] != expected_task_id:
        raise ResultSubmissionError("result task_id does not match task")
    agent, task = _task_path(run_dir, expected_task_id)
    if task["task_id"] != result["task_id"]:
        raise ResultSubmissionError("result references a different task")
    if agent in READ_ONLY_AGENTS and result["artifacts_written"]:
        raise ResultSubmissionError(f"{agent} must not write artifacts")
    target = run_dir / "reports" / agent / f"{expected_task_id}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, target)
    report_target = target.with_suffix(".md")
    report_temporary = report_target.with_suffix(".md.tmp")
    report_temporary.write_text(
        _render_markdown_report(agent, task, result),
        encoding="utf-8",
    )
    os.replace(report_temporary, report_target)
    return result
