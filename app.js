const el = id => document.getElementById(id);
let current = {text:"", game:"", screenshot:"", audio:""};
let paused = false, revision = 0, selected = null;
async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
  });
  if (!response.ok) throw Error("操作失败，请检查服务及数据库路径。");
  return response.json();
}
window.addEventListener("unhandledrejection", event => { el("info").textContent = event.reason.message; });
function pause(value) {
  if (value && !paused) ++revision;
  paused = value;
  el("pause").textContent = paused ? "恢复跟随" : "暂停跟随";
}
async function display(line) {
  const version = ++revision;
  const tokens = await api("/tokens",{text:line.text});
  if (version !== revision) return;
  current = line;
  selected = null;
  el("card").hidden = true;
  const nodes = [];
  let position = 0;
  for (const token of tokens) {
    const index = line.text.indexOf(token,position);
    nodes.push(line.text.slice(position,index));
    const span = document.createElement("span");
    span.textContent = token;
    nodes.push(span);
    position = index+token.length;
  }
  el("line").replaceChildren(...nodes,line.text.slice(position));
  el("info").textContent = line.game || "手动台词";
}
async function poll() {
  try {
    if (!paused) {
      const line = await api("/line");
      if (!paused && line.status) el("info").textContent = line.status;
      else if (!paused && (line.game !== current.game || line.text?.trim().replace(/\s+/g," ") !== current.text?.trim().replace(/\s+/g," "))) await display(line);
      else if (!paused) Object.assign(current,{id:line.id,screenshot:line.screenshot,audio:line.audio});
    }
  } catch { el("info").textContent = "本地服务连接中断"; }
  setTimeout(poll,1000);
}
el("line").onpointerdown = () => pause(true);
el("line").onpointerup = async event => {
  const selection = window.getSelection();
  const text = (selection && el("line").contains(selection.anchorNode) && selection.toString().trim()) ||
    (event.target.matches("span") && event.target.textContent);
  if (!text) return;
  const version = ++revision;
  el("card").hidden = true;
  const {entry,phrases} = await api("/lookup",{word:text});
  if (version !== revision) return;
  selected = entry?.[0] || text.toLowerCase();
  el("word").textContent = selected;
  el("meta").textContent = entry ? [entry[1] && "/"+entry[1]+"/",entry[2]].filter(Boolean).join(" · ") : "";
  el("meaning").textContent = entry?.[3] || "词库未收录释义，可收藏原文。";
  el("phrases").textContent = phrases.length ? "相关词组 · "+phrases.join("，") : "";
  el("card").hidden = false;
};
el("pause").onclick = () => {el("editor").hidden=true; pause(!paused);};
el("edit").onclick = () => {
  pause(true); el("editor").hidden=false; el("draft").value=current.text; el("draft").focus();
};
el("apply").onclick = async () => {
  const text = el("draft").value.trim();
  if (!text) return;
  await display({...current,text}); el("editor").hidden=true;
};
async function refreshShelf() {
  const rows = await api("/favorites");
  el("items").replaceChildren(...rows.map(([word,text,game,count,status,shot,audio])=>{
    const li=document.createElement("li");
    li.textContent=[word+" · 查询 "+count+" 次 · "+(status==="new"?"待复习":status),text,game,shot,audio].filter(Boolean).join("\n");
    return li;
  }));
  if (!rows.length) el("items").textContent="尚未收藏单词";
}
el("book").onclick = async () => {el("shelf").hidden=!el("shelf").hidden; if (!el("shelf").hidden) await refreshShelf();};
el("save").onclick = async () => {
  if (!selected) return;
  await api("/save",{...current,word:selected});
  el("info").textContent="已收藏 "+selected;
  if (!el("shelf").hidden) await refreshShelf();
};
el("connect").onclick = async () => {await api("/settings",{path:el("path").value}); pause(false);};
api("/settings").then(path=>{el("path").value=path;});
el("alpha").value=localStorage.alpha || 95;
el("alpha").oninput=()=>{localStorage.alpha=el("alpha").value;document.body.style.setProperty("--opacity",el("alpha").value/100);};
el("alpha").oninput();
document.addEventListener("keydown",event=>{
  if (event.target.matches("input,textarea,button") || event.ctrlKey || event.altKey || event.metaKey) return;
  if (event.key===" ") {event.preventDefault();el("pause").click();}
  if (event.key.toLowerCase()==="e") el("edit").click();
});
poll();
const panel = document.querySelector("main");
let drag = null;
function place(x,y) {
  const left = Math.max(0, Math.min(x,innerWidth-panel.offsetWidth));
  const top = Math.max(0, Math.min(y,innerHeight-60));
  Object.assign(panel.style,{position:"absolute",left:left+"px",top:top+"px",width:"calc(100% - 16px)"});
  localStorage.left=left; localStorage.top=top;
}
el("pin").checked=localStorage.pin==="true";
el("pin").onchange=()=>{localStorage.pin=el("pin").checked;};
el("handle").onpointerdown=event=>{
  if(el("pin").checked) return;
  drag=[event.clientX-panel.offsetLeft+8,event.clientY-panel.offsetTop+8];
  event.target.setPointerCapture(event.pointerId);
};
el("handle").onpointermove=event=>{if(drag) place(event.clientX-drag[0],event.clientY-drag[1]);};
el("handle").onpointerup=el("handle").onpointercancel=()=>{drag=null;};
window.addEventListener("resize",()=>{if(localStorage.left) place(+localStorage.left,+localStorage.top);});
if(localStorage.left) place(+localStorage.left,+localStorage.top);

el("capture").onclick=async()=>{
  const interval=el("interval");
  if(!interval.reportValidity()) return;
  await api("/capture/start",{interval:Number(interval.value)});
  pause(false);el("info").textContent="请在 4 秒内切换到游戏，随后拖选字幕区域。";
};
el("gsm").onclick=async()=>{await api("/capture/stop",{});pause(false);};
el("narcissu").onclick=async()=>{
  if(!el("interval").reportValidity())return;
  await api("/capture/narcissu",{interval:Number(el("interval").value)});
  pause(false);el("info").textContent="等待 GSM 识别 Narcissu 新台词。";
};
async function renderGames(){
  const target=el("games");target.replaceChildren();
  for(const game of await api("/games")){
    const tile=document.createElement("article");tile.className="game";
    if(game.cover){const img=document.createElement("img");img.src="/cover/"+game.id;img.alt="";tile.append(img);}
    const name=document.createElement("h3");name.textContent=game.name;tile.append(name);
    const stats=document.createElement("small");stats.textContent=Math.floor(game.seconds/60)+" 分钟 · "+game.words+" 词"+(game.recent?" · "+new Date(game.recent*1000).toLocaleDateString():"");tile.append(stats);
    const contents=document.createElement("details"), title=document.createElement("summary"), scene=document.createElement("input");
    title.textContent="文本源";scene.value=game.scene;scene.placeholder="GSM 游戏或场景名称";
    scene.onchange=()=>api("/games/scene",{id:game.id,scene:scene.value});contents.append(title,scene);
    for(const [text,route] of [["连接阅读层","attach"],["启动","launch"]]){
      const b=document.createElement("button");b.textContent=text;
      b.onclick=async()=>{try{await api("/games/"+route,{id:game.id});el("gameStatus").textContent="等待 "+game.name+" 的游戏窗口；Alt+T 打开菜单。";}catch{el("gameStatus").textContent="连接失败，请核对游戏路径。";}};tile.append(b);
    }if(game.exe.toLowerCase().endsWith("narci2.exe")){
      const trace=document.createElement("input");trace.placeholder="可选：引擎已有 stdout.txt 路径";
      trace.onchange=async()=>{await api("/games/trace",{id:game.id,path:trace.value});el("gameStatus").textContent="等待引擎下一句对白";};contents.append(trace);
    }tile.append(contents);target.append(tile);
  }
}
el("discover").onclick=async()=>{
  const path=el("gamepath").value.trim();
  try{await api(path.toLowerCase().endsWith(".exe")?"/games/add":"/games/scan",{path});await renderGames();el("gameStatus").textContent="已更新游戏库";}
  catch{el("gameStatus").textContent="找不到可读取的游戏目录或程序";}
};
renderGames().catch(()=>{el("gameStatus").textContent="游戏库不可用"});

