import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_structured_style_script_flags_ai_phrases_in_csv(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "input" / "materials.csv").write_text(
        "object_id,note\nA-01,综上所述，这一方案全面提升经营效率\n",
        encoding="utf-8",
    )

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "audit_structured_style.py"),
            "--project-root",
            str(tmp_path),
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 1
    payload = json.loads(completed.stdout)
    assert payload["findings"][0]["file"] == "input/materials.csv"
    assert "综上所述" in payload["findings"][0]["value"]


def test_structured_style_script_accepts_plain_business_text(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "input" / "materials.csv").write_text(
        "object_id,note\nA-01,华东仓有一批商品等待质量检测\n",
        encoding="utf-8",
    )

    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "audit_structured_style.py"),
            "--project-root",
            str(tmp_path),
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0
    assert json.loads(completed.stdout)["findings"] == []
