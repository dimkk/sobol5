import type * as SqlClient from "effect/sql/SqlClient";
import {parseSobolResourcePayload,type ResourceDescriptor,type SobolOutput} from "@t3tools/contracts/sobol-office";
import {authorize,identify,contains,keyOf,fail,hash,rows,type OfficeCaller} from "./officeAuthority.ts";
import {graphAtCut} from "./officeBranches.ts";
import {resolveArtifactResource} from "./officeAcceptance.ts";
import {publishNative} from "./officeNativeHistory.ts";
import {officeProgram} from "./officeProgram.ts";
import {execute} from "./orgRuntime.ts";
import {historicalOrgGraph} from "./orgTime.ts";

function* readSubject(caller:OfficeCaller,descriptor:ResourceDescriptor) {
  const {scope,subjectId,kind}=descriptor;
  if (!subjectId || (kind!=="artifact" && kind!=="checkpoint")) fail("INVALID_ARGUMENT","Invalid resource subject.");
  const actor=yield* identify(caller);
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",scope.branchId,scope.organizationId);
  if (!branch) fail("FORBIDDEN","Resource is unavailable.");
  const live=yield* historicalOrgGraph(scope.branchId);
  const permission=kind==="artifact"?"sobol:evidence:read":"sobol:history:read";
  yield* authorize(actor,branch,scope,permission,live);
  yield* publishNative(scope.branchId);
  const [position]=yield* rows("SELECT COALESCE(MAX(seq),0) AS seq FROM sobol_control_commits");
  const fixed=descriptor.readPoint.mode==="at"?descriptor.readPoint:{
    mode:"at" as const,branchId:scope.branchId,commitSeq:Number(position!.seq)};
  const {graph}=yield* graphAtCut(scope,fixed,live);
  yield* authorize(actor,branch,scope,permission,graph);
  if (kind==="artifact") {
    const artifactRef=yield* resolveArtifactResource(actor,scope,graph,subjectId);
    return yield* officeProgram(caller,"artifact.get",{scope,readPoint:fixed,args:{artifactRef}});
  }
  const [row]=yield* rows(`SELECT p.descriptor,p.root,p.extent FROM sobol_control_points p
    JOIN sobol_control_commits c ON c.operation_id=p.publication_id
    WHERE p.id=? AND p.branch=? AND c.seq<=?`,subjectId,scope.branchId,fixed.commitSeq);
  if (!row) fail("NOT_FOUND","Resource is unavailable.");
  const root=keyOf(graph,scope.rootId), selected=row.root===null?null:String(row.root);
  if (scope.extent==="self" ? root!==selected || row.extent!=="self" : !contains(graph,root,selected))
    fail("NOT_FOUND","Resource is unavailable.");
  type Point=Extract<SobolOutput<"checkpoints.list">,{data:unknown}>["data"]["items"][number];
  const checkpoint=JSON.parse(String(row.descriptor)) as Point;
  yield* authorize(actor,branch,checkpoint.scope,permission,graph);
  yield* authorize(actor,branch,checkpoint.scope,permission,live);
  // Coverage and policy come from the same domain read and SQLite snapshot.
  const out=yield* officeProgram(caller,"checkpoints.list",{scope,readPoint:fixed,args:{},page:{limit:1}});
  if (typeof out!=="object" || !out || !("coverage" in out) || !("readPoint" in out))
    fail("NOT_FOUND","Resource is unavailable.");
  return {coverage:out.coverage,readPoint:out.readPoint,data:{checkpoint}};
}

export const readOfficeSubject=(sql:SqlClient.SqlClient,caller:OfficeCaller,descriptor:ResourceDescriptor) =>
  sql.withTransaction(execute(sql,readSubject(caller,descriptor)));

export type ResourceVersion={stamp:string;version:string;position:number};

// Used by the native subscription post before acknowledgment and immediately
// before each addressed notification. No other binding sees the URI.
export function resourceVersion(sql:SqlClient.SqlClient,caller:OfficeCaller,descriptor:ResourceDescriptor,prior?:ResourceVersion) {
  return sql.withTransaction(execute(sql,(function*(){
    const {scope,readPoint,kind,subjectId}=descriptor;
    const actor=yield* identify(caller);
    function* binding() {
      const [row]=yield* rows(`SELECT a.id,a.policy,b.generation,
        COALESCE((SELECT MAX(s.seq) FROM sobol_control_commit_scopes s WHERE s.branch=b.branch),0) AS position,
        EXISTS(SELECT 1 FROM sobol_control_pending p WHERE p.branch=b.branch) AS pending
        FROM sobol_control_authority a JOIN sobol_control_branches b ON b.branch=? AND b.org=? WHERE a.singleton=1`,
        scope.branchId,scope.organizationId);
      if(!row)fail("FORBIDDEN","Resource is unavailable.");
      return {stamp:hash([row.id,actor.principal,actor.epoch,row.policy,row.generation]),
        position:Number(row.position),pending:!!row.pending};
    }
    const before=yield* binding();
    if(prior && !before.pending && before.stamp===prior.stamp && before.position===prior.position)return prior;
    const args={scope,readPoint};
    let snapshot:unknown;
    switch(kind) {
      case "state": snapshot=yield* officeProgram(caller,"organization.get",{...args,args:{}});break;
      case "attention": snapshot=yield* officeProgram(caller,"attention.list",{...args,args:{}});break;
      case "entity": snapshot=yield* officeProgram(caller,"entity.get",{...args,args:{entityId:subjectId}});break;
      case "operation": snapshot=yield* officeProgram(caller,"operation.get",{...args,args:{operationId:subjectId}});break;
      case "acceptance": snapshot=yield* officeProgram(caller,"acceptance.get",{...args,args:{acceptanceId:subjectId}});break;
      default: snapshot=yield* readSubject(caller,descriptor);
    }
    const validated=parseSobolResourcePayload({descriptor,kind,snapshot}).snapshot;
    const after=yield* binding();
    return {
      stamp:after.stamp,position:after.position,
      // Pagination cursors and publication clock positions change even when
      // no fact visible through this particular descriptor has changed.
      version:hash([validated.data,"page" in validated?validated.page.hasMore:null]),
    };
  })()));
}
