import assert from "node:assert/strict";
import {createHash} from "node:crypto";

const group=(parent,name)=>parent.getByRole("group",{name,exact:true});
const field=(parent,name)=>parent.getByLabel(name,{exact:true});

async function nullableId(parent,name,value) {
  const block=group(parent,name);
  const target=name==="Куда поместить результат";
  const label=target?(value===null?"Вся организация":"Указать получателя"):(value===null?"Не задано":"Id");
  await field(block,"Вариант").selectOption({label});
  if (value!==null) await field(block,name).fill(value);
}
async function fixedSide(container,name,side) {
  const member=group(container,name);
  const scope=group(member,"Область");
  await field(scope,"Организация").fill(side.scope.organizationId);
  await field(scope,"Ветвь").fill(side.scope.branchId);
  await nullableId(scope,"Корень",side.scope.rootId);
  await scope.getByRole("combobox",{name:/^Охват/}).selectOption(side.scope.extent);
  const point=group(member,"readPoint");
  await field(point,"Ветвь").fill(side.readPoint.branchId);
  await field(point,"Номер фиксации").fill(String(side.readPoint.commitSeq));
}

async function visibleProjection(page,data,seq,operation,physical) {
  const heading=page.getByRole("heading",{name:operation+" · "+seq,exact:true});
  await heading.waitFor();
  const facts=heading.locator("..").locator(":scope > dl");
  // Read every displayed definition and array before comparing it to the independently
  // observed typed response. DOM values stay strings until shape and presence are checked.
  const rendered=await facts.evaluate(root=>{
    function read(node) {
      if(node.tagName==="DL") return Object.fromEntries([...node.children].map(pair=>[
        pair.querySelector(":scope > dt").innerText,read(pair.querySelector(":scope > dd").firstElementChild)]));
      if(node.tagName==="OL") return [...node.children].map(item=>read(item.firstElementChild));
      return node.innerText;
    }
    return read(root);
  });
  function display(value) {
    if(value===null) return "—";
    if(Array.isArray(value)) return value.length?value.map(display):"Нет записей";
    if(typeof value==="object") return Object.fromEntries(Object.entries(value).map(([k,v])=>[k,display(v)]));
    return String(value);
  }
  assert.deepEqual(rendered,display(data));
  const serialized=JSON.stringify(rendered);
  if (operation==="branches.list") physical.visibleProjectionJson=serialized;
  return createHash("sha256").update(serialized).digest("hex");
}

export async function experimentOfficeCommand({page,operation,payload,openBoard,stage,observeQuery,physical}) {
  const button=name=>page.getByRole("button",{name,exact:true});
  const args=payload.args;
  if (operation==="compare" || operation==="branches.list") {
    await openBoard(payload.scope,{cut:payload.readPoint.commitSeq});
    await button("Запросы").click();
    await page.getByRole("combobox",{name:/^Запрос/}).selectOption(operation);
    const form=page.locator("form").filter({has:button("Прочитать")});
    if (operation==="compare") {
      await fixedSide(form,"left",args.left);
      await fixedSide(form,"right",args.right);
      const dimensions=group(form,"dimensions");
      for(let index=0;index<args.dimensions.length;index++) {
        const slots=dimensions.getByRole("combobox");
        if(await slots.count()===index) await dimensions.getByRole("button",{name:"Добавить строку",exact:true}).click();
        await slots.nth(index).selectOption(args.dimensions[index]);
      }
    }
    const result=await observeQuery(()=>button("Прочитать").click());
    physical.visibleResultSha256=await visibleProjection(page,result.data,payload.readPoint.commitSeq,operation,physical);
    physical.visibleQueryResult=true;
    return result;
  }
  assert.equal(operation,"result.transfer");
  await openBoard(payload.scope);
  await button("Управление").click();
  await page.getByLabel("Операция",{exact:true}).selectOption(operation);
  const form=page.locator("form").filter({has:button("Проверить команду")});
  await fixedSide(form,"Источник результата",args.source);
  for (const [label,ref] of [["Версия результата",args.artifactRef],["Решение о приёмке",args.acceptanceRef],["Версия критериев",args.criteriaRef]]) {
    const block=group(form,label);
    await field(block,"Идентификатор").fill(ref.id);
    await field(block,"SHA-256").fill(ref.digest);
    if (ref.revision!==undefined) await field(block,"Ревизия").fill(String(ref.revision));
  }
  await nullableId(form,"Куда поместить результат",args.targetParentId);
  return stage();
}
