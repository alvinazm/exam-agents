#!/usr/bin/env python3

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", default=".")
    args = parser.parse_args()
    project = Path(args.project_root).resolve()
    agents_home = Path(
        os.environ.get("DSH_AGENTS_HOME", "~/.codex")
    ).expanduser()
    audit_script = (
        agents_home
        / "skills"
        / "rubrics-growth-exam"
        / "scripts"
        / "audit_ai_style.py"
    )
    if not audit_script.is_file():
        print(
            json.dumps(
                {
                    "status": "blocked",
                    "errors": [f"审计脚本不存在: {audit_script}"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1

    paths = [
        project / relative
        for relative in (
            "docs/reviews",
            "docs/specs",
            "input",
            "output",
            "README.md",
            "数据伪造核查.md",
        )
        if (project / relative).exists()
    ]
    if not paths:
        print(
            json.dumps(
                {
                    "status": "blocked",
                    "errors": ["没有可检查的 Markdown 文档"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1

    command = [sys.executable, str(audit_script)]
    for path in paths:
        command.extend(["--path", str(path)])
    completed = subprocess.run(
        command,
        cwd=project,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.stdout:
        print(completed.stdout, end="")
    if completed.stderr:
        print(completed.stderr, file=sys.stderr, end="")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
