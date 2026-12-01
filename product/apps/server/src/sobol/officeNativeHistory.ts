import {randomUUID} from "node:crypto";
import {historicalOrgGraph} from "./orgTime.ts";
import {rows,hash,type Program} from "./officeAuthority.ts";

// Even the offline CLI uses the same SQLite database. Dirty rows are written
// in the native transaction, disappear on rollback, and coalesce until the
// next atomic publication. There is never an intermediate native revision
// presented as a published organization snapshot.
export const nativeHistorySchema=[
  `CREATE TABLE sobol_control_commit_scopes (
    seq INTEGER NOT NULL REFERENCES sobol_control_commits(seq),branch TEXT NOT NULL REFERENCES sobol_control_branches(branch),
    rev INTEGER NOT NULL,generation INTEGER NOT NULL,subject TEXT,PRIMARY KEY(seq,branch)) STRICT`,
  "CREATE INDEX sobol_control_publication_branch ON sobol_control_commit_scopes(branch,seq)",
  `CREATE TRIGGER sobol_control_primary_publication AFTER INSERT ON sobol_control_commits
    BEGIN INSERT INTO sobol_control_commit_scopes VALUES(NEW.seq,NEW.branch,NEW.rev,NEW.generation,NEW.subject); END`,
  "INSERT INTO sobol_control_commit_scopes SELECT seq,branch,rev,generation,subject FROM sobol_control_commits",
  `CREATE TABLE sobol_control_pending (
    branch TEXT PRIMARY KEY REFERENCES sobol_org_branches(branch), fences INTEGER NOT NULL DEFAULT 0,
    legacy INTEGER NOT NULL DEFAULT 0) STRICT`,
  "INSERT INTO sobol_control_pending(branch,legacy) SELECT branch,1 FROM sobol_org_branches",
  `CREATE TRIGGER sobol_control_native_branch AFTER INSERT ON sobol_org_branches
    BEGIN INSERT INTO sobol_control_pending(branch) VALUES(NEW.branch) ON CONFLICT DO NOTHING; END`,
  `CREATE TRIGGER sobol_control_native_event AFTER INSERT ON sobol_org_events
    BEGIN INSERT INTO sobol_control_pending(branch,fences) VALUES(NEW.branch,NEW.kind IN ('pause','resume'))
    ON CONFLICT(branch) DO UPDATE SET fences=fences+excluded.fences; END`,
  `CREATE TRIGGER sobol_control_native_checkpoint AFTER INSERT ON sobol_org_points
    BEGIN INSERT INTO sobol_control_pending(branch) VALUES(NEW.branch) ON CONFLICT DO NOTHING; END`,
  `CREATE TRIGGER sobol_control_native_receipt AFTER INSERT ON sobol_org_receipts
    WHEN EXISTS(SELECT 1 FROM sobol_org_branches WHERE branch=json_extract(NEW.reply,'$.branch'))
    BEGIN INSERT INTO sobol_control_pending(branch) VALUES(json_extract(NEW.reply,'$.branch')) ON CONFLICT DO NOTHING; END`,
] as const;
export function* publishNative(branch:string,receipt?:{request:string;digest:string}):Program<void>{
  const [pending]=yield* rows("SELECT legacy,fences FROM sobol_control_pending WHERE branch=?",branch);
  if(!pending)return;
  const g=yield* historicalOrgGraph(branch);
  const [existing]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=?",branch);
  if(!existing){
    const orgs=[...g.nodes.values()].filter(n=>n.kind==="organization" && n.parent===null);
    // An imported subtree can lack its organization root. A verified
    // registered fork takes its organization identity from its source.
    const [ancestor]=yield* rows(`SELECT c.org FROM sobol_org_branches b JOIN sobol_org_points p ON p.digest=b.base
      JOIN sobol_control_branches c ON c.branch=p.branch WHERE b.branch=?`,branch);
    const org=ancestor?.org??(orgs.length===1?orgs[0]!.origin:null);
    if(!org)return;
    yield* rows("INSERT INTO sobol_control_branches(branch,org,name,creator) VALUES(?,?,?,'installation-owner')",branch,String(org),branch);
  }
  if(Number(pending.fences)>0)yield* rows("UPDATE sobol_control_branches SET generation=generation+? WHERE branch=?",Number(pending.fences),branch);
  const [meta]=yield* rows("SELECT generation,(SELECT policy FROM sobol_control_authority) AS policy FROM sobol_control_branches WHERE branch=?",branch);
  const id=randomUUID(),recordedAt=new Date().toISOString();
  const operation=pending.legacy?"legacy.observe":"native.observe";
  yield* rows(`INSERT INTO sobol_control_commits
    (branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,?,?,?,'native-writer',?,?,?,?,NULL,'coverage.changed')`,
    branch,g.at,Number(meta!.generation),Number(meta!.policy),recordedAt,receipt?.request??id,id,receipt?.digest??"sha256:"+hash([branch,g.at,id]),operation);
  yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",branch);
}
