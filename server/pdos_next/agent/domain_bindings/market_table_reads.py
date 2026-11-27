"""Skill-gated deterministic CSV/XLSX market table preview tool for 小Pai (P217)."""

from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentRun
from pdos_next.core.service import Context, digest
from pdos_next.domain.categories.preproject.market_import import (
    MarketImportPreviewInput,
    preview_market_import,
)
from pdos_next.errors import DomainError

from .execution import check_run_binding

NAME = "category.market_table.preview"


class MarketTableReads:
    def __init__(self, store, commands):
        self.store, self.commands = store, commands

    def call(self, scope, arguments):
        payload = tool_arguments(MarketImportPreviewInput, arguments)
        if scope.category_id is None or scope.isolation != "main":
            raise DomainError("FORBIDDEN_SCOPE", "市场表格导入预览须绑定当前品类的主图运行。", 403)
        with self.commands.transaction(scope, read_snapshot=True) as session:
            run = session.get(AgentRun, scope.run_id)
            check_run_binding(run, scope, for_write=False)
            self.store.authority(session, scope)
            ctx = Context(
                scope.tenant_id,
                scope.writer_id,
                scope.requester_id,
                category_id=scope.category_id,
            )
            return preview_market_import(session, ctx, payload)

    def restore(self, scope, arguments, previous):
        current = self.call(scope, arguments)
        if digest(current) != digest(previous):
            raise DomainError("SOURCE_STALE", "市场导入表格的原件或参数字典已变化，请重新预览。")
        return current

    def handlers(self):
        return {NAME: self.call}

    def restores(self):
        return {NAME: self.restore}
