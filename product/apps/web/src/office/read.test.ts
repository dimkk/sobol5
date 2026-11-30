import { expect, it } from "vite-plus/test";
import { collectPages } from "./read";
import type { SobolInput } from "@t3tools/contracts/sobol-office";

const input: SobolInput<"organization.get"> = {
  scope: {organizationId:"org",branchId:"branch",rootId:null,extent:"subtree"},
  readPoint:{mode:"live"},args:{includeInactive:true},page:{limit:200},
};
const first = {
  rows: Array.from({length:200},(_,i)=>i),
  readPoint:{branchId:"branch",commitSeq:35},
  page:{hasMore:true,nextCursor:"sealed"},
};

it("reads a live cursor with the original signed page size and presents 201 of 260 rows",async()=>{
  let calls=0;
  const result=await collectPages(first,input,201,async request=>{
    calls++;
    expect(request).toEqual({...input,page:{limit:200,cursor:"sealed"}});
    return {rows:Array.from({length:60},(_,i)=>200+i),readPoint:first.readPoint,page:{hasMore:false,nextCursor:null}};
  },()=>true);
  expect(calls).toBe(1);
  expect(result).toEqual({rows:Array.from({length:201},(_,i)=>i),more:true});
});
it("discards a completed second page after the selection changed mid-read",async()=>{
  let active=true;
  await expect(collectPages(first,input,201,async()=>{
    active=false;
    return {rows:[200],readPoint:first.readPoint,page:{hasMore:false,nextCursor:null}};
  },()=>active)).rejects.toThrow("Scope changed");
});
it("rejects mixed fixed cuts and a repeated cursor",async()=>{
  await expect(collectPages(first,input,201,async()=>({...first,rows:[200],readPoint:{branchId:"branch",commitSeq:36}}),()=>true)).rejects.toThrow("Сменился срез");
  await expect(collectPages(first,input,400,async()=>({...first,rows:[]}),()=>true)).rejects.toThrow("курсор");
});
