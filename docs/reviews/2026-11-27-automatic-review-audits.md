# 自动审查审计落地记录

## 实现范围

出题主笔、材料审查和考试质量审查 Agent 现在共享同一组强制监测要求。主笔在提交阶段产物前自检，两个审查 Agent 在只读快照上独立复核，控制层再执行确定性审计。

考试质量审查必须记录 ai_style_markdown、ai_style_project 和 ai_style_structured 三个检查。材料审查必须记录 data_realism_design、data_realism_scan、data_forgery_signals 和 project_data_realism 四个检查。

## 审计覆盖

Markdown 检查覆盖平台题目说明、Query、input 和 output Markdown，也覆盖 docs/reviews、docs/specs 和根目录审计报告。结构化检查覆盖 input 和 output 的全部 CSV，以及 Rubrics 等 JSON 中的自然语言值。

数据真实性检查包括设计闸门、通用机械生成扫描和项目专用拟真度校验。固定比例、连续或语义 ID、集中异常、午夜时间戳、无促销峰谷、整齐价格、机械退款、保质期漂移、跨系统快照和阈值精准卡位都属于必查项。

## 阻断规则

审查 Agent 返回 `passed` 但缺少任一检查 ID 或实际命令时，控制层追加高危 finding 并切换到 `CHANGES_REQUIRED`。控制层随后会独立运行相同审计，脚本失败、项目专用校验器缺失或结构化材料命中文风问题时同样阻断。

因此通过条件不再依赖 Agent 声称执行过检查，而要求 Agent 证据、实际脚本结果和审查结果三部分同时成立。

## 验证

- 离线测试：59 passed。
- 在 rubrics-test3 的 AI 清理分支运行控制层质量审查审计：0 findings。
- 在同一题目包运行通用材料审查审计：0 findings；新增的 `audit_data_forgery_signals.py` 发现 7 项高或中危信号和 2 项低危信号。
- 项目 Markdown 扫描覆盖 16 个文件，全部风险分为 0。
- 结构化扫描覆盖 10 个 CSV 和 1 个 Rubrics JSON，未发现模板套话或装饰格式。

自动扫描只能发现常见文风与机械生成特征。人工业务复核、故意难度判断和三模型实测仍然保留。
