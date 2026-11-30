"""Skill-gated DingTalk workspace read tools for 小Pai (P220).

All reads run under the current Run's server-bound requester identity and active
DingTalk Binding. External replies are marked external_untrusted and never replay
live network calls during restore.
"""

from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentRun
from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context
from pdos_next.errors import DomainError
from pdos_next.integrations.dingtalk.schemas import (
    CalendarQueryInput,
    DirectoryQueryInput,
    TodoQueryInput,
)
from pdos_next.integrations.dingtalk.workspace import DingTalkWorkspaceService

from .execution import check_run_binding

TODOS_READ = "dingtalk.todos.read"
CALENDAR_READ = "dingtalk.calendar.read"
DIRECTORY_READ = "dingtalk.directory.read"

SCHEMAS = {
    TODOS_READ: TodoQueryInput,
    CALENDAR_READ: CalendarQueryInput,
    DIRECTORY_READ: DirectoryQueryInput,
}


class DingTalkReads:
    def __init__(self, store, commands):
        self.store, self.commands = store, commands

    def _service(self):
        runtime = getattr(self.commands.engine, "_pdos_dingtalk", None)
        if runtime is None:
            raise DomainError("SOURCE_UNAVAILABLE", "钉钉适配器尚未配置，暂不可读取钉钉工作区。")
        return DingTalkWorkspaceService(runtime)

    def _run(self, scope, schema, arguments, method_name: str):
        payload = tool_arguments(schema, arguments)
        if scope.isolation != "main":
            raise DomainError("FORBIDDEN_SCOPE", "钉钉工作区读取仅限主图运行。", 403)
        service = self._service()
        # The run's own identities in a read-only snapshot. `commands.transaction`
        # takes no snapshot argument: passing one raised TypeError and closed the whole
        # run as INTERNAL_ERROR whenever a DingTalk binding was configured (D794).
        with tenant_session(
            self.commands.engine,
            scope.tenant_id,
            actor_id=scope.writer_id,
            requester_id=scope.requester_id,
            category_id=scope.category_id,
            read_snapshot=True,
        ) as session:
            run = session.get(AgentRun, scope.run_id)
            check_run_binding(run, scope, for_write=False)
            self.store.authority(session, scope)
            ctx = Context(
                scope.tenant_id,
                scope.writer_id,
                scope.requester_id,
                category_id=scope.category_id,
            )
            return getattr(service, method_name)(session, ctx, payload, allow_run=True)

    def todos(self, scope, arguments):
        return self._run(scope, TodoQueryInput, arguments, "read_todos")

    def calendar(self, scope, arguments):
        return self._run(scope, CalendarQueryInput, arguments, "read_calendar")

    def directory(self, scope, arguments):
        return self._run(scope, DirectoryQueryInput, arguments, "read_directory")

    @staticmethod
    def _restore(_scope, _arguments, previous):
        if not isinstance(previous, dict) or previous.get("provider") != "dingtalk":
            raise DomainError("SOURCE_STALE", "原钉钉工作区读取结果不可核对。")
        return previous

    def handlers(self):
        return {
            TODOS_READ: self.todos,
            CALENDAR_READ: self.calendar,
            DIRECTORY_READ: self.directory,
        }

    def restores(self):
        return {
            TODOS_READ: self._restore,
            CALENDAR_READ: self._restore,
            DIRECTORY_READ: self._restore,
        }
