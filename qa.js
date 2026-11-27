(() => {
 const get=id=>document.getElementById(id), status=s=>get("qa-status").textContent=s;
 let contexts=[],current=null,items=[],configs=[];
 function choices(select,rows,label){select.replaceChildren(...rows.map((r,i)=>new Option(label(r),String(i))));}
 function bind(id,fn){get(id).onclick=async()=>{try{await fn();}catch{status("操作失败，请刷新数据并核对配置。");}};}
 async function poll(job,update){
   for(;;){const r=await api("/reading/result",{job});if(r.error)throw new Error(r.error);
    if(!r.pending)return r.text;if(r.partial)update(r.partial);await new Promise(r=>setTimeout(r,250));}
 }
 async function context(){const row=contexts[+get("history").value];if(!row)return;
  current=await api("/qa/context",row);
  get("surround").textContent=[...current.before,"【"+current.sentence+"】",...current.after].join("  ");
  get("translation").value=current.confirmed;
 }
 bind("load-history",async()=>{contexts=await api("/qa/history");choices(get("history"),contexts,r=>r.game+" · "+r.sentence);await context();});
 get("history").onchange=context;
 bind("confirm",async()=>{if(!current)return;await api("/qa/confirm",{...contexts[+get("history").value],signature:current.signature,translation:get("translation").value});status("已保存确认译文");});
 bind("generate",async()=>{const row=contexts[+get("history").value];if(!row)return;const job=await api("/reading/lesson",{...row,provider:"offline"});const reply=await poll(job.job,status);if(contexts[+get("history").value]===row)get("translation").value=reply;});
 bind("add-term",async()=>{await api("/qa/gloss",{game:current.game,term:get("term").value,meaning:get("term-zh").value});status("术语已更新");});
 async function config(){configs=await api("/qa/settings");const p=configs.find(x=>x.provider===get("provider").value);
   get("endpoint").value=p.url;get("model-id").value=p.model;get("timeout").value=p.timeout;
   get("api-key").value="";get("api-key").placeholder=p.key?"已配置":"未配置";}
 get("provider").onchange=config;
 async function save(){await api("/qa/model",{provider:get("provider").value,url:get("endpoint").value,model:get("model-id").value,timeout:+get("timeout").value,key:get("api-key").value});await config();}
 bind("model-save",async()=>{await save();status("模型设置已保存");});
 bind("model-test",async()=>{await save();const r=await api("/qa/probe",{provider:get("provider").value});
   try{status(await poll(r.job,status));}catch(err){status(err.message);}});
 let savedSentences=[];
 function showSentence(){const r=savedSentences[+get("sentence-list").value];get("saved-translation").value=r?.translation||"";get("sentence-detail").textContent=r?
 [r.game,r.version,r.scene,r.sentence,r.translation,r.analysis,r.words,r.screenshot,r.audio].filter(Boolean).join("\n"):"暂无句子收藏";}
 get("sentence-list").onchange=showSentence;
 bind("load-sentences",async()=>{savedSentences=await api("/reading/sentences");choices(get("sentence-list"),savedSentences,r=>r.sentence);showSentence();});
 bind("edit-sentence",async()=>{const r=savedSentences[+get("sentence-list").value];if(!r)return;
   await api("/reading/sentence-edit",{game:r.game,signature:r.signature,translation:get("saved-translation").value});
   r.translation=get("saved-translation").value;showSentence();status("收藏译文已更新");});
 bind("delete-sentence",async()=>{const r=savedSentences[+get("sentence-list").value];if(!r||!window.confirm("删除所选句子收藏？"))return;
   await api("/reading/sentence-delete",{game:r.game,signature:r.signature});get("load-sentences").click();});
 function entry(){return items[+get("review-word").value];}
 function show(){const r=entry();if(!r)return;get("mastery").value=r.state;get("sense").value=r.meaning||"";
   get("review-info").textContent=[r.game,r.sentence,"遇到 "+r.encounters+" 次","查询 "+r.queries+" 次","错误 "+r.errors+" 次","首次 "+(r.first||"未知"),"最近 "+(r.last||"未知"),"复习 "+(r.due||"待首次评分")].filter(Boolean).join(" · ");}
 async function refresh(){items=await api("/qa/study");choices(get("review-word"),items,r=>r.word+" · "+(r.game||"历史词条"));show();}
 get("review-word").onchange=show;bind("load-study",refresh);
 bind("set-mastery",async()=>{await api("/qa/state",{word:entry().word,state:get("mastery").value});await refresh();});
 bind("set-sense",async()=>{const r=entry();if(!r.game){status("请先在游戏中查询此词");return;}
  await api("/qa/meaning",{...r,meaning:get("sense").value});status("语境释义已保存");});
 ["忘记","困难","良好","简单"].forEach((name,i)=>{const b=document.createElement("button");b.textContent=name;
  b.onclick=async()=>{if(!entry())return;b.disabled=true;try{await api("/qa/review",{word:entry().word,rating:i+1,event:crypto.randomUUID()});await refresh();status("复习日期已更新");}finally{b.disabled=false;}};get("ratings").append(b);});
 get("qa-tools").ontoggle=()=>{if(get("qa-tools").open)config().catch(()=>status("模型配置不可读"));};
})();
