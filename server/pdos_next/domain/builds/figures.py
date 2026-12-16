"""One Build's trial, test and pilot figures for 小Pai (D981), from the pages' own counters.

- 批次数与样件数: `builds.execution.figures` (the build-execution page's `build_counts`)
- 测试运行数与覆盖: `verification.results.figures` (the verification-results page's `figures`)
- 试产首遍良率与最终合格率: `manufacturing.trials.figures` (the pilots page's `figures`)
"""


def build_figures(s, ctx, product_id, project_id, build_id, *, include_private=True):
    from pdos_next.domain.builds.execution.figures import build_execution_figures
    from pdos_next.domain.manufacturing.trials.figures import pilot_figures
    from pdos_next.domain.verification.results.figures import build_test_figures

    return {
        "build_id": str(build_id),
        "execution": build_execution_figures(
            s, ctx, product_id, build_ids=[build_id], include_private=include_private
        )[str(build_id)],
        "tests": build_test_figures(s, ctx, product_id, build_id, include_private=include_private),
        "pilots": pilot_figures(
            s, ctx, product_id, project_id, build_id=build_id, include_private=include_private
        ),
    }
