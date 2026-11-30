import json
import sys
from pathlib import Path

from exam_agents.data_lineage import audit_data_lineage


def write_csv(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_lineage(project: Path, **overrides) -> dict:
    lineage = {
        "schema_version": 1,
        "question_id": "q1",
        "status": "passed",
        "final_input_dir": "input",
        "process_dir": "input/process",
        "atomic_objects": [
            {
                "id": "product",
                "description": "商品主数据",
                "grain": "sku",
                "key_fields": ["sku_id"],
                "source_files": ["input/product.csv"],
            },
            {
                "id": "price_rule",
                "description": "价格规则",
                "grain": "channel_sku",
                "key_fields": ["rule_id"],
                "source_files": ["input/process/rules.csv"],
            },
            {
                "id": "order_event",
                "description": "订单商品事件",
                "grain": "order_line",
                "key_fields": ["line_id"],
                "source_files": ["input/order.csv"],
            },
        ],
        "events": [
            {
                "id": "order_created",
                "inputs": ["product", "price_rule"],
                "outputs": ["input/order.csv"],
                "time_field": "paid_at",
            }
        ],
        "final_files": [
            {
                "path": "input/product.csv",
                "grain": "sku",
                "key_fields": ["sku_id"],
                "object_ids": ["product"],
            },
            {
                "path": "input/order.csv",
                "grain": "order_line",
                "key_fields": ["line_id"],
                "object_ids": ["order_event"],
            },
        ],
        "references": [
            {
                "from_file": "input/order.csv",
                "from_field": "sku_id",
                "to_file": "input/product.csv",
                "to_field": "sku_id",
            }
        ],
        "validation_commands": [
            {
                "id": "project_checks",
                "command": [
                    sys.executable,
                    "-c",
                    (
                        "import json; print(json.dumps({"
                        "'status':'passed','check_categories':{"
                        "'numeric_conservation':['sums'],"
                        "'state_consistency':['states'],"
                        "'temporal_order':['times']}}))"
                    ),
                ],
                "categories": [
                    "numeric_conservation",
                    "state_consistency",
                    "temporal_order",
                ],
            }
        ],
    }
    lineage.update(overrides)
    path = project / "docs" / "specs" / "数据血缘.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return lineage


def prepare_project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    write_csv(project / "input" / "product.csv", "sku_id,name\nS1,商品一\n")
    write_csv(
        project / "input" / "order.csv",
        "line_id,sku_id,quantity,paid_amount,status,paid_at\n"
        "L1,S1,2,20.00,已完成,2027-01-01T10:00:00+08:00\n",
    )
    write_csv(
        project / "input" / "process" / "rules.csv",
        "rule_id,price\nR1,10.00\n",
    )
    return project


def test_data_lineage_requires_manifest(tmp_path):
    project = prepare_project(tmp_path)

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("数据血缘" in error for error in result["errors"])


def test_data_lineage_accepts_declared_projection_and_validation_checks(tmp_path):
    project = prepare_project(tmp_path)
    write_lineage(project)

    result = audit_data_lineage(project)

    assert result["status"] == "passed"
    assert result["metrics"]["atomic_objects"] == 3
    assert result["metrics"]["events"] == 1
    assert result["metrics"]["final_files"] == 2
    assert result["metrics"]["validation_commands"] == 1


def test_data_lineage_rejects_undeclared_final_file(tmp_path):
    project = prepare_project(tmp_path)
    write_csv(project / "input" / "undisclosed.csv", "id\nU1\n")
    write_lineage(project)

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("未登记最终文件" in error for error in result["errors"])


def test_data_lineage_rejects_final_reference_to_process_file(tmp_path):
    project = prepare_project(tmp_path)
    write_csv(
        project / "input" / "order.csv",
        "line_id,sku_id,rule_id,quantity,paid_amount,status,paid_at\n"
        "L1,S1,R1,2,20.00,已完成,2027-01-01T10:00:00+08:00\n",
    )
    lineage = write_lineage(project)
    lineage["references"].append(
        {
            "from_file": "input/order.csv",
            "from_field": "rule_id",
            "to_file": "input/process/rules.csv",
            "to_field": "rule_id",
        }
    )
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("不得引用过程文件" in error for error in result["errors"])


def test_data_lineage_requires_amount_state_and_time_checks(tmp_path):
    project = prepare_project(tmp_path)
    lineage = write_lineage(project)
    lineage["validation_commands"][0]["categories"] = ["numeric_conservation"]
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("state_consistency" in error for error in result["errors"])
    assert any("temporal_order" in error for error in result["errors"])


def test_data_lineage_requires_executed_category_evidence(tmp_path):
    project = prepare_project(tmp_path)
    lineage = write_lineage(project)
    lineage["validation_commands"][0]["command"] = [
        sys.executable,
        "-c",
        "print('{\"status\": \"passed\"}')",
    ]
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("未报告" in error for error in result["errors"])


def test_data_lineage_rejects_failed_validation_status(tmp_path):
    project = prepare_project(tmp_path)
    lineage = write_lineage(project)
    lineage["validation_commands"][0]["command"] = [
        sys.executable,
        "-c",
        (
            "import json; print(json.dumps({"
            "'status':'failed','check_categories':{"
            "'numeric_conservation':['sums'],"
            "'state_consistency':['states'],"
            "'temporal_order':['times']}}))"
        ),
    ]
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("status" in error for error in result["errors"])


def test_data_lineage_requires_process_backed_event(tmp_path):
    project = prepare_project(tmp_path)
    lineage = write_lineage(project)
    for item in lineage["atomic_objects"]:
        if item["id"] == "price_rule":
            item["source_files"] = ["input/product.csv"]
    (project / "input" / "process" / "rules.csv").unlink()
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("过程文件" in error for error in result["errors"])


def test_data_lineage_rejects_unknown_event_dependency(tmp_path):
    project = prepare_project(tmp_path)
    lineage = write_lineage(project)
    lineage["events"][0]["event_inputs"] = ["missing_event"]
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("event_inputs" in error for error in result["errors"])


def test_data_lineage_rejects_unknown_final_event_anchor(tmp_path):
    project = prepare_project(tmp_path)
    lineage = write_lineage(project)
    lineage["final_files"][1]["event_ids"] = ["missing_event"]
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("event_ids" in error for error in result["errors"])


def test_data_lineage_rejects_nonunique_reference_target(tmp_path):
    project = prepare_project(tmp_path)
    write_csv(
        project / "input" / "order.csv",
        "line_id,order_id,sku_id,quantity,paid_amount,status,paid_at\n"
        "L1,O1,S1,1,10.00,已完成,2027-01-01T10:00:00+08:00\n"
        "L2,O1,S1,1,10.00,已完成,2027-01-01T11:00:00+08:00\n",
    )
    lineage = write_lineage(project)
    lineage["references"].append(
        {
            "from_file": "input/order.csv",
            "from_field": "order_id",
            "to_file": "input/order.csv",
            "to_field": "order_id",
        }
    )
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "failed"
    assert any("目标字段不唯一" in error for error in result["errors"])


def test_data_lineage_accepts_latest_view_for_versioned_target(tmp_path):
    project = prepare_project(tmp_path)
    write_csv(
        project / "input" / "order.csv",
        "line_id,order_id,sku_id,quantity,paid_amount,status,paid_at,exported_at\n"
        "L1,O1,S1,1,10.00,待发货,2027-01-01T10:00:00+08:00,"
        "2027-01-01T11:00:00+08:00\n"
        "L2,O1,S1,1,10.00,已完成,2027-01-01T10:00:00+08:00,"
        "2027-01-02T11:00:00+08:00\n",
    )
    lineage = write_lineage(project)
    lineage["references"].append(
        {
            "from_file": "input/order.csv",
            "from_field": "order_id",
            "to_file": "input/order.csv",
            "to_field": "order_id",
            "target_view": {
                "key_fields": ["order_id"],
                "order_by": "exported_at",
                "descending": True,
            },
        }
    )
    (project / "docs" / "specs" / "数据血缘.json").write_text(
        json.dumps(lineage, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = audit_data_lineage(project)

    assert result["status"] == "passed"
