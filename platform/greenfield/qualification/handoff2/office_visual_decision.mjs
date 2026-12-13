import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {mkdir,writeFile} from "node:fs/promises";
import {join} from "node:path";

/** Read and stage real accepted source evidence in the installed app. No mutation is confirmed here. */
export async function captureOfficeDecision({browser,context,origin,targetScope,sourceScope,workOrderId,artifactRef,acceptanceRef,
  reviewerIdentityRef,outputDirectory}){
  assert(sourceScope.organizationId===targetScope.organizationId&&sourceScope.branchId!==targetScope.branchId);
  await mkdir(outputDirectory,{recursive:true});
  const independent=await browser.newContext({storageState:await context.storageState(),viewport:{width:1440,height:900},deviceScaleFactor:1});
  const page=await independent.newPage(),shots=[];
  const receipt={schemaVersion:"sobol.office-visual-decision.v1",reviewStatus:"awaiting-independent-visual-review",sourceScope,targetScope,
    workOrderId,artifactRef,acceptanceRef,reviewerIdentityRef,shots,comparison:null};
  async function shot(name,locator){
    await locator.scrollIntoViewIfNeeded();
    const file=name+".png",image=await page.screenshot({path:join(outputDirectory,file),animations:"disabled"});
    shots.push({name,file,bytes:image.length,sha256:createHash("sha256").update(image).digest("hex"),visibleText:(await locator.innerText()).slice(0,1400)});
  }
  try{
    const target=new URL("/office/"+encodeURIComponent(targetScope.organizationId),origin);
    target.searchParams.set("branch",targetScope.branchId);if(targetScope.rootId)target.searchParams.set("root",targetScope.rootId);
    target.searchParams.set("view","table");await page.goto(target.href);
    const button=name=>page.getByRole("button",{name,exact:true});
    await button("Ветви").click();await page.getByLabel("Источник результата",{exact:true}).selectOption(sourceScope.branchId);
    await button("Сравнить ветви").click();
    const cuts=page.getByRole("heading",{name:/Две фиксированные точки/});await cuts.waitFor();
    receipt.comparison={fixedCuts:await cuts.innerText(),ancestor:await page.getByText(/^Общий предок ·/).innerText()};
    await shot("compare-provenance",cuts);
    await page.getByText("Сопоставимость ресурсов и контекста",{exact:true}).click();
    const resource=page.getByRole("heading",{name:"Назначение · приращение"});
    await resource.waitFor();await page.getByRole("heading",{name:"Источник · приращение",exact:true}).waitFor();
    await shot("compare-cost-split",resource);
    await page.getByLabel("Принятое поручение",{exact:true}).selectOption(workOrderId);
    await page.getByLabel("Артефакт",{exact:true}).selectOption(artifactRef.id);
    const fromLog=page.getByLabel("Решение из журнала источника",{exact:true});
    await fromLog.selectOption(acceptanceRef.id,{timeout:15000});
    const proof=page.getByText("Реквизиты решения",{exact:true});
    await proof.click();
    assert.equal(await page.getByLabel("Идентификатор решения",{exact:true}).inputValue(),acceptanceRef.id);
    assert.equal(await page.getByLabel("Отпечаток решения",{exact:true}).inputValue(),acceptanceRef.digest);
    await proof.click();
    await button("Проверить решение").click();
    await page.getByText("Реквизиты приёмки",{exact:true}).click();
    const reviewer=page.getByText("Независимый приёмщик · "+reviewerIdentityRef,{exact:true});
    await reviewer.waitFor();await shot("independent-review",reviewer);
    await button("Проверить команду").last().click();
    const confirm=button("Подтвердить").last();await confirm.waitFor();
    await shot("staged-transfer",confirm);
    return receipt;
  }finally{
    await writeFile(join(outputDirectory,"office-visual-decision.json"),JSON.stringify(receipt,null,2)+"\n");
    await independent.close();
  }
}
