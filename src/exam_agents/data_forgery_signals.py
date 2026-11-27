import csv
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _inventory(project: Path):
    for path in sorted((project / "input").rglob("*.csv")):
        headers, rows = _read_csv(path)
        yield path, set(headers), rows


def _find_table(tables, required: set[str]):
    for path, headers, rows in tables:
        if required <= headers:
            return path, rows
    return None, []


def _finding(
    signal_id: str,
    severity: str,
    path: Path,
    field: str,
    evidence: str,
    action: str,
) -> dict:
    return {
        "id": signal_id,
        "severity": severity,
        "classification": "material_defect",
        "file": str(path),
        "field": field,
        "evidence": evidence,
        "required_action": action,
    }


def audit_data_forgery_signals(project_root: Path) -> dict:
    project = project_root.resolve()
    tables = list(_inventory(project))
    findings: list[dict] = []
    metrics: dict[str, object] = {}

    product_path, products = _find_table(
        tables,
        {"sku_id", "list_price", "price_floor"},
    )
    order_path, orders = _find_table(
        tables,
        {
            "order_line_id",
            "order_id",
            "paid_at",
            "exported_at",
            "export_batch",
            "sku_id",
            "quantity",
            "paid_amount",
            "order_status",
        },
    )
    mapping_path, mapping = _find_table(
        tables,
        {"sku_id", "selling_price"},
    )
    refund_path, refunds = _find_table(
        tables,
        {"order_line_id", "completed_at"},
    )
    subscription_path, subscriptions = _find_table(
        tables,
        {"first_orders"},
    )
    inventory_path, inventory = _find_table(
        tables,
        {"sku_id", "production_date", "expiry_date"},
    )

    if products and orders:
        list_prices = {
            row["sku_id"]: float(row["list_price"])
            for row in products
        }
        floor_prices = {
            row["sku_id"]: float(row["price_floor"])
            for row in products
        }
        band_counts = Counter()
        comparable = 0
        for row in orders:
            sku_id = row["sku_id"]
            if sku_id not in list_prices:
                continue
            quantity = int(row["quantity"])
            if quantity <= 0:
                continue
            unit_price = float(row["paid_amount"]) / quantity
            list_price = list_prices[sku_id]
            floor_price = floor_prices[sku_id]
            references = (
                1.00,
                0.98,
                0.95,
                0.90,
                0.88,
            )
            candidates = [
                list_price * ratio
                for ratio in references
            ] + [max(list_price * 0.85, floor_price)]
            nearest = min(
                range(len(candidates)),
                key=lambda index: abs(unit_price - candidates[index]),
            )
            comparable += 1
            if abs(unit_price - candidates[nearest]) <= 0.15:
                band_counts[nearest] += 1
        if comparable >= 200:
            banded = sum(band_counts.values())
            banded_ratio = banded / comparable
            dominant_ratio = (
                band_counts.most_common(1)[0][1] / comparable
                if band_counts
                else 0
            )
            metrics["price_banded_ratio"] = round(banded_ratio, 4)
            metrics["price_dominant_band_ratio"] = round(dominant_ratio, 4)
            if banded_ratio >= 0.95 and dominant_ratio >= 0.25:
                findings.append(
                    _finding(
                        "FORGE-PRICE-BAND",
                        "high",
                        order_path,
                        "paid_amount/quantity",
                        (
                            f"{banded}/{comparable} 行成交单价落在六个固定参考档"
                            f" ±0.15 元内，占比 {banded_ratio:.1%}；"
                            f"最大单档占 {dominant_ratio:.1%}"
                        ),
                        "增加真实券、会员、满减、组合价和偶发人工改价形成的价格层级，避免成交价几乎全部由固定档位生成。",
                    )
                )

    if products and mapping:
        list_prices = {
            row["sku_id"]: float(row["list_price"])
            for row in products
        }
        ratios = []
        above_list = 0
        for row in mapping:
            if row["sku_id"] not in list_prices:
                continue
            if row["selling_price"].strip().upper() == "NA":
                continue
            ratio = (
                float(row["selling_price"])
                / list_prices[row["sku_id"]]
            )
            ratios.append(round(ratio, 6))
            above_list += ratio > 1
        if len(ratios) >= 20:
            unique_ratio = len(set(ratios)) / len(ratios)
            above_ratio = above_list / len(ratios)
            metrics["mapping_unique_ratio"] = round(unique_ratio, 4)
            metrics["mapping_above_list_ratio"] = round(above_ratio, 4)
            if (
                unique_ratio >= 0.90
                and min(ratios) < 0.96
                and max(ratios) > 1.0
                and above_ratio >= 0.20
            ):
                findings.append(
                    _finding(
                        "FORGE-MAPPING-CONTINUUM",
                        "medium",
                        mapping_path,
                        "selling_price/list_price",
                        (
                            f"{len(ratios)} 个商品渠道报价形成 "
                            f"{len(set(ratios))} 个不同比值，范围 "
                            f"{min(ratios):.4f}–{max(ratios):.4f}，"
                            f"其中 {above_list} 个高于标价"
                        ),
                        "按渠道合同价、会员价、活动价和包装规格形成少量可解释报价层级，并核实高于标价的业务依据。",
                    )
                )

    if mapping:
        unavailable_status_tokens = ("待", "限制", "未收录", "下架", "封存")
        restricted_prices = []
        for row in mapping:
            status = row.get("channel_status", "")
            price = row.get("selling_price", "").strip()
            if (
                status
                and any(token in status for token in unavailable_status_tokens)
                and price
                and price.upper() != "NA"
            ):
                restricted_prices.append(
                    f"{row.get('channel', '')}/{row.get('sku_id', '')}={price}"
                )
        if restricted_prices:
            findings.append(
                _finding(
                    "FORGE-RESTRICTED-PRICE",
                    "medium",
                    mapping_path,
                    "channel_status/selling_price",
                    (
                        f"{len(restricted_prices)} 个不可售组合仍带 numeric 报价，"
                        f"示例: {', '.join(restricted_prices[:3])}"
                    ),
                    "不可售、待审批、合同限制和未收录组合的 selling_price 应填 NA，并保留价格底线作准入判断。",
                )
            )

    if orders:
        paid_at_by_order = defaultdict(set)
        amount_precision_errors = []
        quantity_values = Counter()
        for row in orders:
            paid_at = row.get("paid_at", "")
            order_id = row.get("order_id", "")
            if paid_at and order_id:
                paid_at_by_order[order_id].add(paid_at)
            try:
                quantity = int(row["quantity"])
                amount_cents = round(float(row["paid_amount"]) * 100)
            except (KeyError, ValueError):
                continue
            quantity_values[quantity] += 1
            if quantity > 0 and amount_cents % quantity:
                amount_precision_errors.append(row["order_line_id"])

        conflicting_orders = [
            order_id
            for order_id, values in paid_at_by_order.items()
            if len(values) > 1
        ]
        if conflicting_orders:
            findings.append(
                _finding(
                    "FORGE-ORDER-PAYMENT-TIME",
                    "high",
                    order_path,
                    "order_id/paid_at",
                    (
                        f"{len(conflicting_orders)} 个订单的多个明细行支付时间不一致，"
                        f"示例: {', '.join(conflicting_orders[:3])}"
                    ),
                    "支付时间属于订单级事实；同一订单的所有明细行必须共享 paid_at。",
                )
            )
        if amount_precision_errors:
            findings.append(
                _finding(
                    "FORGE-AMOUNT-PRECISION",
                    "high",
                    order_path,
                    "paid_amount/quantity",
                    (
                        f"{len(amount_precision_errors)} 行金额无法按整数分和购买件数整除，"
                        f"示例: {', '.join(amount_precision_errors[:3])}"
                    ),
                    "先形成整数分单价，再乘购买件数生成金额，避免金额倒推出无限小数单价。",
                )
            )

        if len(quantity_values) >= 5:
            max_common_quantity = min(12, max(quantity_values))
            missing_quantities = [
                quantity
                for quantity in range(1, max_common_quantity + 1)
                if quantity not in quantity_values
            ]
            metrics["quantity_values"] = sorted(quantity_values)
            if missing_quantities:
                findings.append(
                    _finding(
                        "FORGE-QUANTITY-GAPS",
                        "low",
                        order_path,
                        "quantity",
                        (
                            f"购买件数覆盖 {len(quantity_values)} 个档位，"
                            f"1 至 {max_common_quantity} 件中缺少 "
                            f"{', '.join(map(str, missing_quantities))}"
                        ),
                        "核对是否因生成档位表漏掉常见购买件数；真实订单可以有自然空档，因此该项只作人工复核。",
                    )
                )

        grouped_versions = defaultdict(list)
        for row in orders:
            grouped_versions[row["order_line_id"]].append(row)
        duplicate_group_sizes = Counter(
            len(versions)
            for versions in grouped_versions.values()
            if len(versions) > 1
        )
        metrics["duplicate_group_sizes"] = dict(duplicate_group_sizes)
        if (
            sum(duplicate_group_sizes.values()) >= 100
            and len(duplicate_group_sizes) < 3
        ):
            findings.append(
                _finding(
                    "FORGE-DUPLICATE-CARDINALITY",
                    "medium",
                    order_path,
                    "order_line_id",
                    (
                        f"{sum(duplicate_group_sizes.values())} 个重复导出组只使用 "
                        f"{len(duplicate_group_sizes)} 种版本数: "
                        f"{', '.join(map(str, sorted(duplicate_group_sizes)))}"
                    ),
                    "重复导出版本数应随实际导出批次变化，至少覆盖三种组大小并避免机械封顶。",
                )
            )

        paid_times = []
        paid_hour_by_channel = defaultdict(Counter)
        for row in orders:
            try:
                paid_time = datetime.fromisoformat(row["paid_at"])
                paid_times.append(paid_time)
                if row.get("channel"):
                    paid_hour_by_channel[row["channel"]][paid_time.hour] += 1
            except (KeyError, ValueError):
                pass
        if len(paid_times) >= 500:
            hour_counts = Counter(item.hour for item in paid_times)
            overnight = sum(hour_counts[hour] for hour in range(8))
            peak_hour, peak_count = hour_counts.most_common(1)[0]
            metrics["overnight_order_count"] = overnight
            metrics["payment_peak_hour"] = peak_hour
            if overnight == 0 and peak_hour == 23 and peak_count >= len(paid_times) * 0.05:
                findings.append(
                    _finding(
                        "FORGE-OVERNIGHT-GAP",
                        "high",
                        order_path,
                        "paid_at",
                        (
                            f"{len(paid_times)} 行支付时间在 00:00–07:59 为 0 单，"
                            f"23 点 {peak_count} 单并成为全天峰值"
                        ),
                        "覆盖完整的 24 小时成交分布，保留凌晨低量而非直接归零，并检查各渠道营业时段是否被人为截断。",
                    )
                )

        channel_profiles = {}
        for channel, counts in paid_hour_by_channel.items():
            total = sum(counts.values())
            if total >= 50:
                channel_profiles[channel] = [
                    counts[hour] / total
                    for hour in range(24)
                ]
        if len(channel_profiles) >= 4:
            correlations = []
            channels = list(channel_profiles)
            for left_index, left_channel in enumerate(channels):
                for right_channel in channels[left_index + 1:]:
                    left = channel_profiles[left_channel]
                    right = channel_profiles[right_channel]
                    left_mean = sum(left) / len(left)
                    right_mean = sum(right) / len(right)
                    covariance = sum(
                        (a - left_mean) * (b - right_mean)
                        for a, b in zip(left, right)
                    )
                    left_variance = sum(
                        (value - left_mean) ** 2
                        for value in left
                    )
                    right_variance = sum(
                        (value - right_mean) ** 2
                        for value in right
                    )
                    if left_variance and right_variance:
                        correlations.append(
                            covariance
                            / math.sqrt(left_variance * right_variance)
                        )
            if correlations:
                max_correlation = max(correlations)
                metrics["channel_hour_correlation"] = round(
                    max_correlation,
                    4,
                )
                if max_correlation >= 0.88:
                    findings.append(
                        _finding(
                            "FORGE-HOUR-PROFILE",
                            "medium",
                            order_path,
                            "channel/paid_at",
                            (
                                f"四个及以上渠道的 24 小时成交曲线最大相关系数为 "
                                f"{max_correlation:.3f}"
                            ),
                            "按渠道用户习惯分别设置成交时段和营销节奏，避免所有渠道共用一条小时曲线。",
                        )
                    )

        delays = []
        for row in orders:
            try:
                delays.append(
                    int(
                        (
                            datetime.fromisoformat(row["exported_at"])
                            - datetime.fromisoformat(row["paid_at"])
                        ).total_seconds()
                    )
                )
            except (KeyError, ValueError):
                pass
        if len(delays) >= 200:
            delay_counts = Counter(delays)
            dominant_delay, delay_count = delay_counts.most_common(1)[0]
            metrics["dominant_export_delay_seconds"] = dominant_delay
            metrics["dominant_export_delay_ratio"] = round(
                delay_count / len(delays),
                4,
            )
            if delay_count >= max(20, len(delays) * 0.05):
                findings.append(
                    _finding(
                        "FORGE-EXPORT-DELAY",
                        "high",
                        order_path,
                        "exported_at-paid_at",
                        (
                            f"{delay_count}/{len(delays)} 行的导出与支付时间差"
                            f"恰好为 {dominant_delay} 秒"
                        ),
                        "按实际订单处理、结算和导出批次形成有波动的导出延迟，避免固定秒数兜底。",
                    )
                )

        batch_mismatches = []
        for row in orders:
            match = re.search(r"(20\d{6})", row.get("export_batch", ""))
            if not match:
                continue
            try:
                batch_date = datetime.strptime(
                    match.group(1),
                    "%Y%m%d",
                ).date()
                export_date = datetime.fromisoformat(
                    row["exported_at"]
                ).date()
            except (KeyError, ValueError):
                continue
            if batch_date != export_date:
                batch_mismatches.append(
                    (batch_date - export_date).days
                )
        if len(batch_mismatches) >= 20 and (
            len(batch_mismatches) / len(orders) >= 0.03
        ):
            findings.append(
                _finding(
                    "FORGE-BATCH-DATE",
                    "medium",
                    order_path,
                    "export_batch/exported_at",
                    (
                        f"{len(batch_mismatches)} 行的批次日期与导出行日期不一致，"
                        f"差值范围 {min(batch_mismatches)}–{max(batch_mismatches)} 天"
                    ),
                    "统一批次编码语义：要么批次号直接使用导出日期，要么改为不携带日期的批次序号并补充独立导出日期字段。",
                )
            )

        grouped = defaultdict(list)
        for row in orders:
            grouped[row["order_line_id"]].append(row)
        transitions = Counter()
        for versions in grouped.values():
            if len(versions) <= 1:
                continue
            versions = sorted(
                versions,
                key=lambda row: row["exported_at"],
            )
            statuses = tuple(row["order_status"] for row in versions)
            if len(set(statuses)) > 1:
                transitions[statuses] += 1
        changed_groups = sum(transitions.values())
        if changed_groups >= 30:
            dominant_pattern, pattern_count = transitions.most_common(1)[0]
            pattern_ratio = pattern_count / changed_groups
            metrics["status_transition_pattern_ratio"] = round(
                pattern_ratio,
                4,
            )
            if pattern_ratio >= 0.95:
                findings.append(
                    _finding(
                        "FORGE-STATUS-PATTERN",
                        "medium",
                        order_path,
                        "order_status",
                        (
                            f"{changed_groups} 个重复导出版本发生状态变化，"
                            f"{pattern_count} 个均为 {' → '.join(dominant_pattern)}"
                        ),
                        "增加待履约、拆单、取消、退货中等可解释状态路径，并让不同订单按实际履约过程流转。",
                    )
                )

    if refunds and orders:
        latest = {}
        for row in orders:
            previous = latest.get(row["order_line_id"])
            if previous is None or row["exported_at"] > previous["exported_at"]:
                latest[row["order_line_id"]] = row
        intervals = []
        for row in refunds:
            order = latest.get(row["order_line_id"])
            if not order:
                continue
            try:
                intervals.append(
                    (
                        datetime.fromisoformat(row["completed_at"])
                        - datetime.fromisoformat(order["paid_at"])
                    ).days
                )
            except ValueError:
                pass
        if len(intervals) >= 50:
            metrics["refund_interval_max_days"] = max(intervals)
            if min(intervals) >= 0 and max(intervals) <= 21:
                findings.append(
                    _finding(
                        "FORGE-REFUND-WINDOW",
                        "low",
                        refund_path,
                        "completed_at-paid_at",
                        (
                            f"{len(intervals)} 条退款全部落在支付后 "
                            f"{min(intervals)}–{max(intervals)} 天"
                        ),
                        "核对售后政策；若无硬性上限，补充较晚退款、客服协商和物流尾案，避免统一截断。",
                    )
                )

        refund_before_payment = []
        refund_exceeds_order = []
        refund_units_exceed = []
        for row in refunds:
            order = latest.get(row["order_line_id"])
            if not order:
                continue
            try:
                if datetime.fromisoformat(row["completed_at"]) < datetime.fromisoformat(
                    order["paid_at"]
                ):
                    refund_before_payment.append(row["refund_id"])
                if float(row["refund_amount"]) > float(order["paid_amount"]) + 0.005:
                    refund_exceeds_order.append(row["refund_id"])
                if int(row["refund_units"]) > int(order["quantity"]):
                    refund_units_exceed.append(row["refund_id"])
            except (KeyError, ValueError):
                continue

        if refund_before_payment:
            findings.append(
                _finding(
                    "FORGE-REFUND-BEFORE-PAYMENT",
                    "high",
                    refund_path,
                    "completed_at/paid_at",
                    (
                        f"{len(refund_before_payment)} 条退款早于原订单支付，"
                        f"示例: {', '.join(refund_before_payment[:3])}"
                    ),
                    "后续事件不能早于其前置事件；修正退款时间或原订单支付时间。",
                )
            )
        if refund_exceeds_order:
            findings.append(
                _finding(
                    "FORGE-REFUND-EXCEEDS-ORDER",
                    "high",
                    refund_path,
                    "refund_amount/paid_amount",
                    (
                        f"{len(refund_exceeds_order)} 条退款金额超过原订单实付，"
                        f"示例: {', '.join(refund_exceeds_order[:3])}"
                    ),
                    "退款金额不得超过对应订单实际支付金额，除非有单独的赔偿预算和明确规则。",
                )
            )
        if refund_units_exceed:
            findings.append(
                _finding(
                    "FORGE-REFUND-UNITS-EXCEED",
                    "high",
                    refund_path,
                    "refund_units/quantity",
                    (
                        f"{len(refund_units_exceed)} 条退款件数超过原购买件数，"
                        f"示例: {', '.join(refund_units_exceed[:3])}"
                    ),
                    "退款件数不得超过原购买件数；修正退款数量或订单数量。",
                )
            )

    if subscriptions:
        counts = Counter(
            int(row["first_orders"])
            for row in subscriptions
            if row.get("first_orders", "").isdigit()
        )
        if len(subscriptions) >= 30 and counts:
            common_value, common_count = counts.most_common(1)[0]
            common_ratio = common_count / len(subscriptions)
            metrics["cohort_first_order_mode"] = common_value
            metrics["cohort_first_order_mode_ratio"] = round(
                common_ratio,
                4,
            )
            if common_ratio >= 0.25 and common_count >= 8:
                findings.append(
                    _finding(
                        "FORGE-COHORT-SPIKE",
                        "medium",
                        subscription_path,
                        "first_orders",
                        (
                            f"{common_count}/{len(subscriptions)} 个 cohort 的首单数"
                            f"恰好为 {common_value}，占比 {common_ratio:.1%}"
                        ),
                        "按活动曝光、历史需求和小样本波动生成 cohort 规模，避免统一下限截断形成重复尖峰。",
                    )
                )

    if inventory:
        shelf_lives = []
        for row in inventory:
            try:
                shelf_lives.append(
                    (
                        datetime.fromisoformat(row["expiry_date"]).date()
                        - datetime.fromisoformat(row["production_date"]).date()
                    ).days
                )
            except ValueError:
                pass
        distinct_lives = set(shelf_lives)
        if len(shelf_lives) >= 20 and len(distinct_lives) <= 2:
            findings.append(
                _finding(
                    "FORGE-SHELF-CARDINALITY",
                    "low",
                    inventory_path,
                    "production_date/expiry_date",
                    (
                        f"{len(shelf_lives)} 个库存批次只使用 "
                        f"{len(distinct_lives)} 种保质期: "
                        f"{', '.join(map(str, sorted(distinct_lives)))} 天"
                    ),
                    "同一 SKU 应固定保质期，但跨品类应核对配方、包装和供应商差异，避免全库只剩两个整齐数值。",
                )
            )

    if products and inventory and all(
        "quality_status" in row
        for row in inventory
    ):
        pending_skus = {
            row["sku_id"]
            for row in products
            if row.get("lifecycle_stage") == "待上市"
            and row.get("regulatory_status") == "待批准"
        }
        sellable_pending = [
            row
            for row in inventory
            if row["sku_id"] in pending_skus
            and int(row.get("quantity", "0") or 0) > 0
            and row["quality_status"] != "封存"
        ]
        if sellable_pending:
            findings.append(
                _finding(
                    "FORGE-PRELAUNCH-INVENTORY",
                    "high",
                    inventory_path,
                    "quality_status",
                    (
                        f"{len(sellable_pending)} 个待批准商品库存批次未封存，"
                        f"涉及 SKU: "
                        f"{', '.join(sorted({row['sku_id'] for row in sellable_pending}))}"
                    ),
                    "待上市且监管待批准商品的预生产或样品库存应标记为封存，不得计入可售库存。",
                )
            )

    blocking = any(
        finding["severity"] in {"high", "medium"}
        for finding in findings
    )
    return {
        "project_root": str(project),
        "status": "failed" if blocking else "passed",
        "findings": findings,
        "metrics": metrics,
        "manual_review_required": [
            "预算储备正好等于管理阈值是否属于明确经营目标",
            "独家合同和监管状态造成的零销量货盘是否应保留",
            "快照与订单明细差异是否承担可复核的跨系统线索",
            "订单排序和订单号包含日期是否属于平台既有编码规则",
            "observed_days 与截止日的日期差是否为快照计算字段",
            "退款金额是否逐条符合项目明确的售后公式",
            "订阅 cohort 是否来自独立系统并已说明观察期口径",
        ],
    }
