import {createHash} from "node:crypto";
import {canonicalSobolIntent,parseSobolInput} from "@t3tools/contracts/sobol-office";
import {fail,hash,identify,rows,type Actor,type OfficeCaller,type Program} from "./officeAuthority.ts";

export const bootstrapPermitSchema=[
  `CREATE TABLE sobol_control_bootstrap_permits (
    request TEXT PRIMARY KEY, digest TEXT NOT NULL, recipient TEXT NOT NULL, issuer TEXT NOT NULL,
    expires_at INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)),
    operation TEXT UNIQUE REFERENCES sobol_control_commits(operation_id)
  ) STRICT`,
  `CREATE TRIGGER sobol_bootstrap_no_replace BEFORE INSERT ON sobol_control_bootstrap_permits
    WHEN EXISTS(SELECT 1 FROM sobol_control_bootstrap_permits WHERE request=NEW.request)
    BEGIN SELECT RAISE(ABORT,'immutable bootstrap approval'); END`,
  `CREATE TRIGGER sobol_bootstrap_immutable BEFORE UPDATE ON sobol_control_bootstrap_permits
    WHEN NEW.request!=OLD.request OR NEW.digest!=OLD.digest OR NEW.issuer!=OLD.issuer OR NEW.recipient!=OLD.recipient
      OR NEW.expires_at!=OLD.expires_at OR NEW.revoked<OLD.revoked OR (OLD.operation IS NOT NULL AND OLD.operation IS NOT NEW.operation)
    BEGIN SELECT RAISE(ABORT,'immutable bootstrap approval'); END`,
  `CREATE TRIGGER sobol_bootstrap_no_delete BEFORE DELETE ON sobol_control_bootstrap_permits
    BEGIN SELECT RAISE(ABORT,'immutable bootstrap approval'); END`,
] as const;

export function bootstrapDigest(input:unknown) {
  const intent=parseSobolInput("organization.create",input);
  return "sha256:"+createHash("sha256").update(canonicalSobolIntent("organization.create",intent)).digest("hex");
}

export function* provisionBootstrap(ownerSession:string,command:Record<string,unknown>):Program<unknown>{
  if(!["control.approveBootstrap","control.revokeBootstrap"].includes(String(command.op)) ||
     Object.keys(command).sort().join(",")!=="input,op,targetSessionId" || typeof command.targetSessionId!=="string" ||
     !command.targetSessionId || command.targetSessionId.length>192)
    fail("INVALID_ARGUMENT","A specific MCP session and one closed bootstrap intent are required.");
  const intent=parseSobolInput("organization.create",command.input),digest=bootstrapDigest(intent);
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const issuer=yield* identify({channel:"office",sessionId:ownerSession});
  if(!issuer.owner)fail("FORBIDDEN","Installation owner approval is required.");
  const recipient="session:"+hash(command.targetSessionId);
  const [prior]=yield* rows("SELECT * FROM sobol_control_bootstrap_permits WHERE request=?",intent.requestId);
  if(prior&&(prior.recipient!==recipient||prior.digest!==digest||prior.issuer!==issuer.principal))
    fail("IDEMPOTENCY_CONFLICT","This bootstrap request already names a different recipient or intent.");
  if(command.op==="control.revokeBootstrap"){
    if(!prior)fail("NOT_FOUND","No matching bootstrap permit.");
    yield* rows("UPDATE sobol_control_bootstrap_permits SET revoked=1 WHERE request=?",intent.requestId);
  }else if(!prior){
    const [policy]=yield* rows("SELECT policy FROM sobol_control_authority WHERE singleton=1");
    if(intent.expected.policyRevision!==policy?.policy)fail("POLICY_CHANGED","Bootstrap policy changed.");
    const [subject]=yield* rows(`SELECT 1 FROM auth_sessions WHERE session_id=? AND subject='mcp-client'
      AND revoked_at IS NULL AND julianday(expires_at)>julianday('now')
      AND EXISTS(SELECT 1 FROM json_each(scopes) WHERE value='orchestration:operate')`,command.targetSessionId);
    if(!subject)fail("FORBIDDEN","The recipient must be a live, writable native MCP client.");
    if((yield* rows("SELECT 1 FROM sobol_control_commits WHERE principal IN (?,?) AND request=?",issuer.principal,recipient,intent.requestId)).length)
      fail("IDEMPOTENCY_CONFLICT","Bootstrap request already executed.");
    yield* rows("INSERT INTO sobol_control_bootstrap_permits(request,digest,recipient,issuer,expires_at) VALUES(?,?,?,?,unixepoch()+600)",
      intent.requestId,digest,recipient,issuer.principal);
  }
  const [state]=yield* rows("SELECT request,digest,recipient,issuer,expires_at AS expiresAt,revoked,operation FROM sobol_control_bootstrap_permits WHERE request=?",intent.requestId);
  return state;
}

export function* bootstrapPermit(actor:Actor,caller:OfficeCaller,input:unknown){
  // Historical databases running the pure generator can predate the optional grant.
  const [table]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_bootstrap_permits'");
  if(!table){
    if(!actor.owner)fail("FORBIDDEN","Installation owner is required.");
    return null;
  }
  const intent=parseSobolInput("organization.create",input);
  const [permit]=yield* rows("SELECT *,expires_at>unixepoch() AS live FROM sobol_control_bootstrap_permits WHERE request=?",intent.requestId);
  if(!permit){
    if(!actor.owner)fail("FORBIDDEN","A specific installation owner bootstrap approval is required.");
    return null;
  }
  if(!actor.owner && (caller.channel!=="mcp" || !("sessionId" in caller) || !actor.write ||
       permit.recipient!==actor.principal || permit.revoked || !permit.live))
    fail("FORBIDDEN","This MCP session has no current approval for this bootstrap request.");
  if(permit.digest!==bootstrapDigest(intent))fail("IDEMPOTENCY_CONFLICT","Bootstrap intent differs from its owner approval.");
  return permit;
}
