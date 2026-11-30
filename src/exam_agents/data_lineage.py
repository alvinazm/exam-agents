import csv
import json
import subprocess
from pathlib import Path


LINEAGE_PATH = Path("docs/specs/数据血缘.json")
REQUIRED_VALIDATION_CATEGORIES = {
    "numeric_conservation",
    "state_consistency",
    "temporal_order",
}


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _relative_path(project: Path, value: str) -> Path | None:
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    return project / candidate


def audit_data_lineage(project_root: Path) -> dict:
    project = project_root.resolve()
    errors: list[str] = []
    metrics: dict[str, object] = {}
    manifest_path = project / LINEAGE_PATH
    if not manifest_path.is_file():
        return {
            "status": "failed",
            "errors": [f"缺少数据血缘清单: {LINEAGE_PATH.as_posix()}"],
            "metrics": metrics,
        }

    try:
        lineage = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "failed",
            "errors": [f"数据血缘清单无法读取: {exc}"],
            "metrics": metrics,
        }

    if not isinstance(lineage, dict):
        return {
            "status": "failed",
            "errors": ["数据血缘清单顶层必须是对象"],
            "metrics": metrics,
        }
    if lineage.get("schema_version") != 1:
        errors.append("数据血缘 schema_version 必须为 1")
    if lineage.get("status") != "passed":
        errors.append("数据血缘设计状态必须为 passed")

    final_dir_value = lineage.get("final_input_dir", "input")
    process_dir_value = lineage.get("process_dir", "input/process")
    final_dir = _relative_path(project, final_dir_value)
    process_dir = _relative_path(project, process_dir_value)
    if final_dir is None or not final_dir.is_dir():
        errors.append("final_input_dir 必须指向项目内已存在的最终材料目录")
        final_dir = project / "input"
    if process_dir is None or not process_dir.is_dir():
        errors.append("process_dir 必须指向项目内已存在的过程数据目录")
        process_dir = project / "input" / "process"

    atomic_objects = lineage.get("atomic_objects", [])
    events = lineage.get("events", [])
    final_files = lineage.get("final_files", [])
    references = lineage.get("references", [])
    validation_commands = lineage.get("validation_commands", [])
    if not isinstance(atomic_objects, list) or len(atomic_objects) < 3:
        errors.append("atomic_objects 至少需要三个原子业务对象")
        atomic_objects = []
    if not isinstance(events, list) or not events:
        errors.append("events 至少需要一条因果事件")
        events = []
    if not isinstance(final_files, list) or not final_files:
        errors.append("final_files 至少需要一个最终投影")
        final_files = []
    if not isinstance(references, list):
        errors.append("references 必须是数组")
        references = []
    if not isinstance(validation_commands, list) or not validation_commands:
        errors.append("validation_commands 至少需要一条自动校验命令")
        validation_commands = []
    event_order = {
        str(event.get("id", "")): index
        for index, event in enumerate(events)
        if isinstance(event, dict) and str(event.get("id", "")).strip()
    }

    object_ids: set[str] = set()
    process_source_object_ids: set[str] = set()
    declared_source_files: set[str] = set()
    for index, item in enumerate(atomic_objects):
        if not isinstance(item, dict):
            errors.append(f"atomic_objects[{index}] 必须是对象")
            continue
        object_id = str(item.get("id", "")).strip()
        if not object_id:
            errors.append(f"atomic_objects[{index}] 缺少 id")
        elif object_id in object_ids:
            errors.append(f"atomic_objects id 重复: {object_id}")
        object_ids.add(object_id)
        for value in item.get("key_fields", []):
            if not str(value).strip():
                errors.append(f"atomic object {object_id} 的 key_fields 含空值")
        source_files = item.get("source_files", [])
        if not isinstance(source_files, list) or not source_files:
            errors.append(f"atomic object {object_id} 缺少 source_files")
            continue
        for value in source_files:
            path = _relative_path(project, str(value))
            if path is None or not path.is_file():
                errors.append(f"atomic object {object_id} 的来源不存在: {value}")
                continue
            declared_source_files.add(path.relative_to(project).as_posix())
            if process_dir in path.parents:
                process_source_object_ids.add(object_id)

    actual_process_files = {
        path.relative_to(project).as_posix()
        for path in process_dir.rglob("*")
        if path.is_file()
    }
    undeclared_process = sorted(actual_process_files - declared_source_files)
    if undeclared_process:
        errors.append(
            "存在未登记为原子对象来源的过程文件: "
            + ", ".join(undeclared_process)
        )
    if not actual_process_files:
        errors.append("缺少 input/process 过程文件，无法证明原子到最终的投影")

    final_paths: set[str] = set()
    final_keys: dict[str, set[str]] = {}
    for index, item in enumerate(final_files):
        if not isinstance(item, dict):
            errors.append(f"final_files[{index}] 必须是对象")
            continue
        value = str(item.get("path", "")).strip()
        path = _relative_path(project, value)
        if path is None or not path.is_file():
            errors.append(f"最终文件不存在: {value}")
            continue
        relative = path.relative_to(project).as_posix()
        if process_dir in path.parents:
            errors.append(f"final_files 不得声明过程目录文件: {relative}")
        final_paths.add(relative)
        final_keys[relative] = {
            str(field) for field in item.get("key_fields", [])
        }
        unknown_objects = [
            object_id
            for object_id in item.get("object_ids", [])
            if object_id not in object_ids
        ]
        if unknown_objects:
            errors.append(
                f"最终文件 {relative} 引用了未知原子对象: "
                + ", ".join(unknown_objects)
            )
        unknown_events = [
            event_id
            for event_id in item.get("event_ids", [])
            if event_id not in event_order
        ]
        if unknown_events:
            errors.append(
                f"最终文件 {relative} 的 event_ids 不存在: "
                + ", ".join(unknown_events)
            )
        key_fields = sorted(final_keys[relative])
        if key_fields and path.suffix.lower() == ".csv":
            fields, rows = _read_csv(path)
            missing_keys = [field for field in key_fields if field not in fields]
            if missing_keys:
                errors.append(
                    f"最终文件 {relative} 的主键字段不存在: "
                    + ", ".join(missing_keys)
                )
            elif rows:
                key_values = [
                    tuple(row.get(field, "") for field in key_fields)
                    for row in rows
                ]
                if len(set(key_values)) != len(key_values):
                    errors.append(f"最终文件 {relative} 的主键不唯一")

    actual_final_files = {
        path.relative_to(project).as_posix()
        for path in final_dir.iterdir()
        if path.is_file()
    }
    missing_declarations = sorted(actual_final_files - final_paths)
    if missing_declarations:
        errors.append("存在未登记最终文件: " + ", ".join(missing_declarations))
    stale_declarations = sorted(final_paths - actual_final_files)
    if stale_declarations:
        errors.append("最终文件登记与实际目录不一致: " + ", ".join(stale_declarations))

    process_backed_event = False
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            errors.append(f"events[{index}] 必须是对象")
            continue
        event_id = str(event.get("id", "")).strip() or f"events[{index}]"
        unknown_inputs = [
            object_id
            for object_id in event.get("inputs", [])
            if object_id not in object_ids
        ]
        if unknown_inputs:
            errors.append(
                f"事件 {event_id} 引用了未知原子对象: "
                + ", ".join(unknown_inputs)
            )
        unknown_event_inputs = [
            dependency
            for dependency in event.get("event_inputs", [])
            if dependency not in event_order
        ]
        if unknown_event_inputs:
            errors.append(
                f"事件 {event_id} 的 event_inputs 不存在: "
                + ", ".join(unknown_event_inputs)
            )
        forward_event_inputs = [
            dependency
            for dependency in event.get("event_inputs", [])
            if dependency in event_order
            and event_order[str(dependency)] >= index
        ]
        if forward_event_inputs:
            errors.append(
                f"事件 {event_id} 的 event_inputs 必须引用前序事件: "
                + ", ".join(forward_event_inputs)
            )
        outputs = event.get("outputs", [])
        if not isinstance(outputs, list) or not outputs:
            errors.append(f"事件 {event_id} 缺少 outputs")
            continue
        if not any(str(value) in final_paths for value in outputs):
            errors.append(f"事件 {event_id} 没有投影到已登记的最终文件")
        if (
            any(object_id in process_source_object_ids for object_id in event.get("inputs", []))
            and any(str(value) in final_paths for value in outputs)
        ):
            process_backed_event = True
        for value in outputs:
            path = _relative_path(project, str(value))
            if path is None or not path.is_file():
                errors.append(f"事件 {event_id} 的输出不存在: {value}")
                continue
            time_field = str(event.get("time_field", "")).strip()
            if time_field and path.suffix.lower() == ".csv":
                fields, _ = _read_csv(path)
                if time_field not in fields:
                    errors.append(
                        f"事件 {event_id} 的时间字段不存在: "
                        f"{value}#{time_field}"
                    )
    if not process_backed_event:
        errors.append("没有任何过程原子对象通过事件投影到最终文件")

    reference_fields: set[tuple[str, str]] = set()
    resolved_references: list[tuple[Path, str, Path, str]] = []
    for index, reference in enumerate(references):
        if not isinstance(reference, dict):
            errors.append(f"references[{index}] 必须是对象")
            continue
        from_value = str(reference.get("from_file", "")).strip()
        from_field = str(reference.get("from_field", "")).strip()
        to_value = str(reference.get("to_file", "")).strip()
        to_field = str(reference.get("to_field", "")).strip()
        from_path = _relative_path(project, from_value)
        to_path = _relative_path(project, to_value)
        if (
            from_path is None
            or to_path is None
            or not from_path.is_file()
            or not to_path.is_file()
        ):
            errors.append(
                f"references[{index}] 指向不存在的文件: "
                f"{from_value} -> {to_value}"
            )
            continue
        from_relative = from_path.relative_to(project).as_posix()
        to_relative = to_path.relative_to(project).as_posix()
        if from_relative in final_paths and process_dir in to_path.parents:
            errors.append(
                f"最终文件不得引用过程文件: "
                f"{from_relative}#{from_field} -> {to_relative}"
            )
            continue
        from_fields, from_rows = _read_csv(from_path)
        to_fields, to_rows = _read_csv(to_path)
        if from_field not in from_fields or to_field not in to_fields:
            errors.append(
                f"引用字段不存在: {from_relative}#{from_field} -> "
                f"{to_relative}#{to_field}"
            )
            continue
        reference_fields.add((from_relative, from_field))
        target_view = reference.get("target_view")
        if target_view is not None:
            if not isinstance(target_view, dict):
                errors.append(
                    f"references[{index}].target_view 必须是对象"
                )
                continue
            view_keys = [
                str(value)
                for value in target_view.get("key_fields", [])
            ]
            order_by = str(target_view.get("order_by", ""))
            if (
                not view_keys
                or any(value not in to_fields for value in view_keys)
                or order_by not in to_fields
            ):
                errors.append(
                    f"references[{index}].target_view 字段无效"
                )
                continue
            descending = bool(target_view.get("descending", False))
            ordered_rows = sorted(
                to_rows,
                key=lambda row: row.get(order_by, ""),
                reverse=descending,
            )
            selected = {}
            for row in ordered_rows:
                key = tuple(row.get(field, "") for field in view_keys)
                selected.setdefault(key, row)
            target_values = {
                row.get(to_field, "")
                for row in selected.values()
                if row.get(to_field, "") not in {"", "NA"}
            }
        else:
            nonblank_target_values = [
                row.get(to_field, "")
                for row in to_rows
                if row.get(to_field, "") not in {"", "NA"}
            ]
            if len(set(nonblank_target_values)) != len(nonblank_target_values):
                errors.append(
                    f"引用目标字段不唯一: {to_relative}#{to_field}"
                )
            target_values = set(nonblank_target_values)
        dangling_values = sorted(
            {
                row.get(from_field, "")
                for row in from_rows
                if row.get(from_field, "") not in {"", "NA"}
                and row.get(from_field, "") not in target_values
            }
        )
        if dangling_values:
            errors.append(
                f"引用存在悬空值: {from_relative}#{from_field} -> "
                f"{to_relative}#{to_field}: "
                + ", ".join(dangling_values[:5])
            )
        resolved_references.append(
            (from_path, from_field, to_path, to_field)
        )

    for final_path in sorted(final_paths):
        path = project / final_path
        if path.suffix.lower() != ".csv":
            continue
        fields, _ = _read_csv(path)
        keys = final_keys.get(final_path, set())
        undeclared_ids = [
            field
            for field in fields
            if field.endswith("_id")
            and field not in keys
            and (final_path, field) not in reference_fields
        ]
        if undeclared_ids:
            errors.append(
                f"最终文件 {final_path} 存在未声明关系: "
                + ", ".join(undeclared_ids)
            )

    categories: set[str] = set()
    for index, item in enumerate(validation_commands):
        if not isinstance(item, dict):
            errors.append(f"validation_commands[{index}] 必须是对象")
            continue
        command = item.get("command", [])
        if (
            not isinstance(command, list)
            or not command
            or any(not str(part) for part in command)
        ):
            errors.append(f"validation_commands[{index}] command 非法")
            continue
        command_id = str(item.get("id", f"validation-{index + 1}"))
        categories.update(
            str(category) for category in item.get("categories", [])
        )
        completed = subprocess.run(
            [str(part) for part in command],
            cwd=project,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if completed.returncode:
            output = (completed.stdout or completed.stderr).strip()
            errors.append(
                f"数据守恒命令失败 {command_id}: "
                + (output[:800] if output else f"exit {completed.returncode}")
            )
            continue
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError:
            errors.append(
                f"数据守恒命令 {command_id} 未报告可解析的 check_categories 证据"
            )
            continue
        if payload.get("status") != "passed":
            errors.append(
                f"数据守恒命令 {command_id} 报告的 status 不是 passed"
            )
            continue
        executed_categories = payload.get("check_categories", {})
        if not isinstance(executed_categories, dict):
            errors.append(
                f"数据守恒命令 {command_id} 未报告 check_categories"
            )
            continue
        for category in item.get("categories", []):
            evidence = executed_categories.get(str(category))
            if not isinstance(evidence, list) or not evidence:
                errors.append(
                    f"数据守恒命令 {command_id} 未报告类别证据: {category}"
                )
    missing_categories = sorted(REQUIRED_VALIDATION_CATEGORIES - categories)
    if missing_categories:
        errors.append(
            "数据血缘缺少守恒类别: " + ", ".join(missing_categories)
        )

    metrics.update(
        {
            "atomic_objects": len(atomic_objects),
            "events": len(events),
            "final_files": len(final_paths),
            "references": len(resolved_references),
            "validation_commands": len(validation_commands),
            "validation_categories": sorted(categories),
        }
    )
    return {
        "status": "passed" if not errors else "failed",
        "errors": errors,
        "metrics": metrics,
    }
