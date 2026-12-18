"use strict";
const $ = id => document.getElementById(id);
const form = $("form");
const safe = s => String(s ?? "—").replace(/[&<>"']/g, x=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[x]));
const table = (headers, rows) => '<div class="scroll"><table><thead><tr>'+headers.map(h=>'<th>'+safe(h)+'</th>').join("")+
  "</tr></thead><tbody>"+rows.map(r=>"<tr>"+r.map(v=>"<td>"+safe(v)+"</td>").join("")+"</tr>").join("")+"</tbody></table></div>";
const snapshot = window.civicPreview;
const sh=snapshot ? !!snapshot.demo.districts : new URLSearchParams(location.search).get("mode")!=="demo";
const api=sh ? "/api/shanghai" : "/api";
let demo, seq=0;
function sourceLink(link,label){
  return '<a class="source" href="'+safe(link)+'" target="_blank" rel="noopener noreferrer">'+safe(label)+' ↗</a>';
}
const roles={environment:"生态环境",market:"市场监管",township:"街道乡镇",urban_management:"城管",construction:"住建",housing:"房管",sanitation:"绿化市容",civil:"民政",education:"教育",labor:"人社",transport:"交通",water:"水务"};
const labelRoles=list=>(list||[]).map(x=>roles[x]||x).join("、");
function policySearch(){
  const ticket=ticketData();
  if(!form.reportValidity())return;
  const choices=(label,key,list,names={})=>'<label>'+label+'<select id="'+key+'"><option value="">全部</option>'+
    list.map(x=>'<option value="'+safe(x)+'">'+safe(names[x]||x)+'</option>').join("")+'</select></label>';
  const options=demo.filters;
  document.querySelector("dialog h2").textContent="政策检索 · "+ticket.district;
  $("report").innerHTML=hint(ticket.date+"　"+ticket.text)+hint("以下条件仅用于本次查询。多项条件取交集，职责标签包含协同部门。")+
    '<div class="pair">'+choices("职责","filterRole",options.roles,roles)+choices("本区部门","filterOffice",demo.districts.find(d=>d.district===ticket.district).offices.map(o=>o.name))+'</div>'+
    '<div class="pair">'+choices("业务分类","filterCategory",options.categories)+choices("文件层级","filterLevel",options.levels)+'</div>'+
    '<button type="button" id="runSearch">检索政策</button><div aria-live="polite" id="found"></div>';
  $("metrics").showModal();
  const button=$("runSearch"),area=$("found");
  button.onclick=async()=>{
    const params=new URLSearchParams({q:ticket.text,district:ticket.district,day:ticket.date,limit:10});
    for(const [name,id] of Object.entries({role:"filterRole",department:"filterOffice",business_category:"filterCategory",policy_level:"filterLevel"})){
      if($(id).value)params.set(name,$(id).value);
    }
    button.disabled=true;area.textContent="检索中…";
    try{
      const resp=await fetch(api+"/search?"+params);
      if(!resp.ok)throw Error();
      const rows=await resp.json();
      area.innerHTML=rows.length ? hint("按相关性显示 "+rows.length+" 条，最多 10 条。")+rows.map(d=>citeShanghai(d,1)).join(""):hint("无匹配条款。请检查受理日和筛选条件。");
    }catch{area.textContent="检索失败，请检查输入和本地服务。"}finally{button.disabled=false;}
  };
  button.click();
}
function citeShanghai(d,round){
  const kind={policy:"政策摘要",district:"区级文件",directory:"部门名录",procedure:"办理规范"}[d.kind];
  return '<article><h3><span class="badge">'+kind+'</span>'+safe(d.source)+'</h3>'+
    (d.reference_only?hint("仅供参考 · 快照核对至 "+d.snapshot):"")+
    (d.policy_level?hint([d.policy_level,d.business_category,labelRoles(d.roles)||"职责待核"].join("　·　")):"")+
    '<p>'+safe(d.summary)+'</p><div class="sub">'+safe(d.scope)+'　·　'+safe(d.locator)+
    '　·　'+(round?'第 '+round+' 轮':'目录核验')+'　·　'+safe(d.id)+'</div>'+
    (d.context ? '<details><summary>'+ (d.original?'展开原文条款':'查看同一文件的已收录摘要')+'</summary>'+
      (d.child_id?'<div class="sub">命中片段 '+safe(d.child_id)+'</div>':'')+
      '<p>'+safe(d.context)+'</p></details>':'')+
    sourceLink(d.url,'查看官方出处')+(d.pdf_url?'　'+sourceLink(d.pdf_url,'核验原文 PDF'):'')+'</article>';
}
function officeAddress(location){
  if(!location)return '部门地址待核实';
  return safe(location.address)+' '+sourceLink(location.url,"查看来源");
}
function locations(r){
  const s=r.site;
  if(!s)return "";
  const note=s.status==="待核实"?"所选"+s.district+" · 请核实辖区":s.status==="待补充"?"请补充门牌、路口或地标":"按工单填报";
  return '<dl class="places"><dt>'+safe(s.basis==="事发地"?"事发地点":s.basis)+'</dt><dd>'+safe(s.display)+
    '<small>'+safe(note)+'</small></dd>'+
    (r.department?'<dt>'+safe(r.office_location?.kind||"部门地址")+'</dt><dd>'+officeAddress(r.office_location)+
    '<small>主管辖区 · 上海市'+safe(s.district)+'　办理窗口请另行确认</small></dd>':'')+'</dl>';
}
function directory(){
  document.querySelector("dialog h2").textContent="上海 · 部门与事项";
  const selected=form.elements.district.value;
  $("report").innerHTML=hint("已收录 "+demo.address_count+" 条部门地址。联系地址和信息公开地址仅供核对，办理窗口请另行确认。每区选取七个业务方向，合署挂牌分别映射。当前有 "+demo.originals+" 条已核对原文，其余为摘要或文件索引。")+
    '<select id="area" aria-label="查询部门所属区"></select><div id="offices"></div>'+
    '<h3>事项与属地条件</h3>'+table(["支持事项","按哪个区查询"],demo.issues.map(i=>[i.title,i.role?i.basis:"仅提示人工核查"]))+
    hint("住房退单程序只用于市房管局转派的相应工单。所有工单均为合成样例。")+
    sourceLink(demo.code_source,"行政区划代码")+(snapshot?"":'<p><a href="/?mode=demo">切换到虚构数据实验 →</a></p>');
  const select=$("area");
  for(const region of demo.regions)select.add(new Option(region,region));
  select.value=selected;
  select.onchange=()=>{
    const d=demo.districts.find(x=>x.district===select.value);
    $("offices").innerHTML='<h3>'+safe(d.district)+' · '+safe(d.code)+'</h3><ul>'+d.offices.map(o=>
    '<li>'+sourceLink(o.url||d.url,o.name)+'<br>'+safe(o.office_location?.kind||"部门地址")+' · '+officeAddress(o.office_location)+'</li>').join("")+'</ul>'+hint(d.source+" 等 · 点击机构名查看资料");
  };
  select.onchange();
  $("metrics").showModal();
}
function updateOffices(){
  const choice=form.elements.department;
  choice.replaceChildren(new Option("未分派",""));
  const d=demo.districts.find(x=>x.district===form.elements.district.value);
  const town=form.elements.subdistrict;
  town.replaceChildren(new Option("街镇待确认",""));
  for(const name of demo.subdistricts[d.district])town.add(new Option(name,name));
  for(const office of d.offices) choice.add(new Option(office.name,office.name));
  choice.add(new Option("其他部门（需核实）","其他部门"));
}
function setupShanghai(){
  document.body.classList.add("sh");
  document.querySelector("small").textContent="SHANGHAI　/　上海试点";
  document.querySelector("h1").textContent="上海热线工单研判";
  document.title="Civic Trace · 上海热线工单研判";
  $("meta").textContent=demo.regions.length+" 个区　/　"+demo.office_count+" 条部门映射　/　"+demo.count+" 条证据　/　"+demo.chunks+" 个检索片段";
  const stack=document.createElement("div");
  stack.className="sub";
  stack.textContent=demo.storage+"　·　"+demo.encoder+"　·　"+demo.ranker;
  $("meta").appendChild(stack);
  $("scope").innerHTML='<div class="sub">资料核对窗口　'+safe(demo.window_start)+' 至 '+safe(demo.snapshot)+'</div><button type="button" id="browse">查看本区部门与支持事项 ↗</button>';
  $("extra").innerHTML='<div class="pair"><label>辖区依据<select name="basis">'+
    ["事发地","服务场所","用工地或单位住所","经营地或经营者住所","拟入学区","待确认"].map(x=>'<option>'+x+'</option>').join("")+
    '</select></label><label>工单来源<select name="channel"><option>普通</option><option>市房管局转派</option></select></label></div>'+
    '<label>街道 / 镇 / 乡<select name="subdistrict"></select></label>'+
    '<label><span id="placeLabel">具体事发地点</span><input name="address" maxlength="160" placeholder="路名门牌、路口或地标，勿填个人信息"></label>';
  form.elements.district.closest('label').firstChild.textContent='业务辖区';
  $("bench").textContent="部门与事项";
  document.querySelector("dialog h2").textContent="上海 · 部门与事项";
  document.querySelector("footer").textContent="上海公开资料摘编 · 合成工单 · 仅供人工核实，未接入实际派单系统";
  $("bench").onclick=directory;
  $("browse").onclick=directory;
  if(!snapshot && demo.filters){
    const search=document.createElement("button");
    search.type="button";search.textContent="按职责与分类查政策 ↗";
    search.onclick=policySearch;
    $("scope").appendChild(search);
    if(demo.retrieval_through>demo.snapshot)$("scope").insertAdjacentHTML("beforeend",hint("核对日后至 "+demo.retrieval_through+" 可查参考资料，需人工确认。"));
  }
  if(snapshot)for (const field of $("extra").querySelectorAll("select,input"))field.disabled=true;
}
const block = s=>'<section>'+s+'</section>';
const hint = s=>'<p class="desc">'+safe(s)+'</p>';
function ticketData(){
  const fields=Object.fromEntries(new FormData(form));
  fields.returns=Number(fields.returns);
  return fields;
}
function showTicket(t){
  if(sh)$("placeLabel").textContent=t.basis==="事发地"?"具体事发地点":t.basis==="待确认"?"具体地点（辖区待确认）":t.basis+" · 具体地址";
  $("payload").textContent=JSON.stringify(t,null,2);
}
function traceItem(t,i,rounds){
  const round=rounds.find(x=>x.round===t.round);
  const queries=round ? round.queries.map(q=>
    '<div class="lookup"><b>'+safe(q.label)+'</b>　'+safe(q.query)+
    (sh && q.filters ? hint("限定职责　"+(labelRoles(q.filters.roles)||"不限")+"　·　偏好　"+(q.preferences.categories.join("、")||"无")):"")+
    '<div class="sub">'+(q.added_ids.length?"新增 "+q.added_ids.map(safe).join(" · "):"没有新增证据")+
    '</div></div>').join("") : "";
  const tag=t.action==="request"?'<span class="badge">请求补查</span>':"";
  return '<article><h3>'+String(i+1).padStart(2,"0")+'　'+safe(t.node)+'　'+tag+
    '</h3><p>'+safe(t.detail)+'</p>'+queries+'</article>';
}
function render(r) {
  const answer = '<section class="hero"><div class="row"><span class="sub">'+(sh?"建议核实方向":"建议承办部门")+'</span><strong class="badge '+(r.manual?"warn":"")+'">'+
    safe(r.verdict)+'</strong></div><h2>'+safe(r.department||"暂不推荐")+'</h2>'+(sh?locations(r):"")+'<p>'+safe(r.explanation)+'</p>'+
    (sh&&r.intent?'<p class="sub" style="margin-top:12px">'+safe(({rules:'规则识别',abstain:'信息待核实','bge-qwen':'BGE-M3 与 Qwen3 联合识别'})[r.intent.method])+
    (r.intent.span?'　·　原话「'+safe(r.intent.span)+'」':'')+'</p>':'')+'</section>';
  const flow = '<div class="steps">'+r.trace.map((t,i)=>'<div class="step'+(t.round>1?" extra":"")+'"><span>'+(i+1)+'</span>'+safe(t.node)+'</div>').join('<b class="arrow">›</b>')+'</div>';
  const tabs=["依据溯源 · "+r.citations.length,"候选排序","执行记录 · "+r.attempts+" 轮"];
  const sourceRound=new Map();
  for (const round of r.rounds) for (const q of round.queries) {
    for (const id of q.added_ids) sourceRound.set(id,round.round);
  }
  const body = sh ? r.citations.map(d=>citeShanghai(d,sourceRound.get(d.id))).join("") : r.citations.map(d=>'<article><h3><span class="badge">'+({P:"政策",D:"权责",H:"参考"})[d.kind]+'</span>'+safe(d.source)+
    '</h3><p>'+safe(d.quote)+'</p><div class="sub">第 '+safe(sourceRound.get(d.id))+' 轮　·　'+safe(d.id)+'　·　'+safe(d.start)+' 至 '+safe(d.end)+
    '</div><details><summary>查看原文与归属</summary><p>'+safe(d.parent)+'<br>'+safe(d.district)+' / '+safe(d.department)+'</p></details></article>').join("");
  const panels=[
    body||hint("暂无可共同支持判责的条款和清单，请先补充信息。"),
    r.attempts ? hint("首轮查询　"+r.query)+(r.ranking.length ? table(["证据 ID","BM25","向量","RRF",...(sh?["元数据加分","综合分"]:["精排"])],r.ranking.map(d=>[d.id,d.bm25,d.dense,d.rrf,...(sh?[d.metadata_boost]:[]),d.score]))+
      hint(sh?"BM25 和向量列为名次，原问和扩词各自召回，加权 RRF 融合后精排。取前五条核对，缺项时回溯相关文件并重检。":"首轮最多展示 10 条，前 5 条用于职责匹配。补查结果见执行记录。BM25 和向量列为名次，精排分数不代表概率。") : hint("没有适用的候选条款。")) : hint("未触发检索。"),
    (sh&&r.intent ? hint(r.intent.note+(r.intent.similarity==null?"":"　语义相似度 "+safe(r.intent.similarity)+"，不代表准确率。")):"")+
    hint("检索轮数　"+r.attempts+"　·　"+(r.manual?"需人工复核":"建议供坐席核实"))+
    r.trace.map((t,i)=>traceItem(t,i,r.rounds)).join("")
  ];
  $("result").innerHTML=answer+flow+block('<div class="tabs">'+tabs.map(s=>'<button>'+s+'</button>').join("")+'</div><div id="pane"></div>');
  const buttons=Array.from(document.querySelectorAll(".tabs button"));
  buttons.forEach((b,i)=>b.onclick=()=>{
    buttons.forEach(x=>x.classList.toggle("active",x===b));
    $("pane").innerHTML=panels[i];
  });
  buttons[0].click();
}
async function analyze() {
  const run=++seq;
  const t=ticketData();
  $("submit").disabled=true;
  $("result").innerHTML=block("正在检索适用条款…");
  try{
    const response=await fetch(api+"/analyze",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(t)});
    if(!response.ok)throw Error();
    const r=await response.json();
    if(run===seq)render(r);
  }catch{
    if(run===seq)$("result").innerHTML=block("研判失败，请检查工单字段或服务状态。");
  }finally{if(run===seq)$("submit").disabled=false;}
}
function load(i){
  const {label,...ticket}=demo.examples[i];
  showTicket(ticket);
  if(sh){form.elements.district.value=ticket.district;updateOffices();}
  for(const [k,v] of Object.entries(ticket))form.elements.namedItem(k).value=v;
  Array.from($("samples").children).forEach((b,j)=>b.classList.toggle("active",i===j));
  if(snapshot) render(snapshot.results[i]);
  else analyze();
}
form.onsubmit=e=>{e.preventDefault();analyze();};
form.oninput=e=>{
  if(sh && [form.elements.district,form.elements.basis].includes(e.target)){
    form.elements.subdistrict.value="";
    form.elements.address.value="";
    if(e.target===form.elements.district)updateOffices();
  }
  showTicket(ticketData());
  seq++;
  $("submit").disabled=false;
  $("result").innerHTML=block("工单已修改，点击「开始研判」更新结果。");
  Array.from($("samples").children).forEach(b=>b.classList.remove("active"));
};
$("reset").onclick=()=>load(0);
$("close").onclick=()=>$("metrics").close();
async function init(){
  demo=snapshot ? snapshot.demo : await (await fetch(api+"/demo")).json();
  if(snapshot){
    for (const el of form.elements) el.disabled=true;
    $("submit").hidden=true;
    document.querySelector("nav a").hidden=true;
    document.querySelector(".notice").textContent="离线回放 · 可切换样例。启动服务后可编辑并提交新工单。";
  }
  $("meta").textContent=demo.count+" 个片段　 /　 BM25 + "+demo.encoder+"　 /　 "+demo.ranker;
  for(const district of demo.regions) form.elements.district.add(new Option(district,district));
  form.elements.department.add(new Option("未分派",""));
  for(const d of demo.departments||[]) form.elements.department.add(new Option(d,d));
  demo.examples.forEach(({label},i)=>{
    const b=document.createElement("button");
    b.textContent=label;
    b.onclick=()=>load(i);
    $("samples").appendChild(b);
  });
  if(sh){setupShanghai();load(0);return;}
  if(!snapshot)$("scope").innerHTML='<a class="source" href="/">← 上海试点</a>';
  const m=demo.benchmark;
  $("report").innerHTML=hint("离线基准 · LSA + Pairwise · "+m.queries+" 条合成查询，16 种表述各覆盖两个区。每条仅标注一条主责政策。")+
    table(["方案","R@1","R@5","R@10","MRR"],Object.entries(m.scores).map(([k,v])=>[k,...Object.values(v)]))+
    hint("rewrite 为改写后双路融合，rank 再加精排。样本规模小且使用人工词表，不代表真实业务表现。");
  $("bench").onclick=()=>$("metrics").showModal();
  load(0);
}
init().catch(()=>{$("result").innerHTML=block("初始化失败，请通过 FastAPI 启动本应用。");});
