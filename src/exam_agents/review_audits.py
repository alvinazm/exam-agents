import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .data_forgery_signals import audit_data_forgery_signals
from .structured_style import audit_structured_prose


@dataclass(frozen=True)
class RequiredAudit:
    check_id: str
    command: str
    executable: str


REQUIRED_AUDITS = {
    "quality-reviewer": (
        RequiredAudit(
            check_id="ai_style_markdown",
            command=(
                'python3 "$DSH_AGENTS_HOME/skills/rubrics-growth-exam/scripts/'
                'audit_package_style.py" --project-root .'
            ),
            executable="audit_package_style.py",
        ),
        RequiredAudit(
            check_id="ai_style_project",
            command=(
                'python3 "$EXAM_AGENTS_HOME/scripts/audit_project_style.py" '
                "--project-root ."
            ),
            executable="audit_project_style.py",
        ),
        RequiredAudit(
            check_id="ai_style_structured",
            command=(
                'python3 "$EXAM_AGENTS_HOME/scripts/audit_structured_style.py" '
                "--project-root ."
            ),
            executable="audit_structured_style.py",
        ),
    ),
    "material-reviewer": (
        RequiredAudit(
            check_id="data_lineage",
            command=(
                'python3 "$EXAM_AGENTS_HOME/scripts/audit_data_lineage.py" '
                "--project-root ."
            ),
            executable="audit_data_lineage.py",
        ),
        RequiredAudit(
            check_id="data_realism_design",
            command=(
                'python3 "$DSH_AGENTS_HOME/skills/rubrics-growth-exam/scripts/'
                'check_data_realism_design.py" '
                "--design docs/reviews/数据真实性设计检查.md"
            ),
            executable="check_data_realism_design.py",
        ),
        RequiredAudit(
            check_id="data_realism_scan",
            command=(
                'python3 "$DSH_AGENTS_HOME/skills/rubrics-growth-exam/scripts/'
                'audit_data_realism.py" --project-root .'
            ),
            executable="audit_data_realism.py",
        ),
        RequiredAudit(
            check_id="data_forgery_signals",
            command=(
                'python3 "$EXAM_AGENTS_HOME/scripts/'
                'audit_data_forgery_signals.py" --project-root .'
            ),
            executable="audit_data_forgery_signals.py",
        ),
        RequiredAudit(
            check_id="project_data_realism",
            command="python3 scripts/validate_data_realism.py",
            executable="validate_data_realism.py",
        ),
    ),
}

MATERIAL_SEMANTIC_CHECKS = (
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
)


def forensic_input_items(workspace: Path) -> list[str]:
    input_dir = workspace / "input"
    if not input_dir.is_dir():
        return []
    return sorted(
        f"input/{path.relative_to(input_dir).as_posix()}"
        for path in input_dir.rglob("*")
        if path.is_file()
    )


def review_instructions(
    agent: str,
    base: str,
    workspace: Path | None = None,
) -> str:
    audits = REQUIRED_AUDITS[agent]
    lines = [
        base,
        "",
        "必须执行以下监测，并在 checked_items 和 commands_run 中留下对应证据：",
    ]
    lines.extend(
        f"{audit.check_id} {audit.command}"
        for audit in audits
    )
    if agent == "material-reviewer" and workspace is not None:
        lines.extend(
            [
                "",
                "开始前必须先读取并遵循：",
                "$EXAM_AGENTS_HOME/agents/material-reviewer/FORENSIC_REVIEW.md",
                "",
                "必须逐份读取以下 input 文件；不能只看脚本结果、文件名或摘要：",
                *forensic_input_items(workspace),
                "",
                "每个文件必须在 checked_items 中记录：",
                *(
                    f"material_forensic_review:{path}"
                    for path in forensic_input_items(workspace)
                ),
                "",
                "还必须完成并记录以下通用语义检查；不适用时记录 "
                "semantic:<check>:not_applicable:<reason>：",
                *MATERIAL_SEMANTIC_CHECKS,
            ]
        )
    return "\n".join(lines)


def audit_evidence_findings(
    agent: str,
    result: dict,
    workspace: Path | None = None,
) -> list[dict]:
    checked = set(result["checked_items"])
    commands = result["commands_run"]
    missing = [
        audit
        for audit in REQUIRED_AUDITS[agent]
        if not any(
            item == audit.check_id
            or item.startswith(f"{audit.check_id}:")
            for item in checked
        )
        or not any(audit.executable in command for command in commands)
    ]
    if not missing:
        evidence_findings = []
    else:
        evidence = "; ".join(
            f"{audit.check_id} 缺少 {audit.executable} 执行证据"
            for audit in missing
        )
        evidence_findings = [
            {
                "id": f"AUD-{agent}-missing",
                "severity": "high",
                "classification": "specification_gap",
                "file": "review-result",
                "field": "checked_items/commands_run",
                "evidence": evidence,
                "required_action": (
                    "执行全部强制监测，记录 check_id 和实际命令后重新提交审查结果。"
                ),
            }
        ]

    if agent == "material-reviewer" and workspace is not None:
        input_items = forensic_input_items(workspace)
        missing_files = [
            path
            for path in input_items
            if not any(
                item == f"material_forensic_review:{path}"
                or item.startswith(f"material_forensic_review:{path}:")
                or item.startswith(f"material_forensic_review:{path}：")
                for item in checked
            )
        ]
        if missing_files:
            evidence_findings.append(
                {
                    "id": "AUD-material-reviewer-input-files",
                    "severity": "high",
                    "classification": "specification_gap",
                    "file": "input",
                    "field": "checked_items",
                    "evidence": (
                        "缺少逐份语义审查证据: "
                        + ", ".join(missing_files)
                    ),
                    "required_action": (
                        "逐份读取全部 input 文件，并记录 "
                        "material_forensic_review:<相对路径>。"
                    ),
                }
            )
        missing_semantics = [
            check_id
            for check_id in MATERIAL_SEMANTIC_CHECKS
            if not any(
                item == check_id
                or item.startswith(f"{check_id}:")
                for item in checked
            )
        ]
        if missing_semantics:
            evidence_findings.append(
                {
                    "id": "AUD-material-reviewer-semantic-checks",
                    "severity": "high",
                    "classification": "specification_gap",
                    "file": "input",
                    "field": "checked_items",
                    "evidence": (
                        "缺少通用语义检查证据: "
                        + ", ".join(missing_semantics)
                    ),
                    "required_action": (
                        "完成通用语义检查；不适用项写明理由并记录 "
                        "semantic:<check>:not_applicable:<reason>。"
                    ),
                }
            )
    return evidence_findings


def apply_audit_evidence_gate(
    agent: str,
    result: dict,
    workspace: Path | None = None,
) -> dict:
    updated = dict(result)
    findings = list(updated["findings"])
    findings.extend(audit_evidence_findings(agent, updated, workspace))
    updated["findings"] = findings
    if findings:
        updated["status"] = "changes_required"
    return updated


def _command_finding(
    audit: RequiredAudit,
    action: str,
) -> dict:
    return {
        "id": f"CTRL-{audit.check_id}",
        "severity": "high",
        "classification": "specification_gap",
        "file": ".",
        "field": audit.executable,
        "evidence": action,
        "required_action": (
            f"补齐或修复 {audit.executable} 的审计输入，重新执行全部审查。"
        ),
    }


def _run_required_command(
    audit: RequiredAudit,
    workspace: Path,
) -> list[dict]:
    env = {
        **os.environ,
        "DSH_AGENTS_HOME": os.environ.get(
            "DSH_AGENTS_HOME",
            str(Path.home() / ".codex"),
        ),
        "EXAM_AGENTS_HOME": os.environ.get(
            "EXAM_AGENTS_HOME",
            str(Path(__file__).resolve().parents[2]),
        ),
    }
    command = shlex.split(audit.command)
    for key, value in env.items():
        command = [
            part.replace(f"${{{key}}}", value).replace(f"${key}", value)
            for part in command
        ]
    if command and command[0] == "python3":
        command[0] = sys.executable
    executable = command[1] if len(command) > 1 else ""
    if executable and not Path(executable).is_file():
        return [
            _command_finding(
                audit,
                f"审计脚本不存在: {executable}",
            )
        ]
    completed = subprocess.run(
        command,
        cwd=workspace,
        text=True,
        capture_output=True,
        check=False,
        env=env,
    )
    if completed.returncode == 0:
        return []
    output = (completed.stdout or completed.stderr).strip()
    if len(output) > 1200:
        output = output[:1200] + "..."
    return [
        _command_finding(
            audit,
            output or f"审计命令退出码为 {completed.returncode}",
        )
    ]


def run_controller_audits(agent: str, workspace: Path) -> list[dict]:
    """Run deterministic review gates instead of trusting agent self-report."""
    audits = REQUIRED_AUDITS[agent]
    findings: list[dict] = []

    for audit in audits:
        if audit.executable in {
            "audit_structured_style.py",
            "audit_data_forgery_signals.py",
        }:
            continue
        if audit.executable == "validate_data_realism.py":
            path = workspace / "scripts" / audit.executable
            if not path.is_file():
                findings.append(
                    _command_finding(
                        audit,
                        f"项目专用校验器不存在: {path.relative_to(workspace)}",
                    )
                )
                continue
            command = [sys.executable, f"scripts/{audit.executable}"]
            completed = subprocess.run(
                command,
                cwd=workspace,
                text=True,
                capture_output=True,
                check=False,
            )
            if completed.returncode != 0:
                output = (completed.stdout or completed.stderr).strip()
                findings.append(
                    _command_finding(
                        audit,
                        output or f"项目专用校验器退出码为 {completed.returncode}",
                    )
                )
            continue
        findings.extend(_run_required_command(audit, workspace))

    if agent == "quality-reviewer":
        payload = audit_structured_prose(workspace)
        for index, finding in enumerate(payload["findings"], start=1):
            findings.append(
                {
                    "id": f"CTRL-AI-STRUCTURED-{index}",
                    "severity": "high",
                    "classification": "material_defect",
                    "file": finding["file"],
                    "field": finding["field"],
                    "evidence": (
                        f"{finding['value']}；问题: "
                        + "、".join(finding["issues"])
                    ),
                    "required_action": "改写结构化材料中的机器腔调或格式痕迹。",
                }
            )
    if agent == "material-reviewer":
        payload = audit_data_forgery_signals(workspace)
        findings.extend(payload["findings"])
    return findings
