"""Moved to `pdos_next.domain.projects.scope` (D889): checking a project against the reader's
scope is a domain rule that domain services also call. This name stays for agent code.
"""

from pdos_next.domain.projects.scope import require_project, require_run_project  # noqa: F401
