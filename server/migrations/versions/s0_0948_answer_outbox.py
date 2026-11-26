"""Bind ordinary answers to the persisted question. Deliver committed references at least once."""

from uuid import uuid5

from alembic import op
from sqlalchemy import text

from migrations.versions.s0_0778_native_pilot import ordinary_owner

revision = "s0_0948"
down_revision = "s0_0947"
branch_labels = depends_on = None


# The route Activity emits the question on both interrupt and resume. If its
# completion was lost, a retry may even open a second waiting state. Use the
# question immediately before the *first committed wait* of the same model turn.
TURN = """
CREATE FUNCTION kernel_answer_wait_turn(t uuid, rid uuid) RETURNS integer
LANGUAGE sql STABLE SET search_path=pg_catalog,public,pg_temp AS $$
 WITH r AS (
   SELECT error_code FROM agent_runs WHERE tenant_id=t AND id=rid
     AND state='waiting_input' AND reverted_at IS NULL
 ), events AS MATERIALIZED (
   SELECT sequence, body->>'type' AS kind, body->>'status' AS status,
          body->>'error_code' AS error_code,
          jsonb_typeof(body->'questions')='array' AND body->'questions'<>'[]'::jsonb AS asked
   FROM agent_run_events WHERE tenant_id=t AND run_id=rid
     AND body->>'type' IN ('needs_input','category_candidate','category_adopted',
                           'run_state','model_started')
 ), w AS (
   SELECT sequence,error_code FROM events WHERE kind='run_state' AND status='waiting_input'
   ORDER BY sequence DESC LIMIT 1
 ), q AS (
   SELECT sequence,kind,asked FROM events
   WHERE (NOT EXISTS (SELECT 1 FROM w) OR sequence < (SELECT sequence FROM w))
     AND (kind IN ('needs_input','category_candidate','category_adopted')
          OR (kind='run_state' AND status='running'))
   ORDER BY sequence DESC LIMIT 1
 ), first_wait AS (
   SELECT min(sequence) AS sequence FROM events WHERE kind='run_state' AND status='waiting_input'
     AND sequence>(SELECT max(sequence) FROM events
                   WHERE kind='model_started' AND sequence<(SELECT sequence FROM q))
 )
 SELECT CASE
   WHEN r.error_code='SOURCE_UNAVAILABLE' THEN
     (SELECT sequence FROM w WHERE w.error_code=r.error_code)
   WHEN r.error_code IS NULL THEN
     (SELECT coalesce((
         SELECT sequence FROM events WHERE kind='needs_input'
           AND sequence<(SELECT sequence FROM first_wait)
         ORDER BY sequence DESC LIMIT 1
      ), q.sequence) FROM q WHERE q.kind='needs_input' AND q.asked)
 END FROM r
$$
"""

BIND = """
CREATE FUNCTION kernel_bind_answer_wait() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
 IF NEW.answers->>'type' IN ('category_adoption','steer') THEN
   IF NEW.waiting_turn_id IS NOT NULL THEN
     RAISE EXCEPTION 'Only an answer binds a wait' USING ERRCODE='23514';
   END IF;
 ELSIF NEW.waiting_turn_id IS NULL OR NEW.waiting_turn_id IS DISTINCT FROM
       kernel_answer_wait_turn(NEW.tenant_id,NEW.run_id) THEN
   RAISE EXCEPTION 'Answer requires its current wait' USING ERRCODE='23514';
 ELSE
   INSERT INTO agent_answer_outbox(tenant_id,input_id) VALUES(NEW.tenant_id,NEW.id);
 END IF;
 RETURN NULL;
END $$
"""

# A lost worker lease or lost signal acknowledgement is harmless: success for
# the immutable input always means the same signal. Due-time ordering also
# prevents an unavailable workflow from starving the rest of the tenant.
CLAIM = """
CREATE FUNCTION kernel_claim_answer_deliveries(t uuid) RETURNS TABLE(run_id uuid,input_id uuid)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 WITH due AS MATERIALIZED (
   SELECT o.input_id, a.run_id,
          a.waiting_turn_id=kernel_answer_wait_turn(t,a.run_id) AS current_wait
   FROM agent_answer_outbox o JOIN agent_run_inputs a ON a.tenant_id=t AND a.id=o.input_id
   WHERE o.tenant_id=t AND t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
     AND o.next_attempt_at<=statement_timestamp()
   ORDER BY o.next_attempt_at,o.input_id LIMIT 100 FOR UPDATE OF o SKIP LOCKED
 ), leased AS (
   UPDATE agent_answer_outbox o SET next_attempt_at=CASE WHEN due.current_wait THEN
     statement_timestamp()+interval '30 seconds' END
   FROM due WHERE o.input_id=due.input_id
   RETURNING due.run_id,due.input_id,due.current_wait
 )
 SELECT leased.run_id,leased.input_id FROM leased WHERE leased.current_wait
$$
"""

ACK = """
CREATE FUNCTION kernel_ack_answer_delivery(t uuid, ref uuid) RETURNS void
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 UPDATE agent_answer_outbox SET next_attempt_at=NULL WHERE tenant_id=t AND input_id=ref
   AND t=nullif(current_setting('pdos.tenant_id',true),'')::uuid AND next_attempt_at IS NOT NULL
$$
"""


def upgrade():
    ordinary_owner()
    op.execute(
        "ALTER TABLE agent_run_inputs ADD COLUMN waiting_turn_id integer,"
        " ADD CONSTRAINT uq_agent_input_wait UNIQUE (tenant_id,run_id,waiting_turn_id),"
        " ADD CONSTRAINT fk_agent_input_wait FOREIGN KEY (tenant_id,run_id,waiting_turn_id)"
        " REFERENCES agent_run_events(tenant_id,run_id,sequence)"
    )
    op.execute("""CREATE TABLE agent_answer_outbox (
        input_id uuid PRIMARY KEY REFERENCES agent_run_inputs(id), tenant_id uuid NOT NULL,
        next_attempt_at timestamptz DEFAULT now())""")
    op.execute("""CREATE INDEX ix_agent_answer_due ON agent_answer_outbox
        (tenant_id,next_attempt_at,input_id) WHERE next_attempt_at IS NOT NULL""")
    op.execute("ALTER TABLE agent_answer_outbox ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE agent_answer_outbox FORCE ROW LEVEL SECURITY")
    op.execute("""CREATE POLICY owner_internal ON agent_answer_outbox TO pdos_next_owner
                  USING (true) WITH CHECK (true)""")
    op.execute(
        "REVOKE ALL ON agent_answer_outbox FROM PUBLIC,pdos_next_dispatch,"
        "pdos_next_app,pdos_agent,pdos_next_auth"
    )
    for statement in (TURN, BIND, CLAIM, ACK):
        op.execute(statement)
    for signature in (
        "kernel_answer_wait_turn(uuid,uuid)",
        "kernel_bind_answer_wait()",
        "kernel_claim_answer_deliveries(uuid)",
        "kernel_ack_answer_delivery(uuid,uuid)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION kernel_answer_wait_turn(uuid,uuid) TO pdos_next_app")
    op.execute(
        "GRANT EXECUTE ON FUNCTION kernel_claim_answer_deliveries(uuid),"
        "kernel_ack_answer_delivery(uuid,uuid) TO pdos_next_dispatch"
    )

    # s0_0945 used UUIDv5(question event, "answer"). Bind only provable pairs.
    # The ALTER holds an exclusive table lock until the migration commits.
    conn = op.get_bind()
    op.execute("ALTER TABLE agent_run_inputs DISABLE TRIGGER kernel_append")
    questions = conn.execute(
        text("""
        SELECT e.tenant_id,e.run_id,e.sequence,e.id FROM agent_run_events e
        WHERE (e.body->>'type'='needs_input' OR (e.body->>'type'='run_state'
               AND e.body->>'status'='waiting_input'
               AND e.body->>'error_code'='SOURCE_UNAVAILABLE'))
          AND EXISTS (
            SELECT 1 FROM agent_run_inputs a WHERE a.tenant_id=e.tenant_id AND a.run_id=e.run_id)
        """).execution_options(yield_per=500)
    )
    for batch in questions.mappings().partitions(500):
        conn.execute(
            text("""UPDATE agent_run_inputs SET waiting_turn_id=:seq
            WHERE tenant_id=:tenant AND run_id=:run AND id=:ref
              AND coalesce(answers->>'type','') NOT IN ('category_adoption','steer')"""),
            [
                dict(seq=q.sequence, tenant=q.tenant_id, run=q.run_id, ref=uuid5(q.id, "answer"))
                for q in batch
            ],
        )
    op.execute("ALTER TABLE agent_run_inputs ENABLE TRIGGER kernel_append")
    op.execute("""INSERT INTO agent_answer_outbox(tenant_id,input_id)
        SELECT tenant_id,id FROM agent_run_inputs WHERE waiting_turn_id IS NOT NULL
        AND waiting_turn_id=kernel_answer_wait_turn(tenant_id,run_id)""")
    op.execute(
        "CREATE TRIGGER kernel_answer_wait AFTER INSERT ON agent_run_inputs "
        "FOR EACH ROW EXECUTE FUNCTION kernel_bind_answer_wait()"
    )
    op.execute("SET LOCAL ROLE NONE")


def downgrade():
    ordinary_owner()
    op.execute("LOCK TABLE agent_run_inputs,agent_answer_outbox IN ACCESS EXCLUSIVE MODE")
    # A downgrade must not strand an accepted answer whose workflow is still waiting.
    if op.get_bind().scalar(
        text("""
        SELECT EXISTS (SELECT 1 FROM agent_run_inputs a
        WHERE a.waiting_turn_id=kernel_answer_wait_turn(a.tenant_id,a.run_id))
    """)
    ):
        raise RuntimeError("An answered turn is still waiting; drain it before downgrading")
    op.execute("DROP TRIGGER kernel_answer_wait ON agent_run_inputs")
    for signature in (
        "kernel_claim_answer_deliveries(uuid)",
        "kernel_ack_answer_delivery(uuid,uuid)",
        "kernel_bind_answer_wait()",
        "kernel_answer_wait_turn(uuid,uuid)",
    ):
        op.execute(f"DROP FUNCTION {signature}")
    op.execute("DROP TABLE agent_answer_outbox")
    op.execute("ALTER TABLE agent_run_inputs DROP COLUMN waiting_turn_id")
    op.execute("SET LOCAL ROLE NONE")
