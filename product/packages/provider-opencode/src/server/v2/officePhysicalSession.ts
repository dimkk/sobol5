import { createHash, generateKeyPairSync, randomUUID, sign } from "node:crypto";
import { mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const protocol = "sobol.native-physical.v1";
type Managed = { bearer: string; workOrderId: string; generation: number; maxWallMs?: number; managedWorkPlan?: true; workerCapture?: true; officeMcpServer?: string; model: string; turnAttempt: string; endpoint: string };
type RecordMode = "managed" | "ordinary";

export function newOfficePhysicalChannel() {
  const directory=mkdtempSync(join(tmpdir(),"t3-opencode-control-"));
  const { privateKey,publicKey }=generateKeyPairSync("ed25519");
  const classes=new Map<string,RecordMode>();
  return {
    env: {
      SOBOL_NATIVE_ADMISSION_DIR:directory,
      SOBOL_NATIVE_ADMISSION_PUBLIC_KEY:publicKey.export({format:"der",type:"spki"}).toString("base64"),
    },
    bind(rootSession:string, managed?:Managed) {
      const mode = managed ? "managed" : "ordinary";
      if (classes.has(rootSession) && classes.get(rootSession)!==mode)
        throw new Error("Native session funding class changed.");
      if (managed) {
        let ready: { protocol?: string };
        try { ready = JSON.parse(readFileSync(join(directory,"ready.json"),"utf8")); }
        catch { throw new Error("The owned OpenCode engine did not advertise physical dispatch admission."); }
        if (ready.protocol!==protocol) throw new Error("Unsupported physical dispatch admission protocol.");
      }
      const body = JSON.stringify({protocol,mode,rootSession,...managed});
      const signature = sign(null,Buffer.from(body),privateKey).toString("base64");
      const temp=join(directory,randomUUID());
      try {
        writeFileSync(temp,JSON.stringify({body,signature}),{mode:0o600,flag:"wx"});
        renameSync(temp,join(directory,"session-"+createHash("sha256").update(rootSession).digest("hex")+".json"));
      } finally { rmSync(temp,{force:true}); }
      classes.set(rootSession,mode);
    },
    close() { rmSync(directory,{recursive:true,force:true}); },
  };
}

export type OfficePhysicalChannel = ReturnType<typeof newOfficePhysicalChannel>;
