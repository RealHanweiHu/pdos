"""Rescan candidates also include once-clean originals whose renewal failed (D757, P193).

Until now only a current clean receipt that aged out (or was made under another scanner
configuration) was listed. A renewal that timed out, found the scanner unavailable, or
never got a result stayed that way, so one scan interrupted by a sleeping host left a
clean original unreadable for good, together with every answer citing it.

Such an original is listed again while fewer than ``failure_limit`` requests have been
made since its last clean result; a request without a result counts as failed once it is
older than ``stalled_before``. Infected, rejected and unknown results never are. Both
bounds come from the worker, which re-checks every reference in the requester's scope.
The ordering clock is the current result's completion time, or the request's own time
when there is no result.
"""

from migrations.schema_s0_0858 import FUNCTION as PREVIOUS_FUNCTION
from migrations.schema_s0_0858 import UP_SQL as PREVIOUS_UP_SQL

FUNCTION = (
    "original_rescan_candidates(uuid,timestamp with time zone,jsonb,jsonb,integer,"
    "timestamp with time zone,timestamp with time zone,uuid,integer)"
)
ROLES = "PUBLIC,pdos_next_app,pdos_agent,pdos_next_auth,pdos_next_dispatch"

UP_SQL = (
    f"DROP FUNCTION public.{PREVIOUS_FUNCTION}",
    """CREATE FUNCTION public.original_rescan_candidates(
 t uuid,at timestamp with time zone,scanner jsonb,policy jsonb,failure_limit integer,
 stalled_before timestamp with time zone,after_at timestamp with time zone,after_id uuid,
 page_limit integer)
RETURNS TABLE(category_id uuid,product_id uuid,original_id uuid,requester_id uuid,
 ordered_at timestamp with time zone)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog,public,pg_temp AS $original_rescan$
 WITH current_scan AS (
  SELECT o.category_id,o.product_id,o.id AS original_id,q.requester_id,q.revision,q.binding,
   r.status,coalesce((r.result->>'completed_at')::timestamptz,q.created_at) AS ordered_at,
   q.created_at AS requested_at
   FROM public.uploaded_originals o
   JOIN public.original_security s ON s.tenant_id=o.tenant_id AND s.original_id=o.id
   JOIN public.original_scan_requests q
    ON q.tenant_id=s.tenant_id AND q.id=s.current_request_id
   LEFT JOIN public.original_scan_results r ON r.tenant_id=q.tenant_id AND r.request_id=q.id
  WHERE o.tenant_id=t AND t=nullif(current_setting('pdos.tenant_id',true),'')::uuid
   AND o.status='parsed' AND s.source_state='active' AND s.disposition='active'
 ), last_clean AS (
  SELECT c.original_id,max(p.revision) AS revision
   FROM current_scan c
   JOIN public.original_scan_requests p
    ON p.tenant_id=t AND p.original_id=c.original_id AND p.revision<c.revision
   JOIN public.original_scan_results pr ON pr.tenant_id=p.tenant_id AND pr.request_id=p.id
  WHERE pr.status='clean'
  GROUP BY c.original_id
 )
 SELECT c.category_id,c.product_id,c.original_id,c.requester_id,c.ordered_at
  FROM current_scan c
  LEFT JOIN last_clean l ON l.original_id=c.original_id
 WHERE ((c.status='clean'
         AND (c.ordered_at+make_interval(
               secs=>(c.binding#>>'{policy,clean_max_age_seconds}')::double precision)<at
              OR c.binding->'scanner' IS DISTINCT FROM scanner
              OR c.binding->'policy' IS DISTINCT FROM policy))
        OR ((c.status IN ('timeout','unavailable')
             OR (c.status IS NULL AND c.requested_at<stalled_before))
            AND l.revision IS NOT NULL
            AND (SELECT count(*) FROM public.original_scan_requests f
                  WHERE f.tenant_id=t AND f.original_id=c.original_id
                   AND f.revision>l.revision)<failure_limit))
  AND (after_at IS NULL
       OR (c.ordered_at,c.original_id)>(after_at,coalesce(after_id,c.original_id)))
 ORDER BY c.ordered_at,c.original_id
 LIMIT LEAST(GREATEST(page_limit,1),200);
$original_rescan$""",
    f"REVOKE ALL ON FUNCTION public.{FUNCTION} FROM {ROLES}",
    f"GRANT EXECUTE ON FUNCTION public.{FUNCTION} TO pdos_next_dispatch",
)
DOWN_SQL = (f"DROP FUNCTION public.{FUNCTION}", *PREVIOUS_UP_SQL)
