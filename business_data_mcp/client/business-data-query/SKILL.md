---
name: business-data-query
description: 通过 Business Data MCP 查询公司看板、业务明细、公共指标口径和官方记分卡，分页读取结果或导出 CSV。
---

- `describe_data` 提供当前版本、数据集、筛选维度与明细字段。`describe_business_context` 列出可用口径，`read_business_context` 按 `source_id` 读取同版定义或记分卡。
- `read_dashboard_data` 提供正式看板结果。`team_metrics` 的 `actual`、`prior`、`target` 分别为当期、上年同期和目标。`applied_scope` 和 `period_labels` 记录实际范围与期间。去重人头不具有跨组可加性。
- `query_data` 支持已开放明细表的 DuckDB 只读 SQL。两类查询的 `expected_release` 对应 `describe_data` 返回的版本。Excel 日期序号的整数部分是自 1899-12-30 起的天数，小数部分表示时间。
- `read_query_result` 和 `export_query_csv` 使用同一 `result_id`。CSV 从偏移 0 开始，沿 `next_offset` 读取至空值，只有首段含表头，完整数据行数为 `row_count`。

WorkBuddy 本机完整导出命令为 `python3 <本技能目录>/scripts/export_csv.py --result-id RESULT_ID --release RELEASE --output 本机新文件路径`，复用本人连接配置。
