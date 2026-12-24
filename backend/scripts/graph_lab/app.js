"use strict";
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"}[c]));
const icons = {
  history: "M3 11a9 9 0 1 1 2 7M3 4v7h7M12 7v5l3 2",
  search: "M17 17l4 4M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0",
  expand: "M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5",
  shield: "M12 3l8 3v6c0 5-4 8-8 10-4-2-8-5-8-10V6zM8.5 12l2.5 2.5 5-5",
  plus: "M5 12h14M12 5v14", close:"M6 6l12 12M18 6 6 18",
  spark:"M10 4Q9 12 2 13q7 1 8 9 1-8 8-9-7-1-8-9zM19 2v6m-3-3h6",
  list:"M8 6h12M8 12h12M8 18h9M3 6h.5M3 12h.5M3 18h.5",
  down:"M6 9l6 6 6-6", right:"M9 6l6 6-6 6", left:"M15 6l-6 6 6 6",
  arrow:"M4 12h16m-6-6 6 6-6 6", info:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5m0-9v.5",
  source:"M9 8l-4 4a4.24 4.24 0 0 0 6 6l3-3M15 16l4-4a4.24 4.24 0 0 0-6-6l-3 3M9 15l6-6",
  check:"M4 12l5 5L20 6", undo:"M9 5l-6 6 6 6M3 11h11a6 6 0 0 1 6 6v2",
  message:"M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 4V6a2 2 0 0 1 2-2zM8 9h8M8 13h5",
};
function icon(id) {
  return `<svg class="icon" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="${icons[id]}"/></svg>`;
}
document.querySelectorAll("[data-icon]").forEach(el => el.outerHTML = icon(el.dataset.icon));
const key = location.hash.slice(1) || sessionStorage.getItem("lab-key") || "demo";
if (location.hash) {
  sessionStorage.setItem("lab-key", key);
  history.replaceState(null, "", "/");
}
let local = false, selected, current, pair = null, offset = 0, timer, searchSeq = 0, viewSeq = 0, refSeq = 0;
const people = new Map();
const questions = ["展板标题错了，找谁改？","我们现在是什么关系？","最近聊天变少了，是不是疏远了？",
  "我把她的名片发给过谁？","谁给我发过她的名片？","我给她发过谁的名片？","她给我发过谁的名片？"];
$("examples").innerHTML = '<option value="">选择一个问题</option>' + questions.map(q => `<option>${q}</option>`).join("");
function notify(text, extra = "") {
  clearTimeout(timer);
  $("toast").innerHTML = esc(text) + extra;
  $("toast").hidden = false;
  timer = setTimeout(() => $("toast").hidden = true, 8000);
}
async function api(action, data = {}) {
  let res;
  try {
    res = await fetch("/api", {method:"POST", headers:{"Content-Type":"application/json","X-Lab-Key":key},
      body: JSON.stringify({action,...data})});
  } catch {
    $("status").textContent = "连接中断";
    throw new Error("无法连接本机服务，请检查启动窗口。");
  }
  const result = await res.json();
  if (!res.ok) throw new Error(result.error || "操作失败，请刷新重试。");
  return result;
}
function run(fn) {
  return async event => {
    try { await fn(event); } catch (err) { notify(err.message); }
  };
}
function date(ts, time = false) {
  const d = new Date(ts * 1000), n = v => String(v).padStart(2,"0");
  return `${d.getFullYear()}.${n(d.getMonth()+1)}.${n(d.getDate())}` +
    (time ? `  ${n(d.getHours())}:${n(d.getMinutes())}` : "");
}
// 这些插画只用于虚构联系人。真实数据用姓名首字，不尝试识别人脸。
const palettes = [
  ["#d9e7fe","#487bcc","#25374b"],["#ffe3cd","#ec8257","#4b342f"],["#d8f0e5","#319780","#29373b"],
  ["#e6dff7","#8976be","#373348"],["#f7dae4","#c56d92","#613e46"],["#dce9ee","#587f97","#354655"],
  ["#f6e7c1","#c38c42","#47382c"],["#e0ebcd","#78984e","#554031"]
];
function face(p) {
  const i = p.identity_kind === "self" ? 0 : (p.conversation_id || p.node_id) % palettes.length;
  const [bg,shirt,hair] = palettes[i];
  const backdrop = `<circle r="30" fill="${bg}"/>`;
  if (local || !p.conversation_id && i) {
    return backdrop + `<text y="7" font-size="21" text-anchor="middle" fill="${hair}">${esc(Array.from(p.display_name)[0])}</text>`;
  }
  const long = [1,3,4,7].includes(i);
  const hairdo = [
    "M-15-6Q-17-22-5-20Q12-26 15-10L13-2 9-11Q0-6-8-10L-14-3Z",
    "M-16 0Q-20-21-2-21Q17-23 16 1L10-9Q7-11 5-15Q0-6-12-5L-14 7Z",
    "M-15-1L-19-13L-13-13L-14-20L-6-18Q10-28 15-14L14 0L10-10L3-8L5-13L-11-7Z",
    "M-16 0Q-19-22 0-22Q18-23 15 1L11-3L10-11L5-6L4-10L1-6L-11-6L-14 4Z"
  ];
  return backdrop + `<g>${long ? `<path fill="${hair}" d="M-15-5Q-14-23 0-21Q16-20 16-4L19 15Q0 25-19 15Z"/>` : ""}
  ${i===4 ? '<circle cx="5" cy="-20" r="8" fill="#613e46"/>' : ""}
  <path d="M-20 22Q-16 12 0 12Q16 12 20 22A30 30 0 0 1-20 22" fill="${shirt}"/>
  <path fill="#fffaf0" d="M-9 13L0 23L9 13Z"/><rect x="-5" y="6" width="10" height="11" rx="4" fill="#e7ab82"/>
  <g fill="#ffcea4"><circle cx="-12" r="3.4"/><circle cx="12" r="3.4"/><rect x="-12.5" y="-16" width="25" height="29" rx="12"/></g>
  <path fill="${hair}" d="${hairdo[i%4]}"/>
  <g fill="#352b2b"><ellipse cx="-5" cy="0" rx="1.2" ry="1.65"/><ellipse cx="5" cy="0" rx="1.2" ry="1.65"/></g>
  <path d="M-3 5Q0 8 3 5" stroke="#984d3d" stroke-width="1.3" fill="none" stroke-linecap="round"/>
  ${[0,2,6].includes(i) ? '<g stroke="#343b47" stroke-width="1.1" fill="none"><circle cx="-5.5" r="4.7"/><circle cx="5.5" r="4.7"/><path d="M-1 0H1"/></g>' : '<path d="M-10 3h3m14 0h3" stroke="#f39c83" stroke-width="2.6" stroke-linecap="round"/>'}</g>`;
}
const avatar = p => `<svg class="avatar" viewBox="-31 -31 62 62" aria-hidden="true">${face(p)}</svg>`;
function remember(p) {people.set(p.node_id,p); return p;}
function markSelection() {
  for (const btn of $("people").querySelectorAll("[data-person]")) {
    btn.setAttribute("aria-current", String(+btn.dataset.person === selected?.node_id));
  }
}
async function loadPeople(after=0) {
  const seq = ++searchSeq;
  const res = await api("people", {query:$("search").value, after, only:local?$("only").checked:null});
  if (seq !== searchSeq) return;
  local = res.local;
  $("filter").hidden = !local;
  $("only").checked = res.only;
  $("status").textContent = local ? "本机私聊副本" : "虚构样本";
  $("mode").textContent = local ? "原库只读" : "本机临时数据";
  $("notice").textContent = local ? "已重新建图，修改不写回原库" : "关闭服务后清空试验修改";
  if (!after) $("people").replaceChildren();
  $("morePeople")?.remove();
  const kinds = {private:"私聊",self:"本人",mention:"提及",card:"名片"};
  for (const p of res.people) {
    remember(p);
    $("people").insertAdjacentHTML("beforeend",`<button data-person="${p.node_id}">${avatar(p)}
      <span title="${esc(p.display_name)}">${esc(p.display_name)}</span><small>${p.claims?p.claims+" 条":kinds[p.identity_kind]}</small></button>`);
  }
  const count = $("people").childElementCount;
  $("count").textContent = count + (res.next_after_id ? "+" : "");
  if (!count) $("people").innerHTML = '<p class="empty">'+(res.only?"没有匹配的证据，可取消筛选":"没有找到人物")+'</p>';
  if (res.next_after_id) $("people").insertAdjacentHTML("beforeend",`<button id="morePeople" data-more="${res.next_after_id}">加载更多</button>`);
  markSelection();
  if (!selected && count) await select(res.people.find(p=>p.conversation_id) || res.people[0]);
  if (!selected && !count) {
    $("focus").textContent="暂无可查看的私聊";
    $("ask").hidden=true;
  }
}
function draw(view) {
  const edges = view.edges;
  const slots = [[],[[540,165]],[[92,165],[548,165]],[[120,62],[120,268],[545,165]],
    [[111,78],[529,78],[111,260],[529,260]],[[65,165],[575,165],[154,279],[486,279],[320,45]],
    [[68,165],[572,165],[155,282],[485,282],[155,48],[485,48]]][edges.length];
  const cx=320, cy=165;
  function node(p,x,y,main) {
    const label=Array.from(p.display_name);
    const name=label.length>6 ? label.slice(0,5).join("")+"…" : p.display_name;
    return `<g transform="translate(${x} ${y})" class="${main?"center":"node"}" ${main?"":`role="button" aria-label="查看${esc(p.display_name)}" tabindex="0" data-person="${p.node_id}"`}>
      <title>${esc(p.display_name)}</title>
      <circle r="${main?43:31}" fill="white" stroke="${main?"#168777":"#d8e3e1"}" stroke-width="${main?2.5:1.5}"/>
      <g transform="scale(${main?1.27:0.91})">${face(p)}</g>
      <text text-anchor="middle" y="${main?66:51}" class="node-name" font-size="${main?18:15}">${esc(name)}</text>
    </g>`;
  }
  let lines="",nodes="";
  edges.forEach((p,i)=>{
    remember(p);
    const [x,y]=slots[i], kind=p.label.includes("名片")?"card":p.basis;
    const title=p.label+(p.additional_types?" +"+p.additional_types:"");
    const w=Array.from(title).length*13+20;
    const xx=x===cx?cx+63:cx+(x-cx)*.56, yy=cy+(y-cy)*.56;
    lines+=`<g class="edge ${kind}" role="button" tabindex="0" data-pair="${p.node_id}" aria-label="查看与${esc(p.display_name)}的证据"><title>查看两人之间的证据</title><path d="M${cx} ${cy}L${x} ${y}"/><rect x="${xx-w/2}" y="${yy-12}" rx="12" width="${w}" height="24"/><text x="${xx}" y="${yy+4.5}" text-anchor="middle">${esc(title)}</text></g>`;
    nodes+=node(p,x,y,false);
  });
  $("graph").innerHTML=`<svg class="network" viewBox="0 0 640 356"><circle cx="${cx}" cy="${cy}" r="79" fill="#e6f4ee" opacity=".65"/>
     <circle cx="${cx}" cy="${cy}" r="108" fill="none" stroke="#d8e8e4" stroke-dasharray="3 6"/>
     ${lines}${nodes}${node(selected,cx,cy,true)}</svg>` + (!edges.length ? '<small>暂无有据可查的关联人物</small>' : '');
  $("focus").textContent = selected.display_name + "的关系图谱";
  $("pager").innerHTML = (offset||view.next_offset!=null) ? `<button data-page="-6" aria-label="上一组" ${offset?"":"disabled"}>${icon("left")}</button>
    第 ${offset/6+1} 组<button data-page="6" aria-label="下一组" ${view.next_offset==null?"disabled":""}>${icon("right")}</button>` : "";
}
function sentence(r) {
  const a=esc(r.subject_name), b=esc(r.object_name), verb=esc(r.predicate);
  if (r.predicate==="收到名片") return `${a} 收到 ${b} 的名片`;
  if (r.predicate==="转发名片") return `${a} 转发了 ${b} 的名片`;
  if (r.object_kind==="person") return `${a} 与 ${b} · ${verb}`;
  return `${a} ${verb} ${b}`;
}
function renderEvents(list, next, append=false) {
  $("moreEvents")?.remove();
  if (!append) $("events").replaceChildren();
  for (const r of list) {
    $("events").insertAdjacentHTML("beforeend", `<article>
      <button class="event" data-claim="${r.claim_id}" data-rev="${r.revision}" aria-expanded="false"
        ${["收到名片","转发名片"].includes(r.predicate)?`data-card="${r.object_id}" data-peer="${r.subject_id}"`:""}>
        <time>${date(r.last_seen)}</time><span class="dot"></span><strong>${sentence(r)}</strong>
        <small>${r.evidence_count} 条原文</small>${icon("down")}</button><div class="detail" hidden></div></article>`);
  }
  if (!list.length && !append) $("events").innerHTML='<p class="empty">尚未提取到明确的关系陈述。</p>';
  if (next) $("events").insertAdjacentHTML("beforeend",`<button class="more" id="moreEvents" data-before="${next}">更早的记录 ${icon("down")}</button>`);
}
function quote(row) {
  const chat=row.chat===row.speaker?"":` · 与${esc(row.chat)}的私聊`;
  return `<div class="byline"><b>${esc(row.speaker)}${chat}</b><time>${date(row.message_time,true)}</time></div>
    ${row.prefix?`<p>${esc(row.prefix.content)}</p>`:""}<p>${esc(row.content)}</p>`;
}
const deny = (claim,rev) => `<button class="deny" data-deny="${claim}" data-rev="${rev}" title="否认整条关系记录，保留原消息">否认记录</button>`;
const sourceId = row => `<small>消息 ${row.prefix?"#"+row.prefix.message_id+"、":""}#${row.message_id}</small>`;
async function expandEvent(btn, before=null) {
  const box=btn.nextElementSibling;
  if (!before && !box.hidden) {
    btn.setAttribute("aria-expanded","false");
    box.hidden=true;
    return;
  }
  const rows=await api("evidence",{claim:+btn.dataset.claim,before});
  if (!before) box.replaceChildren();
  btn.setAttribute("aria-expanded","true");
  box.hidden=false;
  box.querySelector(".source-actions")?.remove();
  for(const row of rows) box.insertAdjacentHTML("beforeend",`<div class="raw">${quote(row)}${sourceId(row)}</div>`);
  box.insertAdjacentHTML("beforeend",`<div class="source-actions">${rows.length===10?`<button data-older="${rows.at(-1).message_id}">更早原文</button>`:""}
    ${btn.dataset.card?'<button class="rebind">更正名片人物</button>':""}
    ${deny(btn.dataset.claim,btn.dataset.rev)}</div>`);
}
async function select(p) {
  selected = p;
  pair = null;
  markSelection();
  offset=0;
  $("question").value = !local && p.conversation_id===1 ? questions[0] : questions[1];
  $("who").textContent = p.conversation_id ? "在与 "+p.display_name+" 的私聊中提问" : "请选择有私聊记录的联系人进行查证";
  $("ask").hidden = !p.conversation_id;
  $("enabled").disabled = !p.conversation_id;
  $("add").hidden = local || !p.conversation_id;
  $("events").replaceChildren();
  await refresh(true);
}
function suggestedQuestion(rows,person) {
  const card=rows.find(r=>["收到名片","转发名片"].includes(r.predicate));
  if (!card) return questions[1];
  const received = card.predicate==="转发名片";
  const index=card.subject_id===person ? (received?6:5) : (received?4:3);
  return questions[index].replace("她","对方");
}
async function refresh(suggest=false) {
  const seq=++viewSeq;
  const auto=local && suggest && selected.conversation_id;
  const [v] = await Promise.all([api("view",{person:selected.node_id,offset,pair}),auto?null:preview()]);
  if (seq!==viewSeq) return;
  if (auto) {
    $("question").value=suggestedQuestion(v.timeline,selected.node_id);
    await preview();
    if(seq!==viewSeq) return;
  }
  current=v;
  draw(v);
  $("pair").hidden = !pair;
  $("pair").textContent = pair ? "与" + people.get(pair).display_name + " ×" : "";
  $("add").hidden = local || !selected.conversation_id || !!pair;
  renderEvents(v.timeline,v.next_before);
}
async function preview() {
  const seq=++refSeq;
  const box=$("reference");
  const clear = msg => box.innerHTML=`<div class="no-result">${icon("info")}<span>${esc(msg)}</span></div>`;
  if (!selected?.conversation_id) return box.replaceChildren();
  if (!$("enabled").checked) return clear("图谱已关闭。本次不检索关系证据。");
  if (!$("question").value.trim()) return clear("输入问题或选择示例后查证。");
  box.innerHTML='<p class="empty">正在核对来源…</p>';
  const result=await api("preview",{person:selected.node_id, question:$("question").value.trim()});
  if (seq!==refSeq) return;
  if (result.state==="unsupported") return clear("暂不支持这个问法。可以试试关系、联系频率、名片往来或交接分工。");
  if (result.state==="withheld") {
    clear("有记录，但未引用。名片收发记录可核对，显示名不适合引用或存在歧义。");
    box.insertAdjacentHTML("beforeend",`<button class="more" data-locate="${result.claim}" data-mid="${result.mid}">仅在本机查看消息 #${result.mid} ${icon("right")}</button>`);
    return;
  }
  if (result.state!=="found") return clear("证据不足，暂不提供图谱参考。可检查原文或在纠错记录中恢复。");
  box.innerHTML=`<div class="hint"><b>${icon("check")}已找到参考</b><p>${esc(result.text)}</p></div>
    <h3>${icon("source")}引用来源 <span class="tag">${result.sources.length}</span></h3>` +
    result.sources.map(row=>`<div class="source">${quote(row)}
    <div class="source-actions">${sourceId(row)}${deny(row.claim_id,row.revision)}</div></div>`).join("");
}
function modal(title,html,wide=false) {
  $("dialog").classList.toggle("wide",wide);
  $("dialogTitle").textContent=title;
  $("body").innerHTML=html;
  if (!$("dialog").open) $("dialog").showModal();
}
function restoreBtn(claim,rev,target,label="恢复") {
  return `<button class="restore" data-restore="${claim}" data-rev="${rev}" data-target="${target}">${icon("undo")}${label}</button>`;
}
async function showHistory(before=null) {
  const result=await api("history",{before});
  if (!before) modal("纠错记录",'<p class="caption">仅限本次运行。恢复旧版本不会删除更正历史。</p>');
  $("olderHistory")?.remove();
  if (!result.corrections.length && !before) $("body").insertAdjacentHTML("beforeend",'<p class="empty">还没有纠错记录</p>');
  for (const r of result.corrections) {
    const status=r.target_state==="rejected"?"已否认":"有效";
    $("body").insertAdjacentHTML("beforeend",`<div class="change"><div>${sentence({...r,object_name:r.target_name})}<small>记录 #${r.claim_id} · 版本 ${r.target_revision} · ${status}</small></div>
      ${r.state===r.target_state && r.object_id===r.target_id?'<small>与当前相同</small>':restoreBtn(r.claim_id,r.revision,r.target_revision,"恢复此版")}</div>`);
  }
  if (result.next_before) $("body").insertAdjacentHTML("beforeend",`<button id="olderHistory" class="more" data-cursor="${result.next_before}">更早的更正</button>`);
}
function chooseCard(btn) {
  modal("更正名片人物",`<p class="caption">选择实际的名片人物。这条记录的所有出处会一起更正，私聊对象不变。</p>
    <label class="search">${icon("search")}<input id="lookup" type="search" maxlength="100" aria-label="查找名片人物" placeholder="输入姓名或备注"></label><div id="options"></div>`);
  const lookup=$("lookup"), box=$("options");
  let seq=0;
  async function search() {
    const n=++seq;
    const result=await api("people",{query:lookup.value,only:false});
    if (seq!==n) return;
    box.innerHTML=result.people.filter(p=>p.conversation_id && ![+btn.dataset.card,+btn.dataset.peer].includes(p.node_id))
      .map(p=>`<div class="change"><div>${esc(p.display_name)} <small>私聊 #${p.conversation_id}</small></div>
      <button class="restore" data-rebind="${btn.dataset.claim}" data-rev="${btn.dataset.rev}" data-target="${p.node_id}">改为此人</button></div>`).join("") || '<p class="empty">没有其他匹配的私聊联系人</p>';
    if (result.next_after_id) box.insertAdjacentHTML("beforeend",'<p class="caption">仅显示前 50 个匹配人物，请输入更完整的姓名。</p>');
  }
  lookup.oninput=run(search);
  lookup.focus();
  return search();
}
async function edit(btn) {
  const action=btn.dataset.deny?"reject":btn.dataset.rebind?"rebind":"restore";
  const claim=+(btn.dataset.deny||btn.dataset.restore||btn.dataset.rebind),rev=+btn.dataset.rev;
  btn.disabled=true;
  try {
    const result=await api(action,{claim,revision:rev,target:+btn.dataset.target});
    $("dialog").close();
    notify(result.state==="rejected"?"已否认这条记录，原消息保留":action==="rebind"?"已更正名片人物":"已恢复这条记录",restoreBtn(claim,result.revision,rev,"撤销"));
    offset=0;
    await Promise.all([refresh(),loadPeople()]);
  } finally { btn.disabled=false; }
}
$("ask").onsubmit=run(e=>{e.preventDefault(); return preview();});
$("enabled").onchange=run(preview);
$("examples").onchange=run(e=>{
  if (!e.target.value) return;
  $("question").value=e.target.value;
  e.target.value="";
  return preview();
});
$("question").oninput=()=>{
  refSeq++;
  $("reference").innerHTML='<p class="caption">问题已修改，点击查证更新参考。</p>';
};
$("question").onkeydown=e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();$("ask").requestSubmit();}};
let debounce;
$("only").onchange=run(()=>loadPeople());
$("search").oninput=()=>{
  clearTimeout(debounce);
  searchSeq++;
  debounce=setTimeout(run(()=>loadPeople()),140);
};
$("close").onclick=()=>$("dialog").close();
$("history").onclick=run(()=>showHistory());
$("expand").onclick=()=>{if(current) modal($("focus").textContent,$("graph").innerHTML,true);};
$("add").onclick=()=>{
  modal("添加测试消息",`<form id="sample"><p>模拟 ${esc(selected.display_name)} 发来一条私聊，只在本次验收中生效。</p>
    <textarea required maxlength="200" id="input" rows="3" aria-label="测试消息">我们俩是合作搭档。</textarea>
    <p class="caption">可以试试明确陈述，或用“我们俩是合作搭档吗？”检验疑问句。</p>
    <button class="primary">加入并重新建图</button></form>`);
  $("sample").onsubmit=run(async e=>{
    e.preventDefault();
    const submit=e.target.querySelector("button");
    submit.disabled=true;
    try {
      const result=await api("add",{person:selected.node_id,text:$("input").value});
      $("dialog").close();
      $("question").value=questions[1];
      offset=0;
      await refresh();
      notify(`消息 #${result.id} 已加入，${result.matched?"提取到一条陈述":"未提取到明确陈述"}`);
    } finally {submit.disabled=false;}
  });
};
const cursor = s=>s.split(",").map(Number);
document.addEventListener("click",run(async e=>{
  const b=e.target.closest("button,[data-person],[data-pair]");
  if (!b) return;
  const d=b.dataset;
  if(d.person) {
    $("dialog").close();
    await select(people.get(+d.person));
  } else if(d.pair || b.id==="pair") {
    $("dialog").close();
    pair=d.pair?+d.pair:null;
    await refresh();
    $("events").parentElement.scrollIntoView({block:"nearest"});
  } else if(d.more) await loadPeople(+d.more);
  else if(d.locate) {
    const rows=await api("evidence",{claim:+d.locate,mid:+d.mid});
    if (!rows.length) return notify("原消息已不可用，请重新查证");
    modal("本机原文核对",`<p class="caption">这条名片未提供给助手。原始名片内容已隐藏。</p>
      <div class="source">${quote(rows[0])}${sourceId(rows[0])}</div>`);
  }
  else if(b.classList.contains("rebind")) await chooseCard(b.closest("article").querySelector(".event"));
  else if(d.deny||d.restore||d.rebind) await edit(b);
  else if(d.claim) await expandEvent(b);
  else if(d.older) await expandEvent(b.closest("article").querySelector(".event"),+d.older);
  else if(d.cursor) await showHistory(cursor(d.cursor));
  else if(d.page) {
    offset=Math.max(0,offset+Number(d.page));
    await refresh();
  } else if(d.before) {
    const seq=viewSeq;
    b.disabled=true;
    try {
    const v=await api("view",{person:selected.node_id,pair,before:cursor(d.before)});
      if (seq===viewSeq) renderEvents(v.timeline,v.next_before,true);
    } finally {b.disabled=false;}
  }
}));
document.addEventListener("keydown",e=>{
  const g=e.target.closest("g[data-person],g[data-pair]");
  if(g && (e.key==="Enter"||e.key===" ")) {
    e.preventDefault();
    g.dispatchEvent(new MouseEvent("click",{bubbles:true}));
  }
});
run(()=>loadPeople())();
