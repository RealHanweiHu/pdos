"""Guard the runtime boundary using actual schema declarations and installed skill names."""

import ast
import re
from pathlib import Path

PDOS = Path(__file__).resolve().parents[3] / "pdos_next"
KERNEL = PDOS / "agent" / "kernel"


def test_kernel_has_no_business_imports_tables_or_skill_names():
    tables = set()
    for path in [*(PDOS / "domain").rglob("*.py"), PDOS / "core/models.py"]:
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in node.targets)
                and isinstance(node.value, ast.Constant)
            ):
                tables.add(node.value.value)
    skill_root = PDOS / "agent/skill_packages"
    skills = {p.stem for p in skill_root.glob("*.md")} | {
        p.name
        for p in skill_root.iterdir()
        if p.is_dir() and (p / "manifest.yaml").is_file()
    }
    assert tables and skills
    sql_table = re.compile(r'\b(?:FROM|JOIN|UPDATE|INTO|TABLE)\s+(?:public\.)?"?(\w+)', re.I)
    violations = []
    paths = sorted(KERNEL.rglob("*.py"))
    assert len(paths) <= 20
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom):
                modules = [
                    node.module or "",
                    *[
                        f"{node.module}.{a.name}"
                        for a in node.names
                        if node.module in {"pdos_next", "pdos_next.agent"}
                    ],
                ]
                if node.level > 1:
                    modules = ["pdos_next.agent." + module for module in modules]
            elif isinstance(node, ast.Import):
                modules = [item.name for item in node.names]
            else:
                modules = []
            for module in modules:
                if (
                    module == "pdos_next.domain"
                    or module.startswith("pdos_next.domain.")
                    or module.startswith("pdos_next.agent.")
                    and not (
                        module == "pdos_next.agent.kernel"
                        or module.startswith("pdos_next.agent.kernel.")
                    )
                ):
                    violations.append((path.name, node.lineno, module))
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                value = node.value
                tokens = set(re.findall(r"[a-zA-Z_][a-zA-Z_0-9]*", value))
                if (
                    value.startswith("pdos_next.domain.")
                    or value in tables
                    or skills.intersection(tokens)
                    or tables.intersection(sql_table.findall(value))
                ):
                    violations.append((path.name, node.lineno, value[:120]))
    assert not violations, violations
