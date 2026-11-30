import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {DatabaseSync} from "node:sqlite";
import test from "node:test";
import {officeNativePlanSchema} from "./officeNativePlanSchema.ts";
import {authorizeWorkerPlan} from "./officeWorkerCapture.ts";
import {runOrg} from "./orgTime.ts";

test("a pre-plan screenshot requires the last admitted native POST, the signed prior plan and that producer",()=>{
  const db=new DatabaseSync(":memory:");
  try {
    db.exec(`CREATE TABLE sobol_control_native_orders(thread TEXT PRIMARY KEY);
      CREATE TABLE sobol_control_native_physical(attempt TEXT PRIMARY KEY,turn_attempt TEXT,session_id TEXT,work_order_id TEXT,kind TEXT);
      INSERT INTO sobol_control_native_orders VALUES('original'),('repair'),('neighbor');`);
    for(const statement of officeNativePlanSchema)db.exec(statement);
    const body=JSON.stringify({steps:[{text:"Original plan",verify:"Read it back"}]});
    const sha=createHash("sha256").update(body).digest("hex");
    const job={thread:"repair",previous_thread:"original",order_id:"order",attempt:"turn",native_session:"session"};
    const report=JSON.stringify({body:{binding:{workOrderId:"order",plan:sha}}});
    const live={revision:1,digest:"sha256:"+sha};
    const capture=(c="request-1",kind:"report"|"screenshot"="screenshot",j=job,r=report,g=live)=>
      runOrg(db,null,authorizeWorkerPlan(j,kind,c,r,g));
    const snap=db.prepare("INSERT INTO sobol_control_plan_snapshots VALUES(?,?,?,?,?)");
    const version=db.prepare("INSERT INTO sobol_control_plan_versions VALUES(?,?,?,?,?,?,?,?)");
    snap.run("original","initial",0,null,null);
    version.run("original","initial","tool-1","order",1,sha,body,"plan-1");
    assert.throws(()=>capture(),/Invalid native worker binding/);
    snap.run("repair","request-1",1,sha,body);
    db.exec("INSERT INTO sobol_control_native_physical VALUES('post-1','turn','session','order','primary')");
    db.exec("INSERT INTO sobol_control_native_plan_posts VALUES('post-1','repair','request-1')");
    assert.doesNotThrow(()=>capture());
    assert.throws(()=>capture("request-1","report"),/Invalid native worker binding/);
    assert.throws(()=>capture("stranger"),/Invalid native worker binding/);
    for(const field of ["thread","previous_thread","order_id","attempt","native_session"])
      assert.throws(()=>capture("request-1","screenshot",{...job,[field]:"neighbor"}),/Invalid native worker binding/);
    assert.throws(()=>capture("request-1","screenshot",job,JSON.stringify({body:{binding:{workOrderId:"other",plan:sha}}})),/Invalid native worker binding/);
    assert.throws(()=>capture("request-1","screenshot",job,JSON.stringify({body:{binding:{workOrderId:"order",plan:"0".repeat(64)}}})),/Invalid native worker binding/);
    assert.throws(()=>capture("request-1","screenshot",job,report,{...live,revision:2}),/Invalid native worker binding/);
    assert.throws(()=>capture("request-1","screenshot",job,report,{...live,digest:"sha256:"+"0".repeat(64)}),/Invalid native worker binding/);
    db.exec("INSERT INTO sobol_control_native_physical VALUES('post-2','turn','session','order','primary')");
    assert.throws(()=>capture(),/Invalid native worker binding/);
    snap.run("repair","request-2",1,sha,body);
    db.exec("INSERT INTO sobol_control_native_plan_posts VALUES('post-2','repair','request-2')");
    assert.throws(()=>capture(),/Invalid native worker binding/);
    assert.doesNotThrow(()=>capture("request-2"));
    version.run("repair","request-2","tool-2","order",2,"1".repeat(64),"{}","plan-2");
    assert.doesNotThrow(()=>capture("request-2","report"));
  } finally {db.close();}
});
