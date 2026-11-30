# 多 Agent 出题协作工作流设计

日期：2026-11-27

## 1. 目标

本系统负责一次推进一道营销增长 Rubrics 题目的完整生命周期：难度设计、数据真实性设计、input 与题目要求生成、材料核查、参考答案与 Rubrics 生成、模型产物评分、最终审批和提交。

系统必须达到以下结果：

- 任何阶段都不能只凭 Agent 自述通过，必须有文件化产物和脚本闸门。
- 主笔不能审查自己的产物，材料审查和考试质量审查使用独立上下文与只读快照。
- 输入冻结后，答案、Rubrics、模型产物和评分绑定同一个文件版本。
- 设计内故意设置的异常继续保留，材料缺陷和难度坑必须分类处理。
- 所有关键过程能通过 manifest、命令记录、文件哈希和审查 JSON 追溯。

## 2. 非目标

- 不支持多道题同时运行。
- 不在第一阶段实现 Web 管理界面。
- 不自动合并冲突，不自动决定审查冲突。
- 不让能力较弱的 Harness 子 Agent 直接承担 Git 合并、tag 或 push。
- 不依赖 DeepSeek Harness 的 Agent Teams 做文件隔离或文件锁。

## 3. 已验证的运行底座

基线为 `deepseek-ai/deepseek-harness` 的开发者预览版本：

- 核验提交：`4b399c39a6d1479cd84ca591b4d7c88e24d38a96`
- 核验版本：`0.2.3-alpha.2`
- 核验日期：2026-11-22

该版本提供 Shell、Python SDK、子 Agent、持久 session、权限预设和实验性 Git worktree。使用时必须考虑以下限制：

- 官方 Agent Teams 共享同一工作目录和文件系统，`writeScopes` 只是提示，不是锁。
- 面向模型的子 Agent 委派工具不接收目录参数；独立目录必须由 Host 显式传入 `cwd`，或使用独立 Harness 进程。
- Git worktree 属于实验能力；在 `workspace-write` 下直接执行 `git add`、`git commit` 需要额外授权 Git 管理目录。
- `sdk-minimal` 不包含子 Agent，并固定使用 `danger-full-access`，不用于本工作流。
- Harness 仍是开发者预览，不能作为不可信任务唯一安全边界。

因此本设计使用 Host 控制层启动独立 session 和独立 worktree，不依赖 Teams 的文件隔离能力。

## 4. 总体架构

系统由四个逻辑 Agent 和一个确定性控制层组成。

| 组件 | 是否写题目文件 | 职责 |
| --- | --- | --- |
| 总协调 Agent | 否 | 读取 manifest、生成任务包、请求人工审批、汇总结果 |
| 出题主笔 Agent | 是，仅 author worktree | 使用 `rubrics-growth-exam` 完成设计、input、Query、答案与 Rubrics |
| 材料审查 Agent | 否 | 独立核查矛盾、遗漏、时间顺序、业务常识、数据真实性、预留坑和材料问题 |
| 考试质量审查 Agent | 否 | 独立核查泄漏、题目精简度、格式、计算、正文一致性、Rubrics 和评分 |
| 控制层脚本 | 只在控制仓库和 Git 元数据中 | 创建 worktree、提交草稿、冻结哈希、调用 Harness、校验 schema、强制重跑审查审计、执行最终合并 |

控制层是状态的唯一权威。协调 Agent 可以提出下一步，但只有控制层脚本能推进状态。

## 5. 项目边界

控制仓库使用 `/Users/azm/MyProject/exam-agents`，题目项目作为被管理的独立 Git 仓库。

控制仓库建议结构：

```text
exam-agents/
├── AGENTS.md
├── agents/
│   ├── coordinator/
│   ├── author/
│   ├── material-reviewer/
│   └── quality-reviewer/
├── configs/
├── schemas/
├── scripts/
├── docs/
│   ├── specs/
│   └── reviews/
└── runs/
```

`runs/` 不进入 Git。每次运行使用以下结构：

```text
runs/<question_id>/
├── manifest.json
├── tasks/
├── reports/                    # 每个 Agent 的 result JSON 和 Markdown 执行报告
├── gates/
├── logs/
├── homes/
└── worktrees/
    ├── author/
    ├── material-review/
    └── quality-review/
```

每个 Agent 使用独立 Harness home，避免共享 session、凭据和设置。Agent 通过任务文件和结果 JSON 交换信息，聊天内容不是交付物。

## 6. 阶段状态机

状态固定为：

```text
INIT
→ DESIGN_DRAFT
→ DESIGN_PASSED
→ INPUT_DRAFT
→ INPUT_REVIEW
→ INPUT_FROZEN
→ OUTPUT_DRAFT
→ OUTPUT_REVIEW
→ OUTPUT_PASSED
→ HUMAN_REVIEW
→ RELEASED
```

异常状态：

- `CHANGES_REQUIRED`：审查有高危问题或未处理中危问题。
- `BLOCKED`：脚本不可运行、仓库损坏、连续两次 Agent 执行失败，或材料无法唯一判断。
- `INPUT_INVALIDATED`：冻结输入的文件哈希发生变化。
- `CONFLICT`：修改无法安全合并。
- `HUMAN_DECISION_REQUIRED`：两个审查 Agent 结论冲突，或需要业务取舍。

允许的推进条件：

1. 难度设计文档通过 `check_difficulty_design.py`。
2. 数据真实性设计文档通过 `check_data_realism_design.py`。
3. input 审查与质量审查均为 `passed`，且没有高危或未处理中危问题。
4. 人工确认 input 冻结。
5. 答案和 Rubrics 通过全部结构、计算、泄漏、文风和评分检查。
6. 人工确认最终发布。

## 7. Agent 契约

统一任务包字段：

```json
{
  "task_id": "string",
  "question_id": "string",
  "stage": "design|input|material_review|output_build|quality_review|scoring",
  "base_commit": "string",
  "skill_ref": "rubrics-growth-exam@revision",
  "input_manifest_hash": "string",
  "required_files": [],
  "instructions": "string",
  "output_schema": "string"
}
```

统一结果字段：

```json
{
  "task_id": "string",
  "status": "passed|changes_required|blocked",
  "checked_items": [],
  "findings": [],
  "commands_run": [],
  "artifacts_written": [],
  "output_hashes": {}
}
```

每次任务消息必须携带完整 `result.schema.json`。Agent 输出若不是 JSON object 或不符合 Schema，控制层在同一 session 中重试一次；第二次失败必须停止并进入 `BLOCKED`。

控制层接收合法 result 后，同时写入 `reports/<agent>/<task_id>.json` 和同名 `.md` 报告。Markdown 报告包含任务说明、状态、检查项、实际命令、findings、产物和哈希，供出题主笔和人工直接审阅。

`findings` 必须包含：

- `id`
- `severity`
- `classification`
- `file`
- `field`
- `evidence`
- `required_action`

`classification` 只允许：

- `material_defect`
- `specification_gap`
- `intentional_anomaly`
- `model_error`

审查 Agent 输出 `intentional_anomaly` 时，只能说明它应被保留并验证处理规则，不能要求删除该异常。

## 8. 出题主笔

主笔必须读取并使用 `rubrics-growth-exam`。顺序固定：

1. 难度设计。
2. 数据真实性设计。
3. input 与 Query、题目说明。
4. 参考答案与 Rubrics。
5. 根据审查意见修复并重新生成所有依赖产物。

主笔只能修改 `worktrees/author/`。不得执行最终 merge、tag 或 push。

主笔生成 input 和 output 后都要先完成三项文风检查：`audit_package_style.py`、`audit_project_style.py` 和 `audit_structured_style.py`。生成 input 后还要运行 `check_data_realism_design.py`、`audit_data_realism.py`、`audit_data_forgery_signals.py` 和项目专用 `validate_data_realism.py`。这些问题不能留给审查 Agent 首次发现。

## 9. 材料审查

材料审查只读。检查范围：

- 必须先读取 `agents/material-reviewer/FORENSIC_REVIEW.md` 和 `docs/specs/数据血缘.json`，逐份读取全部 input 文件，不能只依赖脚本结果。
- 从当前题目推导时间、数值、汇总、状态、期间、单位和来源权威等通用常识约束，不预设电商或订单业务。
- `checked_items` 必须逐文件记录 `material_forensic_review:input/<path>`，并记录全部通用 `semantic:*` 检查或不适用理由。
- 跨表主键、日期、公式、单位、状态和汇总。
- 时间顺序，包括支付、导出、退款、截止日和计划期。
- 业务常识与数据真实性。
- 题目要求、题目说明和 input 是否一致。
- 设计内预留坑是否仍存在且可唯一处理。
- `answer4.csv` 的每个材料问题是否真实、准确、无遗漏，且没有把普通建议当成材料问题。
- 材料问题与故意难度是否被正确区分。
- 必须运行 `check_data_realism_design.py`、`audit_data_realism.py`、`audit_data_forgery_signals.py` 和项目专用 `validate_data_realism.py`。
- 检查固定比例批量生成、连续或语义 ID、异常集中、午夜时间戳、无促销峰谷、整齐价格、机械退款、保质期漂移、跨系统快照和阈值精准卡位。
- 检查成交价过度集中到少数固定档、渠道报价连续唯一比值、凌晨支付整段缺失、固定秒数导出延迟、批次日期错位、重复导出状态路径单一、退款窗口统一截断和 cohort 首单下限尖峰。
- 检查同一订单支付时间一致性、整数分金额按购买件数整除、渠道小时曲线差异、重复导出版本数、购买件数空档、退款业务公式、待批准库存状态和不可售渠道报价。
- 数据血缘和四个数据真实性命令的 `check_id` 与实际命令都必须写入 result；缺少任一证据时审查结果不得为 `passed`。

## 10. 考试质量审查

考试质量审查只读。检查范围：

- 独立复核 `难度设计检查.md`，验证业务链、D1-D7、H1-H7、例外规则、负向结论和反捷径测试是否真实成立。
- 脚本结构门槛通过只能允许继续，不能证明题目已经足够难；关键/重要项必须等待至少三模型实测与评分。
- Query 是否只有 `Query`、`Query_Guided`、`Query_Deliverable`。
- Query 是否无独立数字、附件名泄漏、步骤式提示和答案泄漏。
- 题目说明是否符合业务负责人派活语气。
- 运行 `audit_package_style.py`，检查题目说明、Query、全部 input Markdown 和答案正文的 AI 文风风险。
- 运行 `audit_project_style.py`，检查 docs/reviews、docs/specs、input、output 和根目录审计报告中的相关 Markdown。
- 运行 `audit_structured_style.py`，检查 input 和 output 的全部 CSV，以及 Rubrics 等 JSON 中的自然语言值。
- AI 文风检查只识别模板化符号、机器腔调、重复句式和通用套话，不能证明文本一定由 AI 生成。
- output 文件名、表头、枚举、分隔符、精度、空值和对象覆盖。
- 正文、CSV、Rubrics 和评分之间是否一致。
- Rubrics 条数、等级、描述长度、事实来源和覆盖范围。
- 参考答案是否满足当前 Rubrics，并独立复算关键数字。
- 三项文风检查的 `check_id` 和实际命令都必须写入 result；缺少任一证据时审查结果不得为 `passed`。

## 11. Worktree、提交与冻结

每个运行从同一个基准 commit 创建：

- `author`：可写，用于主笔。
- `material-review`：只读，由控制层从最新 draft commit 创建。
- `quality-review`：只读，由控制层从同一 draft commit 创建。

主笔完成一个阶段后，由控制层在题目仓库中提交 `draft-N`。审查 worktree 必须从对应 `draft-N` 创建；主笔的未提交修改不得进入审查快照。

审查 Agent 返回结果后，控制层不直接采信 `passed`。控制层重新执行材料真实性、Markdown 文风和结构化材料文风审计；脚本失败、项目校验器缺失或 Agent 未记录必需命令时，控制层追加高危 finding 并把本轮改为 `CHANGES_REQUIRED`。

材料审查发现高/中危问题时，控制层把完整 findings 回传主笔修复，提交新 draft 并重新创建只读审查 worktree。审查通过前不得冻结 input。最多自动修复三轮，仍不通过则进入 `BLOCKED`，等待人工介入。

审查发现问题后：

1. 主笔在 author worktree 修复。
2. 控制层提交 `draft-N+1`。
3. 旧审查 worktree、旧报告和旧哈希全部失效。
4. 重新创建两个审查 worktree 并并行审查。

材料审查和质量审查通过且人工批准后，控制层创建 `exam/<question_id>/input-frozen` tag。答案与 Rubrics 只允许在冻结 tag 之上生成。

如果冻结后的 input、Query、题目说明、经营规则、审批记录、Rubrics 依赖文件或生成器发生变化，控制层必须把状态改为 `INPUT_INVALIDATED`，并使旧答案、旧模型结果和旧评分失效。

## 12. 并发与重试

- 同一时间只允许一个活跃 `question_id`。
- 主笔只有一个实例。
- 材料审查和考试质量审查各一个实例，可并行。
- 审查 Agent 超时或返回非法 JSON 时，可在同一快照上重试一次。
- 第二次失败进入 `BLOCKED`。
- 主笔收到审查问题后最多自动修复三轮；第三轮仍有高危问题时停止并请求人工介入。
- 审查结论冲突时进入 `HUMAN_DECISION_REQUIRED`，不自动投票。

## 13. 安全

- DeepSeek API Key 只通过环境变量注入。
- 每个 Agent 使用独立 `dsh_home`。
- 默认禁止网络；外部资料访问必须显式授权。
- 审查 Agent 使用只读沙箱。
- 控制层不把完整用户主目录暴露给 Harness。
- 运行日志不记录凭据、Cookie 或敏感环境变量。
- 最终 Git 操作由控制层在人工审批后执行。

## 14. 测试策略

实现阶段必须覆盖：

- 正常完整流程。
- 难度设计未通过时阻止生成 input。
- 数据真实性设计未通过时阻止生成 input。
- 材料审查发现问题后退回主笔。
- 固定价格档过度集中、支付时段缺失、固定导出延迟等项目被发现后退回主笔。
- 修复后生成新 draft 并使旧审查失效。
- 两个审查 Agent 并行执行且结果可稳定汇总。
- 非法 Agent JSON 被拒绝。
- 每个 Agent result 同时生成结构化 JSON 和 Markdown 报告。
- 审查 Agent 写题目文件被阻止。
- 审查 Agent 声称通过但缺少文风或数据真实性命令证据时被阻断。
- 材料审查 Agent 未逐份读取 input、缺少文件级证据或缺少通用常识检查时被阻断。
- 材料审查 finding 被回传主笔并在新 draft 上重审，修复通过后才进入下一步。
- 控制层独立重跑审计失败时被阻断。
- CSV、Rubrics JSON 中的模板套话和装饰符号能被结构化文风审计发现。
- 项目完整 Markdown 范围被 `audit_project_style.py` 覆盖。
- 输入哈希变化触发 `INPUT_INVALIDATED`。
- 同一时间启动第二道题被拒绝。
- 缺少人工审批时禁止 tag、merge 和 push。
- 冲突审查结论进入 `HUMAN_DECISION_REQUIRED`。

在接入真实 DeepSeek API 前，控制层必须使用 mock harness 完成状态机、权限、退避、超时和失败恢复测试。

## 15. 第一版交付范围

第一版只实现：

- 四个 Agent 的配置和职责说明。
- task、result、manifest 三个 JSON Schema。
- `init_run.py`、`dispatch_stage.py`、`freeze_inputs.py`、`verify_hashes.py`、`submit_result.py`。
- 一个 mock harness 驱动。
- DeepSeek Harness SDK 适配器。
- 从四个 Agent 配置构造独立 runner，并注入 `rubrics-growth-exam` 技能目录。
- `run-real-workflow` 与带人工批准的 `release-run` CLI。
- 正常流程、输入失效、非法结果和审查冲突测试。
- 控制层 git commit、tag、merge 和 push 的服务封装。

Web 界面、多题并发、自动业务裁决和自动降低审查标准不在第一版范围。

## 16. 验收标准

- 一个示例题目可以从 `INIT` 走完到 `RELEASED`。
- 任一脚本闸门失败都不能推进状态。
- 任一审查高危问题都能阻止 input 冻结或最终发布。
- AI 文风与数据伪造审计由主笔、审查 Agent 和控制层三层执行，任一缺失都阻止通过。
- 输入文件任何变化都能触发下游失效。
- 两个审查 Agent 均不能修改题目 worktree。
- Task 和 Result 100% 通过 JSON Schema。
- 所有提交、tag、merge 和 push 都有对应审批记录。
- 最终运行记录能够追溯输入文件哈希、Agent 版本、模型、命令和审查结果。
