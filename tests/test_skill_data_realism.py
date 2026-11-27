import csv
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path


SKILL_AUDIT = (
    Path("/Users/azm/.codex/skills/rubrics-growth-exam/scripts/"
         "audit_data_realism.py")
)


def write_csv(path: Path, headers: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def test_skill_audit_detects_order_payment_and_amount_precision(tmp_path):
    start = datetime.fromisoformat("2026-09-01T20:00:00+08:00")
    orders = []
    channels = ("DTC", "TMALL", "JD", "DOUYIN")
    for index in range(400):
        quantity = 3 if index == 1 else 1
        amount = "100.00" if index == 1 else "90.00"
        orders.append(
            {
                "order_line_id": f"L{index:04d}",
                "order_id": f"O{index:04d}",
                "channel": channels[index % 4],
                "paid_at": (
                    start + timedelta(minutes=index % 60)
                ).isoformat(),
                "quantity": str(quantity),
                "paid_amount": amount,
                "order_status": "已完成",
            }
        )
    conflict = dict(orders[2])
    conflict["order_line_id"] = "L-CONFLICT"
    conflict["paid_at"] = (
        start - timedelta(minutes=30)
    ).isoformat()
    orders.append(conflict)
    write_csv(tmp_path / "input" / "orders.csv", list(orders[0]), orders)

    completed = subprocess.run(
        [
            sys.executable,
            str(SKILL_AUDIT),
            "--project-root",
            str(tmp_path),
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 1
    signals = {
        finding["signal"]
        for finding in json.loads(completed.stdout)["findings"]
    }
    assert "同一订单支付时间不一致" in signals
    assert "金额无法按整数分和购买件数整除" in signals
    assert "渠道成交小时曲线过于相似" in signals


def test_skill_audit_detects_impossible_refund_bounds(tmp_path):
    write_csv(
        tmp_path / "input" / "orders.csv",
        [
            "order_line_id",
            "order_id",
            "paid_at",
            "exported_at",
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
                "quantity": "2",
                "paid_amount": "100.00",
                "order_status": "已完成",
            }
        ],
    )
    write_csv(
        tmp_path / "input" / "refunds.csv",
        [
            "refund_id",
            "order_line_id",
            "completed_at",
            "refund_units",
            "refund_amount",
        ],
        [
            {
                "refund_id": "R1",
                "order_line_id": "L1",
                "completed_at": "2026-09-01T09:00:00+08:00",
                "refund_units": "3",
                "refund_amount": "150.00",
            }
        ],
    )

    completed = subprocess.run(
        [
            sys.executable,
            str(SKILL_AUDIT),
            "--project-root",
            str(tmp_path),
        ],
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 1
    signals = {
        finding["signal"]
        for finding in json.loads(completed.stdout)["findings"]
    }
    assert "退款时间早于支付时间" in signals
    assert "退款金额超过订单实付" in signals
    assert "退款件数超过购买件数" in signals
