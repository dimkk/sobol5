import {test} from "node:test";
import assert from "node:assert/strict";
import { eligibleReturn } from "./officeAutomaticRepair.ts";

test("a signed rejection can trigger a local return only under active installation oversight", () => {
  const whole = {branchId:"branch",organizationId:"org",rootId:null,extent:"subtree" as const};
  for (const mode of ["ACTIVE","FLAG_ONLY","OFF"]) {
    for (const owner of [true,false]) {
      for (const channel of ["office","mcp"]) {
        for (const verdict of ["accepted","rejected"]) {
          for (const scope of [whole,{...whole,rootId:"review"},{...whole,extent:"self" as const}]) {
            assert.equal(eligibleReturn(mode,owner,channel,scope,verdict),
              mode==="ACTIVE" && owner && channel==="office" && verdict==="rejected" && scope===whole);
          }
        }
      }
    }
  }
});
