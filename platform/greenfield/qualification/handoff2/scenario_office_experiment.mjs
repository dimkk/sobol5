import assert from "node:assert/strict";

/** Submit the selected result at the declared historical source cut in the real typed form. */
export async function experimentOfficeCommand({page,operation,payload,openBoard,stage}) {
  assert.equal(operation,"result.transfer");
  await openBoard(payload.scope);
  const button=name=>page.getByRole("button",{name,exact:true});
  await button("Управление").click();
  await page.getByLabel("Операция",{exact:true}).selectOption(operation);
  const form=page.locator("form").filter({has:button("Проверить команду")});
  const group=(parent,name)=>parent.getByRole("group",{name,exact:true});
  const field=(parent,name)=>parent.getByLabel(name,{exact:true});
  const args=payload.args;
  const source=group(form,"source");
  const scope=group(source,"Область");
  await field(scope,"Организация").fill(args.source.scope.organizationId);
  await field(scope,"Ветвь").fill(args.source.scope.branchId);
  async function nullableId(parent,name,value) {
    const block=group(parent,name);
    await field(block,"Вариант").selectOption({label:value===null?"Не задано":"Id"});
    if (value!==null) await field(block,name).fill(value);
  }
  await nullableId(scope,"Корень",args.source.scope.rootId);
  // Enum controls have nested labels in older installed kits; match the actual displayed label text.
  await scope.getByRole("combobox",{name:/^Охват/}).selectOption(args.source.scope.extent);
  const readPoint=group(source,"readPoint");
  await field(readPoint,"Ветвь").fill(args.source.readPoint.branchId);
  await field(readPoint,"Номер фиксации").fill(String(args.source.readPoint.commitSeq));
  for (const [label,ref] of [["Версия результата",args.artifactRef],["acceptanceRef",args.acceptanceRef],["Версия критериев",args.criteriaRef]]) {
    const block=group(form,label);
    await field(block,"Идентификатор").fill(ref.id);
    await field(block,"SHA-256").fill(ref.digest);
    if (ref.revision!==undefined) await field(block,"Ревизия").fill(String(ref.revision));
  }
  await nullableId(form,"targetParentId",args.targetParentId);
  return stage();
}
