import type { Incident, Investigation, Report } from '../api/schema';
export const demoSha='8f2c91a4b3e7659c0d1a2b3c4d5e6f708192a3b4';
const definitions=[
  ['1024','Duplicate charges on checkout retry','payment','critical','awaiting_review',12,38,'production'],
  ['1023','Payment provider exceeds request deadline','payment','high','investigating',29,126,'production'],
  ['1022','Order response violates checkout schema','order','high','detected',46,23,'production'],
  ['1021','Session refresh intermittently returns 401','user','medium','needs_review',95,17,'production'],
  ['1020','Webhook retries exhaust worker pool','payment','medium','detected',142,62,'staging'],
  ['1019','Order total rounding discrepancy','order','low','resolved',310,8,'production'],
  ['1018','User profile cache returns stale data','user','low','resolved',490,14,'staging'],
  ['1017','Checkout response missing payment reference','order','high','resolved',1620,31,'production'],
] as const;
export function seedIncidents(now=Date.now()):Incident[]{return definitions.map(([n,summary,service,severity,status,minutes,occurrences,environment])=>({id:`inc-${n}`,display_id:`FL-${n}`,summary,service,severity,status,environment,observed_at:new Date(now-minutes*60000).toISOString(),updated_at:new Date(now-Math.min(minutes,3)*60000).toISOString(),trace_id:`8f59bde129c04d1a9ca50ea6dc99${n}`,occurrences,repository:{owner:'demo',name:'commerce-platform',commit_sha:demoSha},latest_run_id:status==='detected'?null:`run-${n}`,description:n==='1024'?'A repeated checkout request with the same idempotency key creates a second charge. The failure started after the latest payment-service deployment.':'The sample monitoring fixture detected unexpected behavior. Follow the evidence and the pinned repository revision before making a change.'}));}
export const stepNames=['Collect evidence','Inspect repository','Reproduce failure','Generate patch','Verify tests','Developer review'];
export function seedRun(incident:Incident):Investigation{
  const done=incident.status==='awaiting_review'||incident.status==='resolved';
  return {id:incident.latest_run_id??`run-${incident.id}`,incident_id:incident.id,status:incident.status,repository_revision:incident.repository.commit_sha,workflow_version:'demo-v1',current_step:done?'review':'investigate',updated_at:incident.updated_at,steps:stepNames.map((name,i)=>({id:`step-${i}`,name,status:done?(i<5?'complete':incident.status==='resolved'?'complete':'running'):i===0?'running':'pending',detail:['Correlate the request across services','Inspect the deployed source revision','Run the controlled failure fixture','Propose a minimal code change','Compare baseline and patched results','Review the exact patch and evidence'][i]}))};
}
const paymentDiff=`diff --git a/services/payment/handler.py b/services/payment/handler.py
--- a/services/payment/handler.py
+++ b/services/payment/handler.py
@@ -28,4 +28,8 @@ def charge(request, ledger):
-    return ledger.create_charge(
-        order_id=request.order_id,
-        amount=request.amount,
-    )
+    # The fake ledger implements an atomic unique-key transaction.
+    # A reused key with a different payload raises a conflict.
+    return ledger.get_or_create_charge(
+        idempotency_key=request.idempotency_key,
+        order_id=request.order_id,
+        amount=request.amount,
+        currency=request.currency,
+    )`;
const schemaDiff=`diff --git a/services/order/checkout.py b/services/order/checkout.py
--- a/services/order/checkout.py
+++ b/services/order/checkout.py
@@ -42,1 +42,1 @@ def checkout(payment):
-    return {"payment_id": payment["id"]}
+    return {"payment_id": payment["charge_id"]}
`;
export function makeReport(incident:Incident,runId=incident.latest_run_id??'run-demo'):Report{
  const payment=incident.id==='inc-1024';const schema=incident.id==='inc-1022';const verified=payment||schema;
  const now=incident.updated_at;
  const evidence:Report['evidence']=[
    {id:'ev-trace-1',kind:'trace',service:'order',observed_at:now,trace_id:incident.trace_id,locator:`demo://traces/${incident.trace_id}`,digest:'demo:trace-1',excerpt:payment?'Two POST /payments spans share checkout key checkout_82. Both return HTTP 200 with different charge identifiers.':'The order-service request fails after the downstream payment response.'},
    {id:'ev-log-2',kind:'log',service:incident.service,observed_at:now,locator:'demo://logs/payment/42',digest:'demo:log-2',excerpt:payment?'2026-12-16T09:42:11.082Z INFO payment.charge.created\n  trace_id=8f59bde129c04d1a9ca50ea6dc991024\n  idempotency_key=checkout_82 charge_id=ch_001\n2026-12-16T09:42:11.421Z WARN payment.charge.duplicate\n  idempotency_key=checkout_82 charge_id=ch_002':schema?'ERROR checkout.response.invalid\n  expected: charge_id\n  received lookup: id\n  KeyError: id':'WARN upstream.response.timeout\n  deadline_ms=3000\n  provider_status=unknown'},
    {id:'ev-code-3',kind:'code',service:incident.service,observed_at:now,locator:payment?'services/payment/handler.py:28':'services/order/checkout.py:42',digest:'demo:code-3',excerpt:payment?'def charge(request, ledger):\n    return ledger.create_charge(\n        order_id=request.order_id,\n        amount=request.amount,\n    )':schema?'def checkout(payment):\n    return {"payment_id": payment["id"]}':'await provider.create_charge(request, timeout=3.0)'},
    {id:'ev-test-4',kind:'test',service:incident.service,observed_at:now,locator:'demo://runs/baseline/test-output',digest:'demo:test-4',excerpt:payment?'FAILED test_repeated_key_returns_same_charge\nExpected: 1 charge\nActual:   2 charges\nAssertionError: repeated checkout created a duplicate':schema?'FAILED test_checkout_response_contract\nKeyError: id':'INCONCLUSIVE: upstream provider unavailable in fixture'},
  ];
  return {run_id:runId,verdict:verified?'verified_for_fixture':'needs_review',root_cause:{claim:payment?'The payment handler creates a new charge on every request, bypassing the ledger’s idempotency lookup. A retry with the same key therefore produces a duplicate charge.':schema?'The order service reads the legacy payment response field id. The deployed payment contract now returns charge_id.':'The request exceeds the upstream deadline, but the available fixture cannot establish whether the payment was committed. More provider evidence is required.',status:verified?'supported_by_reproduction':'inconclusive',evidence_ids:evidence.map(e=>e.id)},evidence,hypotheses:[],spans:[
    {id:'s1',name:'POST /checkout',service:'order',offset_ms:0,duration_ms:452,status:'error',depth:0},
    {id:'s2',name:'GET /users/me',service:'user',offset_ms:12,duration_ms:38,status:'ok',depth:1},
    {id:'s3',name:'POST /payments',service:'payment',offset_ms:68,duration_ms:148,status:'ok',depth:1},
    {id:'s4',name:'POST /payments (retry)',service:'payment',offset_ms:278,duration_ms:143,status:payment?'error':'ok',depth:1},
  ],patch:verified?{id:`patch-${runId}`,base_sha:incident.repository.commit_sha,diff_digest:`demo:sha256-${runId}-v1`,changed_paths:[payment?'services/payment/handler.py':'services/order/checkout.py'],unified_diff:payment?paymentDiff:schemaDiff}:null,
    verification:{fixture_id:payment?'duplicate-charge-v1':schema?'response-schema-v1':'provider-timeout-v1',image_digest:'demo:sha256-fixture-image',baseline:{command_id:'reproduce-fixture',exit_code:verified?1:null,matched_expected_failure:verified,duration_ms:1280,output:verified?'Expected assertion failure matched.':'Fixture could not reproduce the provider response.'},patched:{command_id:'verify-fixture',exit_code:verified?0:null,passed:verified,duration_ms:1120,output:verified?'Fixture assertions passed.':'Not executed.'},regressions:{command_id:'test-demo-suite',exit_code:verified?0:null,passed:verified,duration_ms:3840,output:verified?'24 passed, 0 failed, 0 skipped.':'Not executed.'}},limitations:['All artifacts in demo mode are illustrative fixtures; no real agents, containers, or tests ran.','Fixture-level verification does not establish production-wide correctness.'],review:{decision:incident.status==='resolved'?'approve':'pending'}};
}
