"""品质问题关闭后的经验沉淀预填：记忆复核项增加 distillation/lesson 与系统规则函数（P160，D692）。

若主线先占用了 s0_0943，集成时按真实 head 重排：revision、down_revision、快照文件
schema_s0_0943.py 的文件名与降级守卫文字一起改（不可协商项 3）。
"""

from alembic import op

from migrations.schema_s0_0943 import DOWNGRADE_SQL, SCHEMA_SQL
from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0943"
down_revision = "s0_0942"
branch_labels = depends_on = None


def upgrade():
    ordinary_owner()
    for sql in SCHEMA_SQL:
        op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    for sql in DOWNGRADE_SQL:
        op.get_bind().exec_driver_sql(sql, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")
