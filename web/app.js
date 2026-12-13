"use strict";
const $ = id => document.getElementById(id);
let pause, saved = {}, busy = false;
const storageKey = "scout.workflow";
let workflow = sessionStorage.getItem(storageKey);
function remember(id) {
  workflow = id;
  if (id) sessionStorage.setItem(storageKey,id);
  else sessionStorage.removeItem(storageKey);
}
function recoverable() {
  $("recover").hidden = !workflow;
}
$("recover").onclick = () => task("Checking request status…", restore);
async function restore() {
  render(await api({action:"status"}));
}

function add(parent, tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  parent.append(node);
  return node;
}
function show(id) {
  for (const name of ["home", "dialog", "report"]) $(name).hidden = name !== id;
  window.scrollTo(0, 0);
}
async function api(data) {
  const id = workflow;
  for (let poll=0; poll<90; poll++) {
    let response, result;
    try {
      response = await fetch("/api", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({...data,workflow:id}), signal:AbortSignal.timeout(120000)
      });
      result = await response.json();
    } catch {
      throw Error("Connection interrupted. Check request status before starting again.");
    }
    if (id !== workflow) throw Error("Request changed. Check its current status.");
    if (!response.ok) {
      if (data.action === "status" && response.status === 409) {
        remember(null);
        pause=null;
        show("home");
      }
      throw Error(result.error || "Request failed. Refresh and try again.");
    }
    if (result.kind !== "running") return result;
    $("busy").textContent="Still working. Checking progress without repeating your search…";
    await new Promise(resolve => setTimeout(resolve,2000));
    data={action:"status"};
  }
  throw Error("Still running. Check request status again shortly.");
}
async function task(message, work) {
  if (busy) return;
  busy = true;
  $("error").hidden = true;
  $("recover").hidden = true;
  $("busy").textContent = message;
  $("busy").hidden = false;
  const buttons = document.querySelectorAll("button, input:not(:disabled), textarea, select");
  buttons.forEach(b => b.disabled = true);
  try { await work(); }
  catch (e) {
    $("error").textContent = e.message;
    $("error").hidden = false;
    recoverable();
    window.scrollTo(0, 0);
  } finally {
    busy = false;
    $("busy").hidden = true;
    buttons.forEach(b => b.disabled = false);
    $("use").disabled = !saved.work_mode && !saved.currency;
  }
}
function preferences(data) {
  saved = data;
  const label = [saved.work_mode, saved.currency].filter(Boolean).join(" · ");
  $("saved").textContent = label || "None saved";
  $("forget").hidden = !label;
  $("use").disabled = !label;
  if (!label) $("use").checked = false;
}
$("forget").onclick = () => task("Clearing preferences…", async () => preferences(await api({action:"forget"})));
$("request").onsubmit = e => {
  e.preventDefault();
  task("Reading the request and preparing your plan…", async () => {
    const target = +$("target").value, budget = +$("budget").value;
    if (target > budget) throw Error("The record cap must cover the target.");
    if (!$("query").value.trim()) throw Error("Enter a role and location.");
    remember(crypto.randomUUID().replaceAll("-",""));
    render(await api({action:"start", query:$("query").value, target, budget, use_preferences:$("use").checked}));
  });
};
for (const b of document.querySelectorAll(".back")) {
  b.onclick = () => task("Closing run…", async () => {
    if (pause) await api({action:"cancel", token:pause.token}).catch(() => {});
    pause = null;
    remember(null);
    show("home");
    $("query").focus();
  });
}
function field(parent, label, name, value, type="text") {
  const input = add(add(parent,"label",label), "input");
  input.name = name;
  input.type = type;
  input.value = value ?? "";
  input.required = name !== "currency";
  return input;
}
function render(data) {
  pause = null;
  if (data.kind === "report") return report(data, false);
  if (data.kind === "stop") { remember(null); show("home"); throw Error(data.message); }
  pause = data;
  const fields = $("fields");
  fields.replaceChildren();
  if (data.kind === "questions") {
    $("stage").textContent = "Clarification";
    $("heading").textContent = "A little more detail";
    data.questions.forEach(q => add(fields, "p", q));
    const answer = add(add(fields,"label","Your answer"),"textarea");
    answer.name = "reply";
    answer.required = true;
    answer.maxLength = 2000;
    $("approve").textContent = "Continue →";
  } else {
    const p = data.plan;
    $("stage").textContent = data.expansion ? "Expansion " + data.expansion + " of 2" : "Search plan";
    $("heading").textContent = "Review before searching";
    add(fields, "p", data.spent + " of " + data.budget + " records used. Gemini orders all approved titles.");
    for (const [key,value] of Object.entries(data.requirements || {}))
      add(fields,"p",key.replaceAll("_"," ")+": "+value);
    if (data.error) add(fields, "strong", data.error);
    field(fields, "Title variants, separated by semicolons", "titles", p.title_variants.join("; "));
    if (data.expansion) {
      add(fields, "p", p.location + " · " + p.start_date + " to " + p.end_date + " · Target " + p.target_count +
        ". Only titles can change while combining results.");
    } else {
      const grid = add(fields,"div",undefined,"grid");
      field(grid,"Location","location",p.location);
      field(grid,"Country code","country_code",p.country_code).pattern = "[a-zA-Z]{2}";
      const start=field(grid,"From","start_date",p.start_date,"date");
      const end=field(grid,"Through","end_date",p.end_date,"date");
      end.max=p.end_date;
      start.max=end.value;
      end.min=start.value;
      start.onchange=()=>end.min=start.value;
      end.onchange=()=>start.max=end.value;
      const target = field(grid,"Target ads","target_count",p.target_count,"number");
      target.min=1; target.max=data.budget;
      field(grid,"Currency (optional)","currency",p.currency).pattern = "[a-zA-Z]{3}";
      const mode = add(add(grid,"label","Work mode"),"select");
      mode.name="work_mode";
      for (const value of ["","Remote","Hybrid","On-site"]) add(mode,"option",value || "Any").value=value;
      mode.value=p.work_mode || "";
      const label = add(fields,"label");
      const check = add(label,"input");
      check.type="checkbox"; check.name="remember";
      label.append(" Save work mode and currency on this device for future reviews");
    }
    $("approve").textContent = "Approve and search →";
  }
  show("dialog");
  $("heading").focus();
}
$("pause").onsubmit = e => {
  e.preventDefault();
  const f = Object.fromEntries(new FormData(e.currentTarget));
  task(pause.kind === "plan" ? "Searching and checking evidence. This may take a few minutes…" : "Reviewing your answer…", async () => {
    let answer = f.reply?.trim();
    if (pause.kind === "plan") {
      answer = {title_variants:f.titles.split(";").map(t => t.trim()).filter(Boolean)};
      if (!pause.expansion) Object.assign(answer, {location:f.location.trim(),country_code:f.country_code.toLowerCase(),
        start_date:f.start_date,end_date:f.end_date,target_count:+f.target_count,
        currency:f.currency.toUpperCase() || null,work_mode:f.work_mode || null});
    }
    if (!answer) throw Error("Please enter an answer.");
    const next = await api({action:"resume", token:pause.token, answer});
    render(next);
    if (f.remember && !next.error && next.kind !== "stop") {
      preferences(await api({action:"save",preferences:{currency:answer.currency,work_mode:answer.work_mode}}));
    }
  });
};
function download(id, name, text, type) {
  $(id).onclick = () => {
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([text],{type}));
    link.download=name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href),1000);
  };
}
function report(data, sample) {
  const b=data.brief, s=b.statistics, p=s.compensation, r=b.recommendations, el=$("results");
  const view=data.display, c=b.coverage, notes=b.run_notes;
  $("label").textContent=(sample ? "Saved sample" : "Live brief")+" · Analyzed "+view.date;
  $("title").textContent=b.request.role+" · "+b.request.location;
  $("summary").textContent=b.summary.join(" ");
  download("md","brief.md",data.markdown,"text/markdown");
  download("json","brief.json",JSON.stringify(b,null,2),"application/json");
  el.replaceChildren();
  const numbers=new Map(b.sources.map((source,i)=>[source.posting_id,i+1]));
  function card(title,cls="") {
    const section=add(el,"section",undefined,"card "+cls);
    add(section,"h2",title);
    return section;
  }
  function fold(parent,title) {
    const detail=add(parent,"details");
    add(detail,"summary",title);
    return detail;
  }
  function cite(parent,ids) {
    const line=add(parent,"div",undefined,"citations");
    for (const id of ids) {
      const link=add(line,"a",numbers.get(id));
      link.href="#ad-"+numbers.get(id);
      link.setAttribute("aria-label","View source "+numbers.get(id));
      link.onclick=e=>{
        e.preventDefault();
        sources.open=true;
        $("ad-"+numbers.get(id)).focus();
      };
    }
  }
  function evidence(parent,item) {
    const d=fold(parent,item.confidence+" confidence · "+item.supporting_count+
      (item.supporting_count===1 ? " supporting ad" : " supporting ads"));
    add(d,"p",item.confidence_reason);
    cite(d,item.evidence_ids);
  }
  if (c?.incomplete) {
    const warning=add(el,"div",undefined,"caution");
    add(warning,"strong","Incomplete evidence");
    for (const text of notes.warnings) add(warning,"p",text);
  }
  const metrics=add(el,"div",undefined,"metrics");
  for (const [label,value] of [["Confirmed ads",s.relevant_count],["Known employers",c?.distinct_employers ?? "—"],
    ["Past seven days",s.recent_count],["Pay disclosure",view.disclosure_rate]])
    add(add(metrics,"div",label,"card"),"strong",value);

  const demand=card("Hiring outlook","outlook");
  add(demand,"strong",b.hiring_outlook?.category || "Insufficient evidence","signal");
  if (b.hiring_outlook) add(demand,"p",b.hiring_outlook.reason);
  add(demand,"small","Advertising pressure only. Candidate supply and time to hire are unknown.");
  const market=card("Market demand");
  add(market,"small","Searched "+view.window);
  if (b.insights.length) {
    add(market,"p",b.insights[0].finding);
    evidence(market,b.insights[0]);
  }
  add(market,"p",view.coverage.join(" · "),"coverage");

  const pay=card("Compensation");
  add(pay,"p",view.disclosure);
  if (view.amounts.length) {
    const amounts=add(pay,"div",undefined,"amounts");
    for (const [label,value] of view.amounts) add(add(amounts,"div",label),"strong",value);
    const item=b.insights.at(-1);
    if (p.sample_size===1) add(pay,"p","A single value or range midpoint cannot establish market pay.");
    evidence(pay,item);
  }
  if (!r.salary_band) add(pay,"strong","No salary band recommended");
  if (Object.keys(p.exclusions).length) {
    const skipped=fold(pay,"Why ads were excluded from pay statistics");
    for (const [reason,ids] of Object.entries(p.exclusions)) {
      add(skipped,"p",reason);
      cite(skipped,ids);
    }
  }
  const advice=card("Recommendations","actions");
  for (const [label,value] of [
    ["Suggested title",r.suggested_title ? r.suggested_title+". "+(r.title_reason || "") : r.title_reason],
    ["Pay approach",r.pay_action],["Skills to emphasize",r.priority_skills.join(", ")],
    ["Job description",r.skill_action],["Hiring approach",r.hiring_action]]) {
    if (value) {
      const row=add(advice,"div");
      add(row,"strong",label);
      add(row,"span",value);
    }
  }

  for (const [label,rows] of [["Most mentioned skills",s.skills],["Leading employers",s.top_employers]]) {
    if (!rows.length) continue;
    const group=card(label);
    add(group,"small","Share of all confirmed ads. Expand a row to see the sources.");
    if (rows===s.top_employers) add(group,"p",view.employer_note);
    let extra;
    rows.forEach((item,index)=>{
      if (index===8) extra=fold(group,"More skills");
      const row=add(extra || group,"details",undefined,"fact");
      const line=add(row,"summary",undefined,"skill");
      add(line,"span",item.name);
      const bar=add(line,"progress");
      bar.max=100; bar.value=item.percentage; bar.setAttribute("aria-label",item.name);
      add(line,"span",item.count+" · "+item.percentage+"%");
      const insight=rows===s.skills && index<3 ? b.insights[index+1] : null;
      if (insight) add(row,"p",insight.confidence+" confidence. "+insight.confidence_reason);
      cite(row,item.posting_ids);
    });
  }
  const limits=card("Evidence and limitations");
  for (const t of [...notes.warnings,...notes.limitations]) add(limits,"p",t);
  const sources=fold(el,"Sources ("+b.sources.length+")");
  const list=add(sources,"ol");
  for (const src of b.sources) {
    const li=add(list,"li");
    li.id="ad-"+numbers.get(src.posting_id); li.tabIndex=-1;
    if (src.source_url && /^https?:\/\//i.test(src.source_url)) {
      const a=add(li,"a",src.title); a.href=src.source_url; a.target="_blank"; a.rel="noreferrer";
    } else add(li,"strong",src.title);
    add(li,"p",[src.company || "Unknown employer",src.location,src.posted_date,src.posting_id].filter(Boolean).join(" · "));
    if (view.source_pay[src.posting_id]) add(li,"p",view.source_pay[src.posting_id]);
    if (src.skill_mentions.length) add(li,"small",src.skill_mentions.join(", "));
  }
  const history=fold(el,"Run notes and technical appendix");
  add(history,"p",notes.original_request);
  for (const turn of notes.clarifications) {
    add(history,"strong",turn.questions.join(" "));
    add(history,"p",turn.answer);
  }
  add(history,"pre",JSON.stringify({requirements:b.request,...notes},null,2));
  show("report");
  $("title").focus();
}
for (const b of document.querySelectorAll("[data-sample]")) {
  b.onclick=()=>task("Opening sample…",async()=>report(await (await fetch("/"+b.dataset.sample)).json(),true));
}
task("Restoring workspace…", async () => {
  preferences(await api({action:"preferences"}).catch(() => ({})));
  if (workflow) await restore();
});
