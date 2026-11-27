"""Stable registry schemas; parameter authority is projected by the host, never a tool input."""

import ipaddress
import re
from dataclasses import asdict
from typing import Literal

from pydantic import Field, field_validator

from pdos_next.agent.kernel.registry import ToolSpec
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.subtasks.profiles import isolations
from pdos_next.core.schema_base import StrictModel

from .service import _invoke
from .types import ResearchTask, SearchOptions, TaskKind

_DOMAIN_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}\.)+[a-z]{2,63}$")


def _clean_domains(values: list[str]) -> list[str]:
    cleaned = []
    for raw in values:
        host = raw.strip().lower().rstrip(".")
        if not host or not _DOMAIN_PATTERN.fullmatch(host):
            raise ValueError("Domain filter must be a public hostname")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("IP addresses are not allowed in domain filters")
        if host not in cleaned:
            cleaned.append(host)
    return cleaned


class SearchInput(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    time_range: Literal["day", "week", "month", "year"] | None = None
    include_domains: list[str] = Field(default_factory=list, max_length=10)
    exclude_domains: list[str] = Field(default_factory=list, max_length=10)
    search_depth: Literal["basic", "advanced"] = "basic"
    max_results: int | None = Field(default=None, ge=1, le=20)

    @field_validator("include_domains", "exclude_domains")
    @classmethod
    def valid_domains(cls, values: list[str]) -> list[str]:
        return _clean_domains(values)

    def options(self) -> SearchOptions | None:
        if (
            self.time_range is None
            and not self.include_domains
            and not self.exclude_domains
            and self.search_depth == "basic"
            and self.max_results is None
        ):
            return None
        return SearchOptions(
            time_range=self.time_range,
            include_domains=tuple(self.include_domains),
            exclude_domains=tuple(self.exclude_domains),
            search_depth=self.search_depth,
            max_results=self.max_results,
        )


class ReadInput(StrictModel):
    url: str
    cursor: int = Field(default=0, ge=0)


class TaskInput(StrictModel):
    key: str = Field(min_length=1)
    focus: str = Field(min_length=1)
    brand: str | None = None
    source_type: str | None = None
    task_kind: TaskKind = "spec"
    seed_urls: list[str] = Field(default_factory=list, max_length=8)


class FanoutInput(StrictModel):
    tasks: list[TaskInput] = Field(min_length=1)


def research_tools():
    return [
        ToolSpec(
            "research.search",
            "搜索公开线索（支持 time_range、include_domains/exclude_domains、"
            "search_depth、max_results）；查询须经服务器出站政策检查。",
            SearchInput.model_json_schema(),
            {"type": "object"},
            "research",
            "READ",
            taint="external_metadata", isolations=isolations("research.search"),
            parallel_safe=True,
        ),
        ToolSpec(
            "research.read",
            "仅隔离研究子任务读取本轮已发现网址；允许续读。",
            ReadInput.model_json_schema(),
            {"type": "object"},
            "research",
            "READ",
            taint="untrusted_external", isolations=isolations("research.read"),
            parallel_safe=True,
        ),
        ToolSpec(
            "research.fanout",
            "派发只读研究并返回逐字核对的台账与代码生成的覆盖；支持 task_kind"
            "（spec/price/voice/regulation/general）及本轮已搜到的 seed_urls。",
            FanoutInput.model_json_schema(),
            {"type": "object"},
            "research",
            "READ",
            taint="verified_external_rows", subtask=True,
            parallel_safe=True,
        ),
    ]


class ResearchToolHost:
    def __init__(self, service, *, researcher, parameter_versions):
        self.service, self.researcher = service, researcher
        self.parameter_versions = parameter_versions

    async def call(self, scope, name, arguments, *, job_id=None, pin_plan=None):
        if name == "research.search":
            payload = tool_arguments(SearchInput, arguments)
            opts = payload.options()
            hits = (
                await self.service.search(scope, payload.query, options=opts)
                if opts is not None
                else await self.service.search(scope, payload.query)
            )
            return [asdict(hit) for hit in hits]
        if name == "research.read":
            payload = tool_arguments(ReadInput, arguments)
            # Only this page enters child context; the full snapshot stays in the host.
            page = await self.service.read(scope, payload.url, cursor=payload.cursor)
            return {
                "snapshot_id": str(page.snapshot.id),
                "url": page.snapshot.final_url,
                "title": page.snapshot.title,
                "content_hash": page.snapshot.content_hash,
                "locator": page.locator,
                "markdown": page.markdown,
                "next_cursor": page.next_cursor,
            }
        if name == "research.fanout":
            payload = tool_arguments(FanoutInput, arguments)
            parameters = tuple(await _invoke(self.parameter_versions, scope))
            tasks = tuple(
                ResearchTask(
                    task.key,
                    task.focus,
                    task.brand,
                    task.source_type,
                    parameters,
                    task_kind=task.task_kind,
                    seed_urls=tuple(task.seed_urls),
                )
                for task in payload.tasks
            )
            if pin_plan is not None:
                pin_plan(tasks)
            result = await self.service.fanout(scope, tasks, self.researcher, job_id=job_id)
            return result.to_dict()
        raise ValueError("Unregistered research tool")
