import { z } from 'zod';

export const statusSchema = z.enum(['detected','investigating','reproducing','verifying','awaiting_review','resolved','needs_review']);
export const severitySchema = z.enum(['critical','high','medium','low']);
export const roleSchema = z.enum(['admin','reviewer','viewer']);

export const incidentSchema = z.object({
  id:z.string().min(1), display_id:z.string(), summary:z.string(), service:z.string(),
  severity:severitySchema, status:statusSchema, environment:z.string(),
  observed_at:z.iso.datetime(), updated_at:z.iso.datetime(),
  trace_id:z.string(), occurrences:z.number().int().nonnegative(),
  repository:z.object({owner:z.string(),name:z.string(),commit_sha:z.string()}),
  latest_run_id:z.string().nullable(), description:z.string(),
});

export const evidenceSchema=z.object({
  id:z.string(),kind:z.enum(['log','trace','code','test']),service:z.string(),
  observed_at:z.iso.datetime(),locator:z.string(),excerpt:z.string(),
  digest:z.string(),trace_id:z.string().optional(),why_relevant:z.string().optional(),
});

export const hypothesisSchema=z.object({
  id:z.string(),claim:z.string(),rank:z.number().int().positive(),
  confidence:z.number().min(0).max(1),status:z.string(),
  supporting_ids:z.array(z.string()).default([]),
  counter_ids:z.array(z.string()).default([]),
  created_at:z.string().optional(),
});

export const spanSchema=z.object({
  id:z.string(),name:z.string(),service:z.string(),
  offset_ms:z.number().nonnegative(),duration_ms:z.number().nonnegative(),
  status:z.enum(['ok','error']),depth:z.number().int().nonnegative(),
});

export const stepSchema=z.object({
  id:z.string(),name:z.string(),status:z.enum(['pending','running','complete','failed']),
  detail:z.string(),at:z.string().optional(),
});

export const runSchema=z.object({
  id:z.string(),incident_id:z.string(),status:statusSchema,
  repository_revision:z.string(),workflow_version:z.string(),
  current_step:z.string(),updated_at:z.iso.datetime(),steps:z.array(stepSchema),
});

const gateSchema=z.object({
  command_id:z.string(),exit_code:z.number().int().nullable(),
  passed:z.boolean().optional(),matched_expected_failure:z.boolean().optional(),
  duration_ms:z.number().optional(),output:z.string().optional(),
});

export const reportSchema=z.object({
  run_id:z.string(),verdict:z.enum(['unverified','needs_review','verified_for_fixture']),
  root_cause:z.object({claim:z.string(),status:z.string(),evidence_ids:z.array(z.string())}),
  evidence:z.array(evidenceSchema),
  hypotheses:z.array(hypothesisSchema).default([]),
  spans:z.array(spanSchema).default([]),
  patch:z.object({
    id:z.string(),base_sha:z.string(),diff_digest:z.string(),
    changed_paths:z.array(z.string()),unified_diff:z.string(),
    source:z.string().optional(),
  }).nullable(),
  verification:z.object({
    fixture_id:z.string(),image_digest:z.string(),
    baseline:gateSchema,patched:gateSchema,regressions:gateSchema,
  }).nullable(),
  limitations:z.array(z.string()),
  review:z.object({
    decision:z.enum(['pending','approve','reject']),
    comment:z.string().optional(),created_at:z.string().optional(),
  }),
});

export const reviewInputSchema=z.object({
  decision:z.enum(['approve','reject']),
  diff_digest:z.string().min(1),
  comment:z.string().trim().min(8,'Add a review note of at least 8 characters.').max(2000),
});
export const reviewResultSchema=z.object({decision:z.enum(['approve','reject']),created_at:z.iso.datetime()});

export const reviewEventSchema=z.object({
  id:z.string(),patch_id:z.string(),run_id:z.string(),incident_id:z.string(),
  actor_id:z.string(),actor_email:z.string().nullable().optional(),
  decision:z.enum(['approve','reject']),diff_digest:z.string(),
  comment:z.string(),created_at:z.iso.datetime(),
});

export const healthSchema=z.object({
  status:z.string().optional(),
  version:z.string().optional(),
  checkout_lab:z.literal(true),
  runner:z.enum(['local','docker']),
  identity:z.string().optional(),
  model_configured:z.boolean(),
  db_backend:z.string().optional(),
  queue_backend:z.string().optional(),
  auth_mode:z.string().optional(),
  telemetry:z.array(z.string()).optional(),
});

export const principalSchema=z.object({
  user_id:z.string(),
  tenant_id:z.string(),
  role:roleSchema,
  email:z.string(),
  auth_type:z.string(),
});

export const authTokenSchema=z.object({
  user:z.object({
    id:z.string(),tenant_id:z.string(),email:z.string(),role:roleSchema,
  }),
  access_token:z.string().min(1),
  token_type:z.string(),
});

export const forgotPasswordResultSchema=z.object({
  accepted:z.boolean(),
  message:z.string(),
  email_sent:z.boolean().nullable().optional(),
  reset_token:z.string().optional(),
});

export const resetPasswordResultSchema=z.object({reset:z.boolean()});
export const changePasswordResultSchema=z.object({changed:z.boolean()});

export const apiKeyItemSchema=z.object({
  id:z.string(),name:z.string(),prefix:z.string(),role:roleSchema,
  created_at:z.string(),last_used_at:z.string().nullable().optional(),
  revoked_at:z.string().nullable().optional(),
});

export const createdApiKeySchema=z.object({
  id:z.string(),name:z.string(),prefix:z.string(),role:roleSchema,
  api_key:z.string(),created_at:z.string(),
});

export const repositorySchema=z.object({
  id:z.string(),owner:z.string(),name:z.string(),local_path:z.string(),
  default_branch:z.string(),allowed_paths:z.array(z.string()),created_at:z.string(),
});

export const auditEventSchema=z.object({
  id:z.string(),actor_id:z.string(),action:z.string(),
  resource_type:z.string(),resource_id:z.string(),
  metadata:z.record(z.string(),z.unknown()),created_at:z.string(),
});

export const outboxEventSchema=z.object({
  id:z.string(),topic:z.string(),payload:z.record(z.string(),z.unknown()),
  status:z.string(),attempts:z.number().int(),last_error:z.string().nullable().optional(),
  created_at:z.string(),dispatched_at:z.string().nullable().optional(),
});

export const tracePayloadSchema=z.object({
  trace_id:z.string(),
  logs:z.array(z.record(z.string(),z.unknown())),
  spans:z.array(spanSchema),
});

export const executionResultSchema=z.object({
  phase:z.string(),
  command_id:z.string(),
  fixture_id:z.string().nullable().optional(),
  revision:z.string().nullable().optional(),
  image_digest:z.string().nullable().optional(),
  exit_code:z.number().int().nullable(),
  passed:z.boolean(),
  matched_expected_failure:z.boolean(),
  duration_ms:z.number().nullable().optional(),
  output:z.string().nullable().optional(),
  output_digest:z.string().nullable().optional(),
  created_at:z.string(),
});

export type Incident=z.infer<typeof incidentSchema>;
export type IncidentStatus=z.infer<typeof statusSchema>;
export type Report=z.infer<typeof reportSchema>;
export type Investigation=z.infer<typeof runSchema>;
export type ReviewInput=z.infer<typeof reviewInputSchema>;
export type ReviewResult=z.infer<typeof reviewResultSchema>;
export type ReviewEvent=z.infer<typeof reviewEventSchema>;
export type Evidence=z.infer<typeof evidenceSchema>;
export type Hypothesis=z.infer<typeof hypothesisSchema>;
export type HealthInfo=z.infer<typeof healthSchema>;
export type Principal=z.infer<typeof principalSchema>;
export type ApiKeyItem=z.infer<typeof apiKeyItemSchema>;
export type RepositoryItem=z.infer<typeof repositorySchema>;
export type AuditEvent=z.infer<typeof auditEventSchema>;
export type OutboxEvent=z.infer<typeof outboxEventSchema>;
export type TracePayload=z.infer<typeof tracePayloadSchema>;
export type ExecutionResult=z.infer<typeof executionResultSchema>;
