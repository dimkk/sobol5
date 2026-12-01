import assert from "node:assert/strict";
import {createHash} from "node:crypto";

async function fillRef(group, reference) {
  await group.getByRole("textbox", {name:"Идентификатор", exact:true}).fill(reference.id);
  await group.getByRole("textbox", {name:"SHA-256", exact:true}).fill(reference.digest);
}

export async function transferOfficeCommand({page, operation, payload, openBoard, stage, observeQuery, physical}) {
  const button = (scope, name) => scope.getByRole("button", {name, exact:true});
  const group = (scope, name) => scope.getByRole("group", {name, exact:true});
  const {args} = payload;
  if (operation === "operation.get") {
    await openBoard(payload.scope, {cut:payload.readPoint.commitSeq});
    await button(page, "Запросы").click();
    await page.getByRole("combobox", {name:/^Запрос/}).selectOption(operation);
    const form = page.locator("form").filter({has:button(page,"Прочитать")});
    await form.getByRole("checkbox", {name:"Указать requestId", exact:true}).check();
    await form.getByRole("textbox", {name:"requestId", exact:true}).fill(args.requestId);
    const result = await observeQuery(() => button(form, "Прочитать").click());
    const receipt = result.data.receipt;
    // Keep the actual visible reply, including a different returned receipt.
    // The receiving host compares it with the original after saving the wire result.
    const answer = page.locator("section").filter({has:page.getByRole("heading", {
      name:operation+" · "+payload.readPoint.commitSeq, exact:true})}).last();
    await answer.getByText(receipt.operationId, {exact:true}).first().waitFor();
    await answer.getByText(receipt.intentDigest, {exact:true}).first().waitFor();
    physical.visibleQueryResult = true;
    physical.visibleResultSha256 = createHash("sha256").update(await answer.innerText()).digest("hex");
    return result;
  }

  await openBoard(payload.scope);
  await button(page, "Управление").click();
  await page.getByLabel("Операция", {exact:true}).selectOption(operation);
  const form = group(page, "Параметры");
  switch (operation) {
    case "state.export":
      await fillRef(group(form,"Контрольная точка"), args.checkpointRef);
      break;
    case "state.restore":
      await fillRef(group(form,"manifestRef"), args.manifestRef);
      await form.getByRole("textbox", {name:"expectedManifestDigest", exact:true}).fill(args.expectedManifestDigest);
      await form.getByRole("textbox", {name:"Название", exact:true}).fill(args.name);
      break;
    case "decision.record": {
      await form.getByRole("textbox", {name:"decisionRequestId", exact:true}).fill(args.decisionRequestId);
      await form.getByRole("combobox", {name:/^decision(?:\s|$)/}).selectOption(args.decision);
      await form.getByRole("textbox", {name:"Обоснование", exact:true}).fill(args.rationale);
      assert.equal(args.deferUntil, null);
      const refs = group(form, "Подтверждения");
      for (const [index, ref] of args.evidenceRefs.entries()) {
        await button(refs,"Добавить строку").click();
        await fillRef(group(refs,String(index+1)),ref);
      }
      break;
    }
    default:
      throw Error("Unimplemented frozen transfer action "+operation);
  }
  return stage();
}
