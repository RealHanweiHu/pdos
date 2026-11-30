"""Create the tenant's Xiaopai execution identity atomically with a new workspace."""

from alembic import op

from migrations.schema_s0_0955 import NEW_FUNCTIONS
from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0961"
down_revision = "s0_0960"
branch_labels = depends_on = None

SIGNATURE = "auth_register_workspace(text,text,text,text,text,text,text)"
ORIGINAL = NEW_FUNCTIONS[SIGNATURE].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
FOUNDER = "VALUES (p,t,now(),btrim(p_display_name),'human',true,1);"
BOTH = """VALUES (p,t,now(),btrim(p_display_name),'human',true,1),
          (gen_random_uuid(),t,now(),'小Pai','agent',true,1);"""


def install(definition):
    ordinary_owner()
    op.get_bind().exec_driver_sql(definition, execution_options={"no_parameters": True})
    op.execute("SET LOCAL ROLE NONE")


def upgrade():
    assert ORIGINAL.count(FOUNDER) == 1
    install(ORIGINAL.replace(FOUNDER, BOTH))


def downgrade():
    install(ORIGINAL)
