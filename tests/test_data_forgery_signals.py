import csv
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def write_csv(path: Path, headers: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run_audit(project: Path) -> tuple[subprocess.CompletedProcess, dict]:
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "audit_data_forgery_signals.py"),
            "--project-root",
            str(project),
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    payload = json.loads(completed.stdout) if completed.stdout.strip() else {}
    return completed, payload


def test_audit_flags_price_mapping_time_and_export_patterns(tmp_path):
    write_csv(
        tmp_path / "input" / "products.csv",
        ["sku_id", "list_price", "price_floor"],
        [{"sku_id": "P1", "list_price": "100", "price_floor": "80"}],
    )
    mapping = []
    for index in range(20):
        ratio = 0.94 + index * 0.007
        mapping.append(
            {
                "offer_id": f"O{index}",
                "channel": "C1",
                "sku_id": "P1",
                "selling_price": f"{100 * ratio:.2f}",
            }
        )
    write_csv(
        tmp_path / "input" / "mapping.csv",
        list(mapping[0]),
        mapping,
    )

    orders = []
    start = datetime.fromisoformat("2026-10-01T08:00:00+08:00")
    for index in range(600):
        paid = (
            start.replace(hour=23, minute=index % 60)
            if index < 60
            else start + timedelta(hours=index % 15, minutes=index % 60)
        )
        delay = 300 if index < 30 else 901 + index
        exported = paid + timedelta(seconds=delay)
        base_amount = "90.00" if index < 570 else "91.33"
        orders.append(
            {
                "order_line_id": f"L{index:04d}",
                "order_id": f"ORD-{index:04d}",
                "exported_at": exported.isoformat(),
                "export_batch": (
                    f"EXP-{exported:%Y%m%d}-01"
                    if index >= 30
                    else "EXP-20260930-01"
                ),
                "channel": "C1",
                "sku_id": "P1",
                "paid_at": paid.isoformat(),
                "quantity": "1",
                "paid_amount": base_amount,
                "order_status": "已完成",
            }
        )
    write_csv(
        tmp_path / "input" / "orders.csv",
        list(orders[0]),
        orders,
    )

    completed, payload = run_audit(tmp_path)

    assert completed.returncode == 1
    assert {
        "FORGE-PRICE-BAND",
        "FORGE-MAPPING-CONTINUUM",
        "FORGE-OVERNIGHT-GAP",
        "FORGE-EXPORT-DELAY",
        "FORGE-BATCH-DATE",
    } <= {finding["id"] for finding in payload["findings"]}


def test_audit_flags_status_cohort_refund_and_inventory_patterns(tmp_path):
    orders = []
    paid = datetime.fromisoformat("2026-10-01T10:00:00+08:00")
    for index in range(50):
        first_export = paid + timedelta(hours=index)
        second_export = first_export + timedelta(days=2)
        orders.extend(
            [
                {
                    "order_line_id": f"L{index}",
                    "order_id": f"ORD-{index}",
                    "exported_at": first_export.isoformat(),
                    "export_batch": f"EXP-{first_export:%Y%m%d}-01",
                    "channel": "C1",
                    "sku_id": "P1",
                    "paid_at": paid.isoformat(),
                    "quantity": "1",
                    "paid_amount": "90.00",
                    "order_status": "配送中",
                },
                {
                    "order_line_id": f"L{index}",
                    "order_id": f"ORD-{index}",
                    "exported_at": second_export.isoformat(),
                    "export_batch": f"EXP-{second_export:%Y%m%d}-01",
                    "channel": "C1",
                    "sku_id": "P1",
                    "paid_at": paid.isoformat(),
                    "quantity": "1",
                    "paid_amount": "90.00",
                    "order_status": "已完成",
                },
            ]
        )
    write_csv(
        tmp_path / "input" / "orders.csv",
        list(orders[0]),
        orders,
    )

    refunds = []
    for index in range(50):
        completed_at = paid + timedelta(days=index % 19)
        refunds.append(
            {
                "refund_id": f"R{index}",
                "order_line_id": f"L{index}",
                "completed_at": completed_at.isoformat(),
                "refund_units": "1",
                "refund_amount": "90.00",
                "reason": "包装破损",
            }
        )
    write_csv(
        tmp_path / "input" / "refunds.csv",
        list(refunds[0]),
        refunds,
    )

    subscriptions = []
    for index in range(30):
        subscriptions.append(
            {
                "cohort_id": f"S{index}",
                "first_order_date": paid.isoformat(),
                "channel": "C1",
                "sku_id": "P1",
                "first_orders": "12" if index < 10 else str(3 + index),
                "observed_days": "90",
                "record_status": "final",
            }
        )
    write_csv(
        tmp_path / "input" / "subscriptions.csv",
        list(subscriptions[0]),
        subscriptions,
    )

    inventory = []
    for index in range(20):
        production = datetime.fromisoformat("2026-01-01").date()
        shelf_life = 365 if index % 2 else 540
        inventory.append(
            {
                "batch_id": f"B{index}",
                "sku_id": f"P{index}",
                "production_date": production.isoformat(),
                "expiry_date": (
                    production + timedelta(days=shelf_life)
                ).isoformat(),
            }
        )
    write_csv(
        tmp_path / "input" / "inventory.csv",
        list(inventory[0]),
        inventory,
    )

    completed, payload = run_audit(tmp_path)

    assert completed.returncode == 1
    assert {
        "FORGE-STATUS-PATTERN",
        "FORGE-COHORT-SPIKE",
        "FORGE-REFUND-WINDOW",
        "FORGE-SHELF-CARDINALITY",
    } <= {finding["id"] for finding in payload["findings"]}


def test_audit_accepts_small_plain_dataset(tmp_path):
    write_csv(
        tmp_path / "input" / "orders.csv",
        ["order_line_id", "paid_at", "order_status"],
        [
            {
                "order_line_id": "L1",
                "paid_at": "2026-10-01T10:00:00+08:00",
                "order_status": "已完成",
            }
        ],
    )

    completed, payload = run_audit(tmp_path)

    assert completed.returncode == 0
    assert payload["findings"] == []
