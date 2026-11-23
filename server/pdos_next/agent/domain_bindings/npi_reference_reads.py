"""Registered reference reads through the same main-graph tool Activity."""

from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentRun
from pdos_next.core.service import digest
from pdos_next.domain.projects.npi.checklist import ChecklistInput, read
from pdos_next.errors import DomainError

from .execution import check_run_binding

NAME = "work.reference.checklist.read"


class NpiReferenceReads:
    def __init__(self, store, commands):
        self.store, self.commands = store, commands

    def call(self, scope, arguments):
        payload = tool_arguments(ChecklistInput, arguments)
        if scope.category_id is None or scope.isolation != "main":
            raise DomainError("FORBIDDEN_SCOPE", "参考清单读取须绑定当前品类的主图运行。", 403)
        with self.commands.transaction(scope) as session:
            run = session.get(AgentRun, scope.run_id)
            check_run_binding(run, scope, for_write=False)
            self.store.authority(session, scope)
            if "internal" not in run.data_categories:
                raise DomainError("FORBIDDEN_SCOPE", "当前运行未绑定内部参考资料。", 403)
            return read(payload)

    def restore(self, scope, arguments, previous):
        current = self.call(scope, arguments)
        if digest(current) != digest(previous):
            raise DomainError("SOURCE_STALE", "CEHub 参考资料版本已变化，请重新读取。")
        return current

    def handlers(self):
        return {NAME: self.call}

    def restores(self):
        return {NAME: self.restore}
