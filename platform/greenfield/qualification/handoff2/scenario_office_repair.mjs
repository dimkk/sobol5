// Interact only with the schema-rendered Office form. The shared stage() also
// compares the visible confirmation to the complete requested native payload.
const labels = {
  args: "Параметры", name: "Название", title: "Заголовок", description: "Описание", reason: "Причина",
  initialState: "Начальное состояние", advisorDefinitionRef: "Определение советника", id: "Идентификатор",
  digest: "SHA-256", kind: "Тип", assigneeId: "Исполнитель", parentWorkOrderId: "Родительское поручение",
  priority: "Приоритет", criteria: "Критерии приёмки", draft: "Проект критериев", items: "Критерии",
  verification: "Проверка", instruction: "Инструкция", required: "Обязательно", newParentId: "Новый родитель",
}
const caption = key => labels[key] ?? key
const literal = text => {
  if (text.includes("'")) throw new Error("Unsupported Office field caption")
  return "'" + text + "'"
}

async function edit(box, key, value) {
  const label = literal(caption(key))
  const fields = box.locator("xpath=./fieldset[legend=" + label + "]")
  if (await fields.count()) {
    const branch = fields.locator("xpath=./select")
    if (await branch.count()) {
      const choices = await branch.locator("option").allTextContents()
      let selected
      if (value === null) selected = choices.find(x => x === "Не задано" || x === "null")
      else {
        const discriminator = typeof value === "object" ? value.action ?? value.kind ?? value.mode : undefined
        const eligible = choices.filter(x => x !== "Не задано" && x !== "null")
        selected = eligible.find(x => x === discriminator) ??
          (eligible.length === 1 ? eligible[0] : eligible.find(x => x === typeof value))
      }
      if (!selected) throw new Error("Office schema has no variant for " + key)
      await branch.selectOption({label:selected})
      if (value !== null) await edit(fields, key, value)
      return
    }
    if (Array.isArray(value)) {
      const add = fields.getByRole("button", {name:"Добавить строку", exact:true})
      while (await fields.locator("xpath=./div").count() < value.length) await add.click()
      if (await fields.locator("xpath=./div").count() !== value.length) throw new Error("Unexpected Office array size")
      for (const [i, item] of value.entries()) await edit(fields.locator("xpath=./div").nth(i), String(i+1), item)
      return
    }
    if (value === null || typeof value !== "object") throw new Error("Expected Office object " + key)
    for (const [child, childValue] of Object.entries(value)) {
      const name = literal(caption(child))
      const slot = fields.locator("xpath=./div[fieldset/legend=" + name +
        " or label[normalize-space(text()[normalize-space()][1])=" + name + "] or p[starts-with(.,concat(" + name + ",' · '))]" +
        " or label[normalize-space(text()[normalize-space()][1])=concat('Указать '," + name + ")]]")
      if (await slot.count() !== 1) throw new Error("Missing or ambiguous Office field " + child)
      const optional = slot.getByRole("checkbox", {name:"Указать " + caption(child),exact:true})
      if (await optional.count()) await optional.check()
      await edit(slot, child, childValue)
    }
    return
  }
  const input = box.locator("xpath=./label[normalize-space(text()[normalize-space()][1])=" + label + "]/*[self::input or self::select]")
  if (await input.count() === 1) {
    if (typeof value === "boolean") await input.setChecked(value)
    else if (await input.evaluate(e=>e.tagName === "SELECT")) await input.selectOption({label:String(value)})
    else await input.fill(String(value))
    return
  }
  const constant = box.locator("xpath=./p[normalize-space(.)=" + literal(caption(key) + " · " + value) + "]")
  if (await constant.count() !== 1) throw new Error("Missing Office control or constant " + key)
}

export async function repairOfficeCommand({page,origin,stepId,operation,payload,openBoard,stage,observeQuery}) {
  if (operation === "organization.get" || operation === "capabilities.get") {
    const {scope,readPoint} = payload
    return observeQuery(()=>openBoard(scope,{cut:readPoint?.mode==="at"?readPoint.commitSeq:undefined,view:"table"}))
  }
  let container
  if (operation === "organization.create") {
    await page.goto(new URL("/office", origin).href)
    container = page.locator("section").filter({has:page.getByRole("heading",{name:"Создать организацию",exact:true})})
    await container.getByLabel("Ревизия политики",{exact:true}).fill(String(payload.expected.policyRevision))
  } else if (["structure.change","dependency.change","workOrder.create"].includes(operation)) {
    await openBoard(payload.scope,{view:"table"})
    await page.getByRole("button",{name:"Управление",exact:true}).click()
    await page.getByLabel("Операция",{exact:true}).selectOption(operation)
    container = page.locator("section").filter({has:page.getByRole("heading",{name:"Управление",exact:true})})
  } else throw new Error("Unsupported Office repair operation " + stepId + " / " + operation)
  const form=container.locator("form").filter({has:page.getByRole("button",{name:"Проверить команду",exact:true})})
  await edit(form.locator("xpath=./fieldset"),"args",payload.args)
  return stage(container)
}
