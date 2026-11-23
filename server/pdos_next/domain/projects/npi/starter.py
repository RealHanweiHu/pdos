"""Standard NPI framework starting points (确认稿 P137).

A tenant that never published a framework gets projects with no pinned framework, so
小Pai cannot plan them. These documents are only offered to an administrator as the
first draft; drafting and the named publication stay the existing commands.

Stages and outcomes follow the reviewed P33 framework table (CEHub v3 based).
"""

from copy import deepcopy

from .rules import Framework

_PERMANENT = (
    {
        "key": "eol_test_capability",
        "stage": "pvt",
        "name": "EOL 100% 测试能力验收",
        "role": "quality",
        "redline": True,
    },
    {
        "key": "first_production_release",
        "stage": "mp",
        "name": "首批量产放行",
        "role": "quality",
        "redline": True,
    },
)

_DEFAULT_REVIEW_ROLES = [
    "mechanical",
    "electronics",
    "quality",
    "process_factory",
]

_NEW_PRODUCT = {
    "definition_review_roles": _DEFAULT_REVIEW_ROLES,
    "stages": [
        {"key": "planning", "name": "规划", "node": "计划基线（G1）"},
        {"key": "design", "name": "设计", "node": "设计冻结评审"},
        {"key": "evt", "name": "EVT", "node": "EVT 评审"},
        {"key": "dvt", "name": "DVT", "node": "DVT 评审"},
        {"key": "pvt", "name": "PVT", "node": "PVT 评审"},
        {"key": "mp", "name": "量产移交", "node": "项目关闭评审"},
    ],
    "outcomes": [
        {
            "key": "specification_freeze",
            "stage": "planning",
            "name": "完整规格冻结",
            "role": "product_manager",
        },
        {
            "key": "initial_bom_suppliers",
            "stage": "planning",
            "name": "初版 BOM 与关键供应商明确",
            "role": "procurement_supply",
        },
        {
            "key": "cell_supplier_review",
            "stage": "planning",
            "name": "电芯厂审核或复用确认",
            "role": "battery_safety",
            "when_any": ["has_lithium_battery", "has_pressurized_chamber"],
            "redline": True,
        },
        {
            "key": "industrial_design",
            "stage": "design",
            "name": "ID 外观设计",
            "role": "industrial_design",
        },
        {
            "key": "mechanical_design",
            "stage": "design",
            "name": "结构 3D 设计",
            "role": "mechanical",
        },
        {
            "key": "electronics_design",
            "stage": "design",
            "name": "电子原理图与 Layout",
            "role": "electronics",
        },
        {
            "key": "bom_v1",
            "stage": "design",
            "name": "BOM v1.0 与目标成本对比",
            "role": "procurement_supply",
        },
        {
            "key": "dfm_review",
            "stage": "design",
            "name": "DFM/DFA 检查闭环",
            "role": "process_factory",
        },
        {
            "key": "safety_fmea",
            "stage": "design",
            "name": "安全 FMEA 与保护电路评审",
            "role": "battery_safety",
            "when_any": ["has_lithium_battery", "has_pressurized_chamber"],
            "redline": True,
        },
        {
            "key": "evt_samples",
            "stage": "evt",
            "name": "EVT 样机",
            "role": "project_manager",
        },
        {
            "key": "performance_report",
            "stage": "evt",
            "name": "功能与性能测试报告",
            "role": "test_engineering",
        },
        {
            "key": "initial_process_fixture_plan",
            "stage": "evt",
            "name": "初版工艺路线与关键工装/EOL治具方案",
            "role": "process_factory",
        },
        {
            "key": "dvt_samples",
            "stage": "dvt",
            "name": "DVT 样机",
            "role": "project_manager",
        },
        {
            "key": "reliability_report",
            "stage": "dvt",
            "name": "可靠性测试报告",
            "role": "test_engineering",
        },
        {
            "key": "pfmea_fixture_acceptance",
            "stage": "dvt",
            "name": "PFMEA与产线测试治具首件验收",
            "role": "process_factory",
        },
        {
            "key": "certification_report",
            "stage": "dvt",
            "name": "目标市场认证报告",
            "role": "certification",
            "when_any": ["needs_new_certification"],
            "redline": True,
        },
        {
            "key": "software_test_report",
            "stage": "dvt",
            "name": "软件完整测试报告",
            "role": "software",
            "when_any": ["has_firmware_or_app"],
        },
        {
            "key": "mold_t1_samples",
            "stage": "dvt",
            "name": "模具 T1 样品",
            "role": "mechanical",
            "when_any": ["needs_new_mold"],
        },
        {
            "key": "work_instructions",
            "stage": "pvt",
            "name": "作业指导书",
            "role": "process_factory",
        },
        {
            "key": "yield_report",
            "stage": "pvt",
            "name": "良率报告",
            "role": "quality",
        },
        {
            "key": "packaging_logistics",
            "stage": "pvt",
            "name": "包装与物流验证报告",
            "role": "quality",
        },
        {
            "key": "battery_transport_certification",
            "stage": "pvt",
            "name": "UN38.3、MSDS 与电池安全认证报告",
            "role": "certification",
            "when_any": ["has_lithium_battery"],
            "redline": True,
        },
        *_PERMANENT,
    ],
    "metrics": [
        {
            "key": "functional_pass_rate",
            "stage": "evt",
            "name": "主要功能通过率",
            "minimum_percent": 95,
        },
        {
            "key": "first_pass_yield",
            "stage": "pvt",
            "name": "整机直通率",
            "minimum_percent": 95,
        },
    ],
}

_DERIVATIVE = {
    "definition_review_roles": _DEFAULT_REVIEW_ROLES,
    "stages": [
        {"key": "planning", "name": "规划", "node": "计划基线（G1）"},
        {"key": "design", "name": "设计变更", "node": "设计冻结评审"},
        {"key": "evt", "name": "EVT", "node": "EVT 评审"},
        {"key": "dvt", "name": "DVT", "node": "DVT 评审"},
        {"key": "pvt", "name": "PVT", "node": "PVT 评审"},
        {"key": "mp", "name": "量产移交", "node": "项目关闭评审"},
    ],
    "outcomes": [
        {
            "key": "specification_freeze",
            "stage": "planning",
            "name": "差异规格冻结",
            "role": "product_manager",
        },
        {
            "key": "change_impact",
            "stage": "design",
            "name": "相对父型号的变更影响评估",
            "role": "project_manager",
        },
        {
            "key": "safety_fmea",
            "stage": "design",
            "name": "安全 FMEA 与保护电路复核",
            "role": "battery_safety",
            "when_any": ["has_lithium_battery", "has_pressurized_chamber"],
            "redline": True,
        },
        {
            "key": "delta_verification",
            "stage": "evt",
            "name": "变更部分功能与性能验证报告",
            "role": "test_engineering",
        },
        {
            "key": "reliability_report",
            "stage": "dvt",
            "name": "受影响可靠性验证报告",
            "role": "test_engineering",
        },
        {
            "key": "mold_t1_samples",
            "stage": "dvt",
            "name": "新模/改模 T1 样品",
            "role": "mechanical",
            "when_any": ["needs_new_mold"],
        },
        {
            "key": "certification_report",
            "stage": "dvt",
            "name": "目标市场认证或重认证报告",
            "role": "certification",
            "when_any": ["needs_new_certification"],
            "redline": True,
        },
        {
            "key": "work_instructions",
            "stage": "pvt",
            "name": "更新后作业指导书",
            "role": "process_factory",
        },
        {
            "key": "yield_report",
            "stage": "pvt",
            "name": "良率报告",
            "role": "quality",
        },
        {
            "key": "battery_transport_certification",
            "stage": "pvt",
            "name": "UN38.3、MSDS 与电池安全认证报告",
            "role": "certification",
            "when_any": ["has_lithium_battery"],
            "redline": True,
        },
        *_PERMANENT,
    ],
    "metrics": [
        {
            "key": "first_pass_yield",
            "stage": "pvt",
            "name": "整机直通率",
            "minimum_percent": 95,
        },
    ],
}

STARTERS = {"new_product": _NEW_PRODUCT, "derivative": _DERIVATIVE}


def starter(project_type: str) -> dict:
    """A copy of the standard starting framework, already checked against the rules."""
    return Framework.model_validate(deepcopy(STARTERS[project_type])).model_dump(
        mode="json", exclude_none=True
    )
