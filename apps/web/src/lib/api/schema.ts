import { z } from 'zod';

export const statusSchema = z.enum(['detected','investigating','reproducing','verifying','awaiting_review','resolved','needs_review']);
export const severitySchema = z.enum(['critical','high','medium','low']);
export const incidentSchema = z.object({
  id:z.string().min(1), display_id:z.string(), summary:z.string(), service:z.string(),
  severity:severitySchema, status:statusSchema, environment:z.string(),
  observed_at:z.iso.datetime(), updated_at:z.iso.datetime(),
  trace_id:z.string(), occurrences:z.number().int().nonnegative(),
  repository:z.object({owner:z.string(),name:z.string(),commit_sha:z.string()}),
  latest_run_id:z.string().nullable(), description:z.string(),
});
export const evidenceSchema=z.object({id:z.string(),kind:z.enum(['log','trace','code','test']),service:z.string(),observed_at:z.iso.datetime(),locator:z.string(),excerpt:z.string(),digest:z.string(),trace_id:z.string().optional()});
export const spanSchema=z.object({id:z.string(),name:z.string(),service:z.string(),offset_ms:z.number().nonnegative(),duration_ms:z.number().nonnegative(),status:z.enum(['ok','error']),depth:z.number().int().nonnegative()});
export const stepSchema=z.object({id:z.string(),name:z.string(),status:z.enum(['pending','running','complete','failed']),detail:z.string(),at:z.string().optional()});
export const runSchema=z.object({id:z.string(),incident_id:z.string(),status:statusSchema,repository_revision:z.string(),workflow_version:z.string(),current_step:z.string(),updated_at:z.iso.datetime(),steps:z.array(stepSchema)});
const gateSchema=z.object({command_id:z.string(),exit_code:z.number().int().nullable(),passed:z.boolean().optional(),matched_expected_failure:z.boolean().optional(),duration_ms:z.number().optional(),output:z.string().optional()});
export const reportSchema=z.object({
  run_id:z.string(),verdict:z.enum(['unverified','needs_review','verified_for_fixture']),
  root_cause:z.object({claim:z.string(),status:z.string(),evidence_ids:z.array(z.string())}),
  evidence:z.array(evidenceSchema),spans:z.array(spanSchema).default([]),
  patch:z.object({id:z.string(),base_sha:z.string(),diff_digest:z.string(),changed_paths:z.array(z.string()),unified_diff:z.string()}).nullable(),
  verification:z.object({fixture_id:z.string(),image_digest:z.string(),baseline:gateSchema,patched:gateSchema,regressions:gateSchema}).nullable(),
  limitations:z.array(z.string()),review:z.object({decision:z.enum(['pending','approve','reject']),comment:z.string().optional(),created_at:z.string().optional()}),
});
export const reviewInputSchema=z.object({decision:z.enum(['approve','reject']),diff_digest:z.string().min(1),comment:z.string().trim().min(8,'Add a review note of at least 8 characters.').max(2000)});
export const reviewResultSchema=z.object({decision:z.enum(['approve','reject']),created_at:z.iso.datetime()});
export type Incident=z.infer<typeof incidentSchema>;
export type IncidentStatus=z.infer<typeof statusSchema>;
export type Report=z.infer<typeof reportSchema>;
export type Investigation=z.infer<typeof runSchema>;
export type ReviewInput=z.infer<typeof reviewInputSchema>;
export type ReviewResult=z.infer<typeof reviewResultSchema>;
export type Evidence=z.infer<typeof evidenceSchema>;
