// Invoke the same typed parsers called by Office and MCP, preserving each returned value or typed error.
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const repo = resolve(process.argv[2]);
const parserPath = "product/packages/contracts/src/sobol-office";
const parser = await import(pathToFileURL(resolve(repo, parserPath, "index.ts")));
const git = (ref) => execFileSync("git", ["-C", repo, "rev-parse", ref], {encoding:"utf8"}).trim();
const fixture = (name) => JSON.parse(readFileSync(resolve(repo,
  "platform/greenfield/qualification/handoff2/contracts/fixtures", name + ".json"), "utf8"));
const parse = {
  request: ({operation,input}) => parser.parseSobolInput(operation,input),
  response: ({operation,output}) => parser.parseSobolOutput(operation,output),
  stream: parser.parseSobolStreamMessage,
  resource: parser.parseSobolResourceRead,
  resourceSubscribe: (value) => parser.parseSobolWire("LegacyResourceSubscribeInput",value),
  wire: ({schema,value}) => parser.parseSobolWire(schema,value),
};
const rows = [];
function exercise(id,target,payload) {
  let observed;
  try {
    observed = {returned:parse[target](payload)};
  } catch (error) {
    if (!(error instanceof parser.SobolContractError)) throw error;
    observed = {name:error.name,code:error.code};
  }
  rows.push({id,target,payload,observed});
}
for (const [target,file,field] of [["request","requests.valid","input"],["response","responses.valid","output"]]) {
  for (const {name,payload} of fixture(file)) {
    exercise(target + "/valid/" + name,target,payload);
    const changed = structuredClone(payload);
    changed[field].unexpectedClosedField = true;
    exercise(target + "/closed/" + name,target,changed);
  }
}
for (const {target,name,payload} of fixture("negative")) exercise("negative/" + name,target,payload);
console.log(JSON.stringify({format:"sobol.native-contract-observations.v1",source:git("HEAD"),
  parserTree:git("HEAD:" + parserPath),node: createHash("sha256").update(readFileSync(process.execPath)).digest("hex"),
  operations:parser.sobolOperations.map(x=>x.operation),rows}));
