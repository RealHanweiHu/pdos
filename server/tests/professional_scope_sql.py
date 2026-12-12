"""Apply the reviewed s0_1005 grant projection to a particular frozen function."""

from migrations.versions.s0_1005_professional_grants import PURPOSE_CHECKS, RELATIONS


def projected_statements(statements, signature):
    prefix = f"CREATE FUNCTION public.{signature.split('(')[0]}("
    assert sum(statement.lstrip().startswith(prefix) for statement in statements) == 1
    result = []
    for statement in statements:
        if statement.lstrip().startswith(prefix):
            assert any(old in statement for old, _ in RELATIONS)
            for old, new in RELATIONS:
                assert new not in statement
                statement = statement.replace(old, new)
            for old, new in PURPOSE_CHECKS.get(signature, ()):
                assert old in statement and new not in statement
                statement = statement.replace(old, new)
        result.append(statement)
    return tuple(result)
