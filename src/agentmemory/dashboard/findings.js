function hasRelativeFindingPath(path) {
  return typeof path === "string" &&
    path.trim() !== "" &&
    !path.startsWith("/") &&
    !path.startsWith("\\") &&
    !/^[a-zA-Z]:/.test(path) &&
    !path.split(/[\\/]+/).includes("..");
}

function inspectFinding(item) {
  openPanel(item.title);
  detail.append(element("p","Untrusted repository evidence. Review it before saving any instruction.","meta"),
    element("pre",JSON.stringify(item,null,2),"gitEvidence"));

  if (hasRelativeFindingPath(item.path)) {
    const actions = element("div","","actions");
    actions.append(copyAnalysis("Copy path", () => item.path, actions));
    detail.append(actions);
  }

  if (item.path) {
    const history = element("section", "", "gitDelta");
    detail.append(history);
    fileHistory(history, item.path);
  }

  if (item.review !== "pending") return;

  const action = element("select");
  action.setAttribute("aria-label","Review action");
  for (const [value,text] of [["decision","Save a decision"],["link","Link an active decision"],
      ["error","Save a verified fix"],["dismiss","Dismiss finding"]]) action.add(new Option(text,value));

  const title = element("input");
  title.placeholder = "Decision title or error";

  const body = element("textarea");
  body.placeholder = "Your rationale or verified solution";

  const link = element("select");
  for (const record of groups.Decisions) link.add(new Option(record.title,record.id));

  for (const control of [title,body,link]) control.setAttribute("aria-label",control.placeholder || "Active decision");

  action.onchange = () => {
    link.hidden = action.value !== "link";
    title.hidden = body.hidden = !["decision","error"].includes(action.value);
  };
  action.onchange();

  const submit = gitButton("Confirm review",async()=>{
    submit.disabled = true;
    try {
      await api("git/review",{key:item.id,action:action.value,title:title.value,body:body.value,
        record:action.value==="link" ? Number(link.value) : null});
      dialog.close();
      await load();
      notify("Review saved");
    } catch(error) { $("#message").textContent = error.message; }
    finally { submit.disabled = false; }
  },"primary");

  detail.append(action,title,body,link,submit);
}

function gitFindings(info) {
  const tabs = element("div","","actions");
  const content = element("section");
  surface.append(tabs,content);
  const items = info.items;
  const map = items.filter(i=>i.freshness==="current");

  function display(page) {
    for (const button of tabs.children) button.setAttribute("aria-pressed",String(button.textContent===page));
    content.replaceChildren();

    if (page==="Pre-change Review") return preflightPanel(content,items);
    if (page==="Architecture") return architecturePanel(content,items);
    if (page==="Hotspots" || page==="Decisions") return evidencePanel(content,page.toLowerCase());

    if (page === "Changes" || page === "Packages") {
      const host = element("section", "", "gitExtras");
      content.append(host);
      return page === "Changes" ? showGitComparison(host) : showPackages(host, items);
    }

    let rows = items;

    if (page==="Overview") {
      onboardingPanel(content,items);
      const languages = [...new Set(map.map(i=>i.language).filter(Boolean))];
      content.append(element("h2",languages.join(", ") || "Project inventory"),
        element("p","Test and CI paths indicate presence only. Static imports may miss dynamic references. File activity does not prove defects.","meta"));
      rows = items.filter(i=>["manifest","test","ci","revert","documentation","review","discrepancy"].includes(i.kind)).slice(0,12);
      if (!rows.length) rows = map.slice(0,8);
    }

    if (page==="Code map") {
      rows = map;
      content.append(element("p",info.excluded_bulk + " commits excluded from pair counts. Pairs require three shared changes.","meta"));
    }

    if (page==="Timeline") rows = items.filter(i=>i.date);

    const filters = element("div","","actions");

    const filter = (label,values) => {
      const select = element("select");
      select.setAttribute("aria-label",label);
      select.add(new Option(label,""));
      for (const value of values) select.add(new Option(value,value));
      filters.append(select);
      return select;
    };

    const kind = filter("All kinds",new Set(rows.map(i=>i.kind)));
    const pkg = filter("All packages", new Set(rows.map(i=>i.package).filter(Boolean)));
    const state = filter("All reviews",["pending","accepted","dismissed"]);
    const path = element("input");
    path.placeholder = "Filter by file";
    path.setAttribute("aria-label",path.placeholder);
    filters.append(path);

    const days = filter("All dates",["7","30","90","365"]);
    days.hidden = page!=="Timeline";

    if (page==="Review") rows = rows.filter(i=>i.review==="pending" || i.freshness==="needs_review");
    if (page!=="Overview") content.append(filters);

    const list = element("div","","gitRows");
    content.append(list);

    function draw(limit=40) {
      const matches = rows.filter(i=>(!pkg.value || i.package===pkg.value) && (!kind.value || i.kind===kind.value) && (!state.value || i.review===state.value)
        && (!days.value || i.date >= Date.now()/1000-86400*Number(days.value))
        && [i.path,i.other,i.previous].some(p=>p?.toLowerCase().includes(path.value.toLowerCase())));

      list.replaceChildren();
      if (!matches.length) list.append(element("p","No matching findings.","meta"));

      for (const item of matches.slice(0,limit)) {
        const row = gitButton("",()=>inspectFinding(item),"gitRow");
        const label = element("span",item.kind,"meta");
        const text = element("span");
        text.append(element("strong",item.subject || item.title),
          element("small",[item.path,item.other,...(item.entries||[]),...(item.dependencies||[])].filter(Boolean).join(" / "),"meta"));

        if (item.reason) text.append(element("small",item.reason));
        if (item.kind==="activity") text.append(element("small",item.commits+" commits / "+item.lines+" lines changed"));
        if (item.kind==="pair") text.append(element("small",item.shared+" of "+item.union+" commits"));

        row.append(label,text,element("span",item.basis+" / "+item.freshness+" / "+item.review,"meta"),
          element("code",item.commit.slice(0,8)));
        list.append(row);
      }

      if (matches.length>limit) list.append(gitButton("Show more",()=>draw(limit+40)));
    }

    filters.oninput = ()=>draw();
    draw();
  }

  for (const page of ["Overview","Pre-change Review","Architecture","Timeline","Changes","Code map","Packages","Hotspots","Decisions","Review"]) tabs.append(gitButton(page,()=>display(page)));
  display("Overview");
}
