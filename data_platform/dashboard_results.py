"""正式 SQL release 中可直接导出的看板结果及筛选维度。"""
from .query.service import QueryError

TEAM_METRICS_PRIOR = "上年同期：所选期间开始日至实际截止日分别向前推一年；语培适用，留学及未来期间为 null。"
TRAINING_SIGNING_DETAILS = "training_signing_details"
TRAINING_SIGNING_RELATION = "core.training_heads_attributed"

DATASETS = {
    "periods": ("看板期间、起止日、实际截至日及个人业绩窗口", "period_id kind status"),
    "scopes": ("看板组织范围。total 为市场总计，overview_* 为总览分组", "unit_id"),
    "acquisition_scopes": ("语培主被动和新老生筛选组合", "acquisition_scope"),
    "team_metrics": ("团队经营指标。orders 工单、heads 经营人头、cash 签约现金；actual 当期、prior 上年同期（所选期间开始日至实际截止日分别前移一年；语培适用，留学及未来期间为 null）、target 目标。默认 business_line=training、unit_id=total、acquisition_scope=被动（全部新老生）；对任一默认维度传入 * 可查询该维度全部值；acquisition_scope=全部仅查询“全部”汇总行。使用看板同一期间和组织范围，禁止累加已去重人头。", "period_id unit_id acquisition_scope business_line metric"),
    "team_values": ("团队当期及同期指标和留学、小语种分域人头；可用性以 team_metrics.status 为准", "period_id unit_id acquisition_scope business_line comparison"),
    TRAINING_SIGNING_DETAILS: (
        "与看板同口径的语培签约流水。必填单个 period_id、unit_id、acquisition_scope；"
        "comparison 默认为 actual，可选 prior。保留正、零、负现金。"
        "汇总 reported_cash 得现金，统计 counts_as_head=true 得经营人头。",
        "period_id unit_id acquisition_scope comparison",
    ),
    "dimension_metrics": ("看板渠道、学校、年级及业务组拆解。父级人头应读取对应层级的正式结果", "period_id unit_id acquisition_scope business_line dimension_type dim1 dim2 dim3 metric"),
    "personal_metrics": ("人员业绩，使用个人业绩期间和人员资格", "period_id month_mode state name business_line metric"),
    "scoped_advertising_rollup": ("线上费用及平台产出，保留覆盖状态", "period_id acquisition_scope record_type"),
    "scoped_online_daily": ("线上分日工单、现金和费用", "period_id acquisition_scope business_line"),
    "contribution_capacity": ("按月人员产能和协作贡献", "month state"),
    "radar_axes": ("人员六维雷达及同组基准", "name"),
}


def dataset_catalog(available, semantic_relations=()):
    return {name: {"description": description, "filters": fields.split()}
            for name, (description, fields) in DATASETS.items()
            if dataset_relation(name, available, semantic_relations) is not None}


def dataset_relation(dataset, available, semantic_relations):
    if dataset == TRAINING_SIGNING_DETAILS:
        if TRAINING_SIGNING_RELATION in semantic_relations:
            return TRAINING_SIGNING_RELATION
    elif dataset in DATASETS and dataset in available:
        return "business." + dataset
    return None


def result_query(dataset, filters):
    if dataset not in DATASETS:
        raise QueryError("TABLE_NOT_FOUND", "Unknown dashboard dataset")
    if dataset == TRAINING_SIGNING_DETAILS:
        required = ("period_id", "unit_id", "acquisition_scope")
        parameters = [filters.get(field) for field in required]
        if set(filters) - {*required, "comparison"} or any(
            not isinstance(value, str) or value in {"", "*"} or value != value.strip() for value in parameters
        ):
            raise QueryError("INVALID_ARGUMENT", "Supply one period_id, unit_id and acquisition_scope for training signing details")
        comparison = filters.get("comparison", "actual")
        if comparison not in ("actual", "prior"):
            raise QueryError("INVALID_ARGUMENT", "comparison must be actual or prior")
        return f"""
            SELECT period_id,unit_id,acquisition_scope,comparison,event_date,student_id,class_code,
                   registration_count,value AS reported_cash,included AS counts_as_head,source_row_number,
                   team_id,business_group,school_name,school_attribute,first_channel,second_channel,campaign_name
            FROM {TRAINING_SIGNING_RELATION}
            WHERE period_id=? AND unit_id=? AND acquisition_scope=? AND comparison=?
            ORDER BY event_date,source_row_number,student_id,fact_id
        """, [*parameters, comparison]
    fields = DATASETS[dataset][1].split()
    defaults = {"business_line": "training", "unit_id": "total", "acquisition_scope": "被动"} if dataset == "team_metrics" else {}
    filters = {**defaults, **filters}
    predicates, parameters = [], []
    for field, value in filters.items():
        if field not in fields:
            raise QueryError("INVALID_ARGUMENT", "Unsupported dashboard filter")
        if field in defaults and value == "*":
            continue
        values = value if isinstance(value, list) else [value]
        if not values or not all(isinstance(item, str) and item for item in values):
            raise QueryError("INVALID_ARGUMENT", "Expected nonempty filter values")
        predicates.append(f'"{field}" IN ({", ".join("?" for _ in values)})')
        parameters.extend(values)
    where = " WHERE " + " AND ".join(predicates) if predicates else ""
    return f'SELECT * FROM business."{dataset}"' + where, parameters
