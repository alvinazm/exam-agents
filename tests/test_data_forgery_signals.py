import csv
import json
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def write_csv(path, headers, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def run_audit(project):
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
    return completed, json.loads(completed.stdout)


def suspicious_fixture(project):
    input_dir = project / "input"
    write_csv(
        input_dir / "products.csv",
        ["sku_id", "list_price", "price_floor"],
        [
            {"sku_id": "S1", "list_price": "100.00", "price_floor": "85.00"},
            {"sku_id": "S2", "list_price": "80.00", "price_floor": "68.00"},
        ],
    )
    write_csv(
        input_dir / "mapping.csv",
        ["channel", "sku_id", "selling_price"],
        [
            {
                "channel": "DTC",
                "sku_id": "S1",
                "selling_price": f"{94 + index * 0.7:.2f}",
            }
            for index in range(24)
        ],
    )
    start = date(2026, 9, 1)
    orders = []
    for index in range(520):
        paid = datetime.combine(
            start + timedelta(days=index % 20),
            time(23, index % 60),
        )
        exported = paid + timedelta(seconds=300 if index < 30 else 7200)
        batch_date = exported.date() + timedelta(days=3)
        orders.append(
            {
                "order_line_id": f"L{index:03d}",
                "order_id": f"O{index:03d}",
                "paid_at": paid.isoformat(),
                "exported_at": exported.isoformat(),
                "export_batch": f"EXP-{batch_date:%Y%m%d}-01",
                "sku_id": "S1",
                "quantity": "1",
                "paid_amount": "85.00",
                "order_status": "配送中",
            }
        )
    for index in range(40):
        original = dict(orders[index])
        duplicate = dict(original)
        duplicate["exported_at"] = (
            datetime.fromisoformat(original["exported_at"]) + timedelta(days=2)
        ).isoformat()
        duplicate["order_status"] = "已完成"
        orders.append(duplicate)
    write_csv(input_dir / "orders.csv", list(orders[0]), orders)

    write_csv(
        input_dir / "subscriptions.csv",
        ["cohort_id", "first_orders"],
        [
            {"cohort_id": f"C{index}", "first_orders": 12 if index < 20 else index + 13}
            for index in range(40)
        ],
    )
    write_csv(
        input_dir / "inventory.csv",
        ["batch_id", "sku_id", "production_date", "expiry_date"],
        [
            {
                "batch_id": f"B{index}",
                "sku_id": f"S{index % 2 + 1}",
                "production_date": "2026-01-01",
                "expiry_date": (
                    "2027-01-01" if index % 2 == 0 else "2027-06-25"
                ),
            }
            for index in range(20)
        ],
    )
    write_csv(
        input_dir / "refunds.csv",
        ["refund_id", "order_line_id", "completed_at"],
        [
            {
                "refund_id": f"R{index}",
                "order_line_id": f"L{index:03d}",
                "completed_at": (
                    datetime.fromisoformat(orders[index]["paid_at"])
                    + timedelta(days=index % 19)
                ).isoformat(),
            }
            for index in range(60)
        ],
    )


def test_audit_detects_mechanical_price_time_and_export_patterns(tmp_path):
    suspicious_fixture(tmp_path)

    completed, payload = run_audit(tmp_path)

    assert completed.returncode == 1
    signals = {finding["id"] for finding in payload["findings"]}
    assert {
        "FORGE-PRICE-BAND",
        "FORGE-MAPPING-CONTINUUM",
        "FORGE-OVERNIGHT-GAP",
        "FORGE-EXPORT-DELAY",
        "FORGE-BATCH-DATE",
        "FORGE-STATUS-PATTERN",
        "FORGE-REFUND-WINDOW",
        "FORGE-COHORT-SPIKE",
        "FORGE-SHELF-CARDINALITY",
    } <= signals


def test_audit_accepts_varied_business_patterns(tmp_path):
    input_dir = tmp_path / "input"
    write_csv(
        input_dir / "products.csv",
        ["sku_id", "list_price", "price_floor"],
        [{"sku_id": "S1", "list_price": "100.00", "price_floor": "85.00"}],
    )
    write_csv(
        input_dir / "mapping.csv",
        ["channel", "sku_id", "selling_price"],
        [
            {"channel": "DTC", "sku_id": "S1", "selling_price": price}
            for price in ["92.00", "92.00", "96.00", "96.00", "99.00", "99.00"]
        ],
    )
    start = date(2026, 9, 1)
    orders = []
    for index in range(60):
        paid = datetime.combine(
            start + timedelta(days=index % 20),
            time(index % 24, index % 60),
        )
        lag = [1, 2, 5, 9, 14, 25, 300][index % 7]
        exported = paid + timedelta(minutes=lag)
        orders.append(
            {
                "order_line_id": f"L{index:03d}",
                "order_id": f"O{index:03d}",
                "paid_at": paid.isoformat(),
                "exported_at": exported.isoformat(),
                "export_batch": f"EXP-{exported:%Y%m%d}-{index % 7 + 1:02d}",
                "sku_id": "S1",
                "quantity": "1",
                "paid_amount": ["92.00", "96.00", "100.00", "85.00"][index % 4],
                "order_status": "已完成",
            }
        )
    write_csv(input_dir / "orders.csv", list(orders[0]), orders)
    write_csv(
        input_dir / "subscriptions.csv",
        ["cohort_id", "first_orders"],
        [
            {"cohort_id": f"C{index}", "first_orders": 7 + index}
            for index in range(20)
        ],
    )
    write_csv(
        input_dir / "inventory.csv",
        ["batch_id", "sku_id", "production_date", "expiry_date"],
        [
            {
                "batch_id": f"B{index}",
                "sku_id": f"S{index % 3 + 1}",
                "production_date": "2026-01-01",
                "expiry_date": f"{2026 + index % 2}-{index % 12 + 1:02d}-15",
            }
            for index in range(20)
        ],
    )
    write_csv(
        input_dir / "refunds.csv",
        ["refund_id", "order_line_id", "completed_at"],
        [
            {
                "refund_id": f"R{index}",
                "order_line_id": f"L{index}",
                "completed_at": (
                    datetime.fromisoformat(orders[index]["paid_at"])
                    + timedelta(days=3 + index * 2)
                ).isoformat(),
            }
            for index in range(10)
        ],
    )

    completed, payload = run_audit(tmp_path)

    assert completed.returncode == 0
    assert payload["findings"] == []


def test_audit_detects_order_structure_and_inventory_contract_signals(
    tmp_path,
):
    input_dir = tmp_path / "input"
    write_csv(
        input_dir / "products.csv",
        [
            "sku_id",
            "list_price",
            "price_floor",
            "lifecycle_stage",
            "regulatory_status",
        ],
        [
            {
                "sku_id": "S1",
                "list_price": "100.00",
                "price_floor": "85.00",
                "lifecycle_stage": "在售",
                "regulatory_status": "已备案",
            },
            {
                "sku_id": "S2",
                "list_price": "90.00",
                "price_floor": "75.00",
                "lifecycle_stage": "待上市",
                "regulatory_status": "待批准",
            },
        ],
    )
    mapping_rows = [
        {
            "channel": "C1",
            "sku_id": "S1",
            "channel_status": "在售",
            "selling_price": f"{92 + index * 0.2:.2f}",
        }
        for index in range(20)
    ]
    mapping_rows.append(
        {
            "channel": "DTC",
            "sku_id": "S2",
            "channel_status": "待审批",
            "selling_price": "85.00",
        }
    )
    write_csv(
        input_dir / "mapping.csv",
        list(mapping_rows[0]),
        mapping_rows,
    )

    orders = []
    start = datetime.fromisoformat("2026-09-01T23:00:00+08:00")
    quantities = [1, 2, 3, 4, 5, 6, 8, 12]
    for index in range(600):
        channel = ["DTC", "TMALL", "JD", "DOUYIN"][index % 4]
        quantity = quantities[index % len(quantities)]
        amount = "90.00" if index != 2 else "100.00"
        orders.append(
            {
                "order_line_id": f"L{index:04d}",
                "order_id": f"O{index:04d}",
                "paid_at": (
                    start + timedelta(minutes=index % 60)
                ).isoformat(),
                "exported_at": (
                    start + timedelta(minutes=index % 60, hours=2)
                ).isoformat(),
                "export_batch": "EXP-20260901-01",
                "channel": channel,
                "sku_id": "S1",
                "quantity": str(quantity),
                "paid_amount": amount,
                "order_status": "配送中",
            }
        )
    for index in range(120):
        duplicate = dict(orders[index])
        duplicate["exported_at"] = (
            datetime.fromisoformat(duplicate["exported_at"])
            + timedelta(days=2)
        ).isoformat()
        duplicate["order_status"] = "已完成"
        orders.append(duplicate)
    conflict = dict(orders[1])
    conflict["order_line_id"] = "L-CONFLICT"
    conflict["paid_at"] = "2026-09-01T22:00:00+08:00"
    orders.append(conflict)
    write_csv(input_dir / "orders.csv", list(orders[0]), orders)

    write_csv(
        input_dir / "inventory.csv",
        [
            "batch_id",
            "sku_id",
            "quantity",
            "production_date",
            "expiry_date",
            "quality_status",
        ],
        [
            {
                "batch_id": "B1",
                "sku_id": "S2",
                "quantity": "50",
                "production_date": "2026-01-01",
                "expiry_date": "2027-01-01",
                "quality_status": "可用",
            }
        ],
    )

    completed, payload = run_audit(tmp_path)

    assert completed.returncode == 1
    assert {
        "FORGE-ORDER-PAYMENT-TIME",
        "FORGE-AMOUNT-PRECISION",
        "FORGE-HOUR-PROFILE",
        "FORGE-DUPLICATE-CARDINALITY",
        "FORGE-QUANTITY-GAPS",
        "FORGE-PRELAUNCH-INVENTORY",
        "FORGE-RESTRICTED-PRICE",
    } <= {finding["id"] for finding in payload["findings"]}


def test_audit_detects_impossible_refund_relationships(tmp_path):
    input_dir = tmp_path / "input"
    write_csv(
        input_dir / "orders.csv",
        [
            "order_line_id",
            "order_id",
            "paid_at",
            "exported_at",
            "export_batch",
            "sku_id",
            "quantity",
            "paid_amount",
            "order_status",
        ],
        [
            {
                "order_line_id": "L1",
                "order_id": "O1",
                "paid_at": "2026-09-01T10:00:00+08:00",
                "exported_at": "2026-09-01T11:00:00+08:00",
                "export_batch": "EXP-20260901-01",
                "sku_id": "S1",
                "quantity": "2",
                "paid_amount": "100.00",
                "order_status": "已完成",
            }
        ],
    )
    write_csv(
        input_dir / "refunds.csv",
        [
            "refund_id",
            "order_line_id",
            "completed_at",
            "refund_units",
            "refund_amount",
            "reason",
        ],
        [
            {
                "refund_id": "R1",
                "order_line_id": "L1",
                "completed_at": "2026-09-01T09:00:00+08:00",
                "refund_units": "3",
                "refund_amount": "150.00",
                "reason": "包装破损",
            }
        ],
    )

    completed, payload = run_audit(tmp_path)

    assert completed.returncode == 1
    assert {
        "FORGE-REFUND-BEFORE-PAYMENT",
        "FORGE-REFUND-EXCEEDS-ORDER",
        "FORGE-REFUND-UNITS-EXCEED",
    } <= {finding["id"] for finding in payload["findings"]}
