#!/usr/bin/env python3

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from exam_agents.structured_style import audit_structured_prose


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", default=".")
    args = parser.parse_args()
    payload = audit_structured_prose(Path(args.project_root))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1 if payload["findings"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
