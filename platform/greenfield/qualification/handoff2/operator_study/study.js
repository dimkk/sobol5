"use strict";
const panel=document.getElementById("panel"), message=document.getElementById("message");
function node(tag,text){const element=document.createElement(tag);if(text)element.textContent=text;return element}
function reset(){panel.replaceChildren();message.textContent="";message.className=""}
function problem(error){message.textContent=error.message;message.className="error"}
function button(text,run){const b=node("button",text);b.type="button";b.onclick=async()=>{b.disabled=true;try{await run()}catch(error){problem(error)}finally{b.disabled=false}};panel.append(b)}
async function action(data){const response=await fetch("/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});const result=await response.json();if(!response.ok)throw Error(result.error||"Ошибка сохранения");return result}
function checkbox(label){const box=node("input");box.type="checkbox";const wrapper=node("label");wrapper.append(box,document.createTextNode(" "+label));panel.append(wrapper);return box}
function join(){
 reset();panel.append(node("p","Введите одноразовый код, полученный лично от координатора. Ответы сохраняются под назначенным вам псевдонимом."));
 const code=node("input");code.type="password";code.setAttribute("aria-label","Код приглашения");panel.append(code);
 const yes=checkbox("Я независимо выполняю проверку и запишу собственные наблюдения.");
 button("Войти",async()=>{await action({action:"join",code:code.value,independent:yes.checked});await display()});
}
async function display(){
 const response=await fetch("/session",{cache:"no-store"});if(!response.ok){join();return}
 const s=await response.json();reset();
 if(s.role==="preview"){
   panel.append(node("h2","Бланк исследования"),node("p","Координатор готовит проверяемые экраны и источники ответов. Запись участников ещё не открыта."));
   const list=node("ol");for(const text of s.tasks)list.append(node("li",text));panel.append(list);
   for(const [id,requirement] of Object.entries(s.visuals))panel.append(node("p",id+" · "+requirement));
   return;
 }
 if(s.role==="participant"){
   if(!s.task){panel.append(node("p","Все десять ответов записаны."));return}
   panel.append(node("h2","Задание "+(s.done+1)+" из 10"),node("p","После начала откройте указанный экран установленного Office. Нажмите «Сохранить ответ», когда закончите поиск."));
   button("Начать задание",async()=>{
     const task=await action({action:"start",task:s.task});reset();
     panel.append(node("h2",task.prompt),node("p",task.instruction));
     const link=node("a","Открыть указанный срез Office");link.href=task.office;link.target="_blank";link.rel="noopener noreferrer";panel.append(link);
     const area=node("textarea"),lab=node("label","Ответ в порядке, указанном в задании, как список JSON. Для одного имени используйте [\"имя\"].");
     lab.append(area);panel.append(lab);
     button("Сохранить ответ",async()=>{const answer=JSON.parse(area.value);await action({action:"answer",task:s.task,answer});await display()});
   });
 }else{
   if(!s.code){panel.append(node("p","Все четыре визуальных решения записаны."));return}
   panel.append(node("h2",s.code),node("p",s.requirement),node("p","Рассмотрите изображения и проверьте работу указанной функции в установленном Office. Для VIS-01 отдельно откройте утверждённый эталон."));
   for(const [i,url] of s.urls.entries()){const link=node("a","Открыть установленный экран "+(i+1));link.href=url;link.target="_blank";link.rel="noopener noreferrer";const para=node("p");para.append(link);panel.append(para)}
   for(const label of s.labels){const figure=node("figure"),caption=node("figcaption",label),img=node("img");img.alt=label;img.src="/shot/"+encodeURIComponent(label);figure.append(caption,img);panel.append(figure)}
   const seen=checkbox("Лично рассмотрены все изображения этой группы."),sel=node("select");
   for(const [v,t] of [["","Выберите исход"],["accepted","Принято"],["rejected","Отклонено"]]){const opt=node("option",t);opt.value=v;sel.append(opt)}panel.append(sel);
   const area=node("textarea"),lab=node("label","Что вы увидели на этих экранах?");lab.append(area);panel.append(lab);
   button("Записать решение",async()=>{await action({action:"judge",criterion:s.code,examined:seen.checked,outcome:sel.value,notes:area.value});await display()});
 }
}
display().catch(problem);
