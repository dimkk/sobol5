import {expect,it,vi} from "vite-plus/test";
import {parseSobolOutput,type SobolOperation,type SobolInput} from "@t3tools/contracts/sobol-office";
import {render} from "../../test/render";
import {AcceptedTransfer} from "./Compare";
import {useState} from "react";
import {ReceiptView} from "./Action";
import type {Receipt,Scope} from "./model";

// These values use the frozen signed-review, artifact and event wire shapes.
const input={
  "coverage": {
    "stateCoverage": "complete",
    "nativeCoverage": "partial",
    "history": {
      "available": true,
      "firstCommitSeq": 1,
      "lastCommitSeq": 100,
      "timeMapping": "partial",
      "ordinalOnlyThroughCommitSeq": 40
    },
    "gaps": [
      {
        "layer": "timestamps",
        "reason": "Legacy events had no source timestamps.",
        "sinceCommitSeq": 1,
        "untilCommitSeq": 40
      }
    ]
  },
  "readPoint": {
    "branchId": "branch-main",
    "commitSeq": 100,
    "branchRevision": 20
  },
  "order": {
    "id": "order-demo",
    "originId": "origin-order",
    "title": "Проверить результат",
    "assigneeId": "matryoshka-guardian",
    "parentWorkOrderId": null,
    "status": "blocked",
    "priority": "normal",
    "criteriaRef": {
      "id": "criteria-demo",
      "digest": "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "revision": 2
    },
    "planRef": null,
    "resultRefs": [
      {
        "id": "artifact-demo",
        "digest": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
      }
    ],
    "acceptanceState": "independently_accepted"
  },
  "artifact": {
    "id": "artifact-demo",
    "digest": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "name": "result.json",
    "mediaType": "application/json",
    "sizeBytes": 512,
    "producerWorkOrderId": "order-demo",
    "createdAt": "2026-11-30T11:00:00Z",
    "acceptanceIds": [
      "acceptance-demo"
    ],
    "availability": "available",
    "linkRef": "evidence-gateway-ref"
  },
  "decision": {
    "id": "acceptance-demo",
    "reviewWorkOrderId": "review-demo",
    "producerWorkOrderId": "order-demo",
    "artifactRef": {
      "id": "artifact-demo",
      "digest": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    "criteriaRef": {
      "id": "criteria-demo",
      "digest": "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "revision": 2
    },
    "evidenceRef": {
      "id": "evidence-demo",
      "digest": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    "decision": "accepted",
    "mode": "independent",
    "reviewerIdentityRef": "principal-reviewer",
    "independence": "verified",
    "recordedAt": "2026-11-30T11:00:00Z",
    "validForReadPoint": true
  },
  "event": {
    "id": "event-95",
    "commitSeq": 95,
    "branchId": "branch-main",
    "branchRevision": 20,
    "transactionId": "00000000-0000-4000-8000-000000000095",
    "transactionIndex": 0,
    "transactionCount": 1,
    "type": "native.observed",
    "subjectId": "matryoshka-guardian",
    "recordedAt": null,
    "sourceOccurredAt": null,
    "causationRequestId": null,
    "observation": "legacy_import",
    "changedRefs": [],
    "payloadRef": null,
    "audit": {
      "actorRef": null,
      "channel": "legacy_unknown",
      "causationRequestId": null,
      "operation": null,
      "expected": null,
      "actual": null,
      "recordedAt": null
    }
  },
  "receipt": {
    "schemaVersion": "sobol.office-mcp.v1",
    "operationId": "00000000-0000-4000-8000-000000000002",
    "requestId": "00000000-0000-4000-8000-000000000032",
    "intentDigest": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "status": "succeeded",
    "commitSeq": 101,
    "branchRevision": 21,
    "resultRef": {
      "kind": "publication",
      "id": "scope-demo",
      "scope": {
        "organizationId": "org-demo",
        "branchId": "branch-main",
        "rootId": null,
        "extent": "subtree"
      },
      "commitSeq": 101,
      "branchRevision": 21,
      "digest": null
    },
    "error": null,
    "nextAction": null,
    "audit": {
      "actorRef": "principal-owner",
      "channel": "office",
      "causationRequestId": "00000000-0000-4000-8000-000000000032",
      "operation": "result.transfer",
      "expected": {
        "branchRevision": 20,
        "policyRevision": 2,
        "activationGeneration": 0
      },
      "actual": {
        "branchRevision": 20,
        "policyRevision": 2,
        "activationGeneration": 0
      },
      "recordedAt": "2026-11-30T11:00:00Z"
    },
    "phase": null
  }
} as const;
const contractScope:Scope={organizationId:"org-demo",branchId:"branch-main",rootId:null,extent:"subtree"};
const targetScope={...contractScope,branchId:"branch-alt"};
const source={scope:contractScope,readPoint:{mode:"at" as const,branchId:"branch-main",commitSeq:100}};
const version=input.order.resultRefs[0];
const decisionDigest="sha256:"+"c".repeat(64);
const expected={branchRevision:5,activationGeneration:0,policyRevision:1};

for(const valid of [true,false]) it("resolves the frozen receipt without retyping its SHA and "+(valid?"commits only after confirmation":"refuses a stale verdict"),async()=>{
  const receipt=vi.fn(),commands=vi.fn();
  const call=async<Op extends SobolOperation>(op:Op,request:SobolInput<Op>)=>{
    if(op==="result.transfer"){
      commands(request);
      const write=request as SobolInput<"result.transfer">;
      return parseSobolOutput(op,{...input.receipt,requestId:write.requestId,resultRef:{...input.receipt.resultRef,scope:targetScope},
        audit:{...input.receipt.audit,causationRequestId:write.requestId,expected:write.expected,actual:write.expected}});
    }
    expect("scope" in request && request.scope).toEqual(contractScope);
    expect("readPoint" in request && request.readPoint).toEqual(source.readPoint);
    const base={coverage:input.coverage,readPoint:input.readPoint};
    if(op==="artifact.get")return parseSobolOutput(op,{...base,data:{artifact:input.artifact}});
    if(op==="events.read"){
      const ref={id:input.decision.id,kind:"acceptance",scope:contractScope,commitSeq:95,branchRevision:20,digest:decisionDigest};
      return parseSobolOutput(op,{...base,data:{events:[{...input.event,type:"acceptance.recorded",subjectId:input.decision.id,
        observation:"domain",changedRefs:[ref]}],headCommitSeq:100,deliveredThroughCommitSeq:100},page:{nextCursor:null,hasMore:false,returned:1}});
    }
    if(op==="acceptance.get")return parseSobolOutput(op,{...base,data:{decision:{...input.decision,validForReadPoint:valid}}});
    throw Error("Unexpected operation "+op);
  };
  function TransferPanel(){
    const [saved,save]=useState<Receipt|null>(null);
    return <>
      <AcceptedTransfer call={call} scope={targetScope} source={source}
        order={{...input.order,resultRefs:[...input.order.resultRefs]}}
        artifact={version} expected={expected} onReceipt={r=>{receipt(r);save(r);}}/>
      {saved && <ReceiptView receipt={saved}/>}
    </>;
  }
  await using ui=await render(<TransferPanel/>);
  await expect.element(ui.getByRole("textbox",{name:"Отпечаток решения"})).toHaveValue(decisionDigest);
  await ui.getByRole("button",{name:"Проверить решение"}).click();
  if(!valid){
    await expect.element(ui.getByRole("alert")).toHaveTextContent("Решение не подтверждает независимую приёмку выбранной версии результата и критериев.");
    expect(commands).not.toHaveBeenCalled();
    return;
  }
  await ui.getByRole("button",{name:"Проверить команду"}).click();
  expect(commands).not.toHaveBeenCalled();
  await ui.getByRole("button",{name:"Подтвердить"}).click();
  await expect.poll(()=>commands.mock.calls.length).toBe(1);
  expect(commands).toHaveBeenCalledWith({requestId:expect.any(String),scope:targetScope,expected,args:{
    source,artifactRef:version,criteriaRef:input.order.criteriaRef,acceptanceRef:{id:input.decision.id,digest:decisionDigest},targetParentId:null,
  }});
  await expect.poll(()=>receipt.mock.calls.length).toBe(1);
  const status=ui.getByRole("status",{name:"Квитанция",exact:true});
  await expect.element(status).toBeVisible();
  expect(ui.container.querySelectorAll("section.so-receipt")).toHaveLength(1);
  const fields=status.element().querySelector("dl")!.innerText;
  expect(fields).toContain(input.receipt.operationId);
  expect(fields).toContain(input.receipt.intentDigest);
  await expect.element(ui.getByRole("button",{name:"Подтвердить"})).not.toBeInTheDocument();
});

it("reads the entire pinned source and excludes earlier rejected versions from the transfer picker",async()=>{
  const {acceptedOrders,acceptedFiles}=await import("./transferRead");
  const original={id:"old-result",digest:"sha256:"+"b".repeat(64)};
  const work={...input.order,resultRefs:[original,version]};
  const cursors:unknown[]=[];
  const call=async<Op extends SobolOperation>(op:Op,request:SobolInput<Op>)=>{
    const base={coverage:input.coverage,readPoint:input.readPoint};
    expect("readPoint" in request && request.readPoint).toEqual(source.readPoint);
    if(op==="workOrders.list"){
      const page=(request as SobolInput<"workOrders.list">).page;
      expect(page?.limit).toBe(200);
      cursors.push(page?.cursor);
      const next=!page?.cursor;
      return parseSobolOutput(op,{...base,data:{items:next?[{...work,acceptanceState:"rejected"}]:[work]},
        page:{returned:1,hasMore:next,nextCursor:next?"sealed":null}});
    }
    if(op==="artifact.get"){
      const ref=(request as SobolInput<"artifact.get">).args.artifactRef;
      return parseSobolOutput(op,{...base,data:{artifact:{...input.artifact,...ref,
        acceptanceIds:[ref.id===original.id?"old-decision":input.decision.id]}}});
    }
    if(op==="acceptance.get"){
      const id=(request as SobolInput<"acceptance.get">).args.acceptanceId;
      return parseSobolOutput(op,{...base,data:{decision:id==="old-decision"?
        {...input.decision,id,decision:"rejected",artifactRef:original}:input.decision}});
    }
    throw Error("Unexpected operation "+op);
  };
  const orders=await acceptedOrders(call,source);
  expect(cursors).toEqual([null,"sealed"]);
  expect(orders).toEqual([work]);
  expect(await acceptedFiles(call,source,orders[0]!,()=>true)).toEqual([{ref:version,name:input.artifact.name}]);
});
