// Deterministic worker for the published synthetic XHTML register.
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";

const input = readFileSync("evidence.xhtml");
const { subject, period } = JSON.parse(readFileSync("case.json", "utf8"));
const { confirmation } = JSON.parse(readFileSync("policy.json", "utf8"));
if (!["signed", "latest-support"].includes(confirmation)) throw Error("Unsupported evidence policy");
const sha256 = createHash("sha256").update(input).digest("hex");
const args = process.argv.slice(2);
if (args.length && (args.length !== 3 || args[0] !== "--expect" || args[1] !== confirmation || args[2] !== sha256)) {
  throw Error("Evidence source or policy differs from the authorized report stage");
}
const table = /<tbody>([\s\S]*?)<\/tbody>/.exec(input.toString("utf8"));
if (!table) throw Error("Synthetic evidence table missing");
// This fixture format has six plain text cells and an ASCII row identifier.
const records=[];
for (const line of table[1].trim().split(/\r?\n/)) {
  const row = /^<tr id="([A-Za-z0-9_-]+)">((?:<td>[^<>&]*<\/td>){6})<\/tr>$/.exec(line.trim());
  if (!row) throw Error("Unsupported synthetic source row");
  const [id, owner, when, placement, kind, quantity] = [...row[2].matchAll(/<td>([^<>&]*)<\/td>/g)].map(c => c[1]);
  if (id!==row[1] || records.some(r=>r.id===id) || !/^\d+$/.test(quantity)) throw Error("Invalid evidence row");
  records.push({id,owner,when,placement,kind,units:Number(quantity)});
}
const applicable = records.filter(r=>r.owner===subject && r.when===period);
const ordered = applicable.filter(r=>r.kind==="order").sort((a,b)=>a.placement.localeCompare(b.placement));
if (!ordered.length || new Set(ordered.map(r=>r.placement)).size!==ordered.length) throw Error("Invalid order population");
const csv = (v) => '"' + String(v).replaceAll('"','""') + '"';
const xml = (v) => String(v).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;");
const data = ordered.map(order => {
  const rows = applicable.filter(r=>r.placement===order.placement);
  const claim = rows.find(r=>r.kind==="claim");
  const cited = confirmation==="signed" ? rows.find(r=>r.kind==="signed") : rows.findLast(r=>r.kind==="draft") ?? rows.find(r=>r.kind==="signed");
  if (!claim || !cited) throw Error("Missing referenced evidence");
  return {order,claim,cited,gap:order.units-cited.units};
});
const sum = name=>data.reduce((n,r)=>n+r[name].units,0);
const gaps=data.filter(row=>row.gap>0);
if (sum("order")<=0 || (confirmation==="signed" && gaps.length!==1)) throw Error("Outside the one-outstanding-placement reporting profile");
const gap=gaps[0]??data.at(-1);
const span=(id,value)=>'<span id="'+id+'">'+xml(value)+'</span>';
const headers="subject,period,placement,ordered,declared,confirmed,source_sha256,order_locator,claim_locator,confirmed_locator";
const annex=data.map(({order,claim,cited})=>[subject,period,order.placement,order.units,claim.units,cited.units,sha256,
  ...[order,claim,cited].map(r=>"evidence.xhtml#"+r.id)].map(csv).join(","));
const statement=gap.gap>0 ? ' unit still unsupported by signed evidence. Request a signed record for the outstanding unit.' : ' units outstanding. The reported delivery is fully evidenced.';
const xhtml=[
 '<html xmlns="http://www.w3.org/1999/xhtml" lang="en"><head><title>Service coverage review</title></head><body>',
 '<h1>Coverage review for '+span("subject",subject)+'</h1>',
 '<p>Reporting period '+span("period",period)+'.</p>',
 '<p>The provider declared '+span("declared",sum("claim"))+' units against '+span("ordered",sum("order"))+' ordered. Signed records confirm '+span("confirmed",sum("cited"))+' units, or '+span("percentage",Math.round(100*sum("cited")/sum("order"))+"%")+' of the order.</p>',
 '<p id="open">'+span("gap-placement",gap.order.placement)+' has '+span("gap-units",gap.gap)+statement+'</p>',
 '<p><a href="annex.csv">Evidence and calculations by placement</a></p></body></html>'
].join("\n")+"\n";
mkdirSync("product",{recursive:true});
const files={"annex.csv":[headers,...annex,""].join("\n"),"conclusion.xhtml":xhtml};
const sealed={};
for(const [name,contents] of Object.entries(files)){
  const temp=".audit-"+name+".new";
  writeFileSync(temp,contents);
  renameSync(temp,"product/"+name);
  sealed[name]=createHash("sha256").update(contents).digest("hex");
}
writeFileSync(".audit-ready.new",JSON.stringify(sealed));
renameSync(".audit-ready.new",".audit-ready.json");
console.log(JSON.stringify({source:sha256,placementCount:data.length,policy:confirmation}));
