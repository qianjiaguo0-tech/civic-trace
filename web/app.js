"use strict";
const $ = id => document.getElementById(id);
const form = $("form");
const safe = s => String(s ?? "—").replace(/[&<>"']/g, x=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[x]));
const table = (headers, rows) => '<div class="scroll"><table><thead><tr>'+headers.map(h=>'<th>'+safe(h)+'</th>').join("")+
  "</tr></thead><tbody>"+rows.map(r=>"<tr>"+r.map(v=>"<td>"+safe(v)+"</td>").join("")+"</tr>").join("")+"</tbody></table></div>";
const snapshot = window.civicPreview;
let demo, seq=0;
const block = s=>'<section>'+s+'</section>';
const hint = s=>'<p class="desc">'+safe(s)+'</p>';
function ticketData(){
  const fields=Object.fromEntries(new FormData(form));
  fields.returns=Number(fields.returns);
  return fields;
}
function showTicket(t){
  $("payload").textContent=JSON.stringify(t,null,2);
}
function traceItem(t,i,rounds){
  const round=rounds.find(x=>x.round===t.round);
  const queries=round ? round.queries.map(q=>
    '<div class="lookup"><b>'+safe(q.label)+'</b>　'+safe(q.query)+
    '<div class="sub">'+(q.added_ids.length?"新增 "+q.added_ids.map(safe).join(" · "):"没有新增证据")+
    '</div></div>').join("") : "";
  const tag=t.action==="request"?'<span class="badge">请求补查</span>':"";
  return '<article><h3>'+String(i+1).padStart(2,"0")+'　'+safe(t.node)+'　'+tag+
    '</h3><p>'+safe(t.detail)+'</p>'+queries+'</article>';
}
function render(r) {
  const answer = '<section class="hero"><div class="row"><span class="sub">建议承办部门</span><strong class="badge '+(r.manual?"warn":"")+'">'+
    safe(r.verdict)+'</strong></div><h2>'+safe(r.department||"暂不推荐")+'</h2><p>'+safe(r.explanation)+'</p></section>';
  const flow = '<div class="steps">'+r.trace.map((t,i)=>'<div class="step'+(t.round>1?" extra":"")+'"><span>'+(i+1)+'</span>'+safe(t.node)+'</div>').join('<b class="arrow">›</b>')+'</div>';
  const tabs=["依据溯源 · "+r.citations.length,"候选排序","执行记录 · "+r.attempts+" 轮"];
  const sourceRound=new Map();
  for (const round of r.rounds) for (const q of round.queries) {
    for (const id of q.added_ids) sourceRound.set(id,round.round);
  }
  const body = r.citations.map(d=>'<article><h3><span class="badge">'+({P:"政策",D:"权责",H:"参考"})[d.kind]+'</span>'+safe(d.source)+
    '</h3><p>'+safe(d.quote)+'</p><div class="sub">第 '+safe(sourceRound.get(d.id))+' 轮　·　'+safe(d.id)+'　·　'+safe(d.start)+' 至 '+safe(d.end)+
    '</div><details><summary>查看原文与归属</summary><p>'+safe(d.parent)+'<br>'+safe(d.district)+' / '+safe(d.department)+'</p></details></article>').join("");
  const panels=[
    body||hint("暂无可共同支持判责的条款和清单，请先补充信息。"),
    r.attempts ? hint("首轮查询　"+r.query)+(r.ranking.length ? table(["证据 ID","BM25","向量","RRF","精排"],r.ranking.map(d=>[d.id,d.bm25,d.dense,d.rrf,d.score]))+
      hint("首轮最多展示 10 条，前 5 条用于职责匹配。补查结果见执行记录。BM25 和向量列为名次，精排分数不代表概率。") : hint("没有适用的候选条款。")) : hint("未触发检索。"),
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
    const response=await fetch("/api/analyze",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(t)});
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
  for(const [k,v] of Object.entries(ticket))form.elements.namedItem(k).value=v;
  Array.from($("samples").children).forEach((b,j)=>b.classList.toggle("active",i===j));
  if(snapshot) render(snapshot.results[i]);
  else analyze();
}
form.onsubmit=e=>{e.preventDefault();analyze();};
form.oninput=()=>{
  showTicket(ticketData());
  seq++;
  $("submit").disabled=false;
  $("result").innerHTML=block("工单已修改，点击「开始研判」更新结果。");
  Array.from($("samples").children).forEach(b=>b.classList.remove("active"));
};
$("reset").onclick=()=>load(0);
$("close").onclick=()=>$("metrics").close();
async function init(){
  demo=snapshot ? snapshot.demo : await (await fetch("/api/demo")).json();
  if(snapshot){
    for (const el of form.elements) el.disabled=true;
    $("submit").hidden=true;
    document.querySelector("nav a").hidden=true;
    document.querySelector(".notice").textContent="离线回放 · 可切换样例。启动服务后可编辑并提交新工单。";
  }
  $("meta").textContent=demo.count+" 个片段　 /　 BM25 + "+demo.encoder+"　 /　 "+demo.ranker;
  for(const district of demo.regions) form.elements.district.add(new Option(district,district));
  form.elements.department.add(new Option("未分派",""));
  for(const d of demo.departments) form.elements.department.add(new Option(d,d));
  demo.examples.forEach(({label},i)=>{
    const b=document.createElement("button");
    b.textContent=label;
    b.onclick=()=>load(i);
    $("samples").appendChild(b);
  });
  const m=demo.benchmark;
  $("report").innerHTML=hint("离线基准 · LSA + Pairwise · "+m.queries+" 条合成查询，16 种表述各覆盖两个区。每条仅标注一条主责政策。")+
    table(["方案","R@1","R@5","R@10","MRR"],Object.entries(m.scores).map(([k,v])=>[k,...Object.values(v)]))+
    hint("rewrite 为改写后双路融合，rank 再加精排。样本规模小且使用人工词表，不代表真实业务表现。");
  $("bench").onclick=()=>$("metrics").showModal();
  load(0);
}
init().catch(()=>{$("result").innerHTML=block("初始化失败，请通过 FastAPI 启动本应用。");});
