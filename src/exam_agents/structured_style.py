import csv
import json
import re
from pathlib import Path


STOCK_PHRASES = (
    "综上所述",
    "总而言之",
    "值得注意的是",
    "需要指出的是",
    "不难发现",
    "由此可见",
    "全面提升",
    "系统化提升",
    "持续赋能",
    "深度融合",
    "本文旨在",
    "本文将",
    "作为AI",
    "作为 AI",
)
DECORATIVE_RE = re.compile(r"[→←↔⇒⇐—–]")
EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
MARKDOWN_START_RE = re.compile(r"^\s*(?:[-*#>]|\d+[.)、])\s+")


def _issues(value: str) -> list[str]:
    issues = []
    phrases = [phrase for phrase in STOCK_PHRASES if phrase in value]
    if phrases:
        issues.append("套话: " + ", ".join(phrases))
    if DECORATIVE_RE.search(value):
        issues.append("装饰符号")
    if EMOJI_RE.search(value):
        issues.append("emoji")
    if MARKDOWN_START_RE.search(value):
        issues.append("Markdown 列表或标题标记")
    if "**" in value:
        issues.append("Markdown 加粗")
    if "`" in value:
        issues.append("Markdown 行内代码")
    return issues


def _structured_strings(path: Path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for row_number, row in enumerate(reader, start=2):
                for field, value in row.items():
                    if value:
                        yield f"row {row_number} / {field}", value
        return

    payload = json.loads(path.read_text(encoding="utf-8-sig"))

    def walk(value, location):
        if isinstance(value, dict):
            for key, child in value.items():
                yield from walk(child, f"{location}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, f"{location}[{index}]")
        elif isinstance(value, str) and value.strip():
            yield location.lstrip("."), value

    yield from walk(payload, "")


def audit_structured_prose(project_root: Path) -> dict:
    project = project_root.resolve()
    paths = sorted((project / "input").rglob("*.csv"))
    output = project / "output"
    if output.is_dir():
        paths.extend(sorted(output.rglob("*.csv")))
        paths.extend(sorted(output.rglob("*.json")))

    findings = []
    for path in paths:
        for location, value in _structured_strings(path):
            issues = _issues(value)
            if issues:
                findings.append(
                    {
                        "file": str(path.relative_to(project)),
                        "field": location,
                        "value": value,
                        "issues": issues,
                    }
                )
    return {
        "project_root": str(project),
        "scanned_files": [str(path.relative_to(project)) for path in paths],
        "findings": findings,
        "manual_review_required": [
            "结构化字段中的重复说明是否符合同一业务事件",
            "评分条款中的重复句式是否属于必要判定语法",
        ],
        "disclaimer": (
            "规则检查只能识别常见文风与格式痕迹，不能证明文本作者身份。"
        ),
    }
