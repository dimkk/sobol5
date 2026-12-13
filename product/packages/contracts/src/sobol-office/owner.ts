import type { Expected, ResourceAmount, Scope, ImmutableRef } from "./generated/types.ts";

// These are installation owner projections. They do not enlarge the model tool list.
export type OwnerDirectory = {
  policyRevision: number;
  branches: { organizationId: string; branchId: string; name: string }[];
  advisorDefinitionRef: ImmutableRef | null;
};
export type OwnerProfileIntent = {
  scope: Scope;
  requestId: string;
  expected: Expected;
  args: { entityId: string; modelId: string; automatic?: true; strategyRef?: {id:"adopt"|"revert";digest:string} };
};
export type OwnerProfile = {
  modelId: string;
  instanceId: string;
  model: string;
  harness: "hermes" | "opencode";
  effort: string;
  qualification?: { contextDigest: string; toolsDigest: string; immunity: "OFF" | "FLAG_ONLY" | "ACTIVE" };
};
type Range = { tokens: number; wallTimeMs: number; minorUnits: number | null };
export type OwnerOverview = {
  methods?: { memberId:string; action:"adopt"|"revert"; title:string; description:string; digest:string; parent:string }[];
  branchId: string;
  commitSeq: number;
  canFund: boolean;
  delegations?: {workOrderId:string; parentOrderId:string|null; units:number; returned:number;
    state:"active"|"closed"|"expired"; descendants:number; running:boolean; unsettled:boolean}[];
  allowances?: {workOrderId: string; units: number; childUnits: number; profileDigest: string}[];
  workspaceRoot?: string;
  projectReady?: boolean;
  briefs?: {workOrderId: string; title: string; description: string; deadlineMs?: number; criteria: {description: string; verification: string}[]}[];
  advisorExamEligible?: string[];
  inputs?: {workOrderId: string; path: string; digest: string; managed: boolean;
    advisorExam?: {units:number; expiresAt:number; state:"active"|"closed"|"expired"}}[];
  profiles: OwnerProfile[];
  automaticEligible?: string[];
  automaticMembers?: string[];
  accounts: { id: string; subjectId: string; revision: number; limit: ResourceAmount;
    spent: ResourceAmount; reserved: ResourceAmount }[];
  goals: { id: string; remaining: number | null; deadlineMs: number | null;
    decision: "continue" | "switch" | "wait" | "escalate" | "unknown" | "complete";
    routeId: string | null;
    alternatives: { routeId: string; modelId: string; harness: string; effort: string;
      reason: string | null; low: Range | null; high: Range | null }[] }[];
  windows: { hours: number; requests: number | null; pending: number | null;
    inputTokens: number | null; outputTokens: number | null }[];
  trace: { workOrderId: string; threadId: string; modelId: string; runId: string | null;
    attemptId: string | null; status: string; evidence: ImmutableRef }[];
  signals: { workOrderId: string; kind: string; status: string; detail: string }[];
  exams: { memberId: string; modelId: string; role: string; status: string }[];
};
