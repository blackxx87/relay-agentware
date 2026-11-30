const el = id => document.getElementById(id);
const field = el("scenario");
const state = { cases: {}, busy: false, latest: null, detailKey: "" };

function make(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function setText(id, text) {
  if (el(id).textContent !== text) el(id).textContent = text;
}

async function request(path, body) {
  const options = body ? {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  } : {};
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error ?? "Request failed");
  return result;
}

function alert(message) {
  setText("alert", message ?? "");
  el("alert").hidden = !message;
}

function last(log, event) {
  return log.findLast(entry => entry.action === event)?.body;
}

function pretty(key) {
  return key.replaceAll("-", " ").replaceAll("_", " ");
}

function movement(move) {
  const place = ([team, slot]) => team + " / slot " + slot;
  return pretty(move.task) + " · " + move.hours + "h · " + place(move.from)
    + " → " + place(move.to);
}


function renderInputs() {
  const controls = state.cases[field.value]?.controls ?? {};
  const fields = [];
  for (const [key, spec] of Object.entries(controls)) {
    const group = make("div", undefined, "input-field");
    const input = make(spec.choices ? "select" : "input");
    input.id = "scenario-value-" + key;
    input.name = key;
    const label = make("label", spec.label);
    label.htmlFor = input.id;
    if (spec.choices) {
      for (const [value, text] of Object.entries(spec.choices)) {
        const option = make("option", text);
        option.value = value;
        input.append(option);
      }
    } else {
      input.type = "number";
      input.min = spec.min;
      input.max = spec.max;
      input.step = 1;
      input.required = true;
      input.setAttribute("aria-describedby", input.id + "-range");
    }
    input.value = spec.default;
    group.append(label, input);
    if (!spec.choices) {
      const range = make("small", spec.min + "–" + spec.max + " " + spec.unit);
      range.id = input.id + "-range";
      group.append(range);
    }
    fields.push(group);
  }
  el("input-fields").replaceChildren(...fields);
  setText("input-hint", fields.length ? fields.length + " adjustable inputs" : "Default scenario");
}

function runScenario(mode) {
  const form = el("scenario-inputs");
  if (!form.reportValidity()) {
    el("input-panel").open = true;
    form.reportValidity();
    return;
  }
  const inputs = Object.fromEntries([...form.querySelectorAll("[name]")].map(input =>
    [input.name, input.type === "number" ? input.valueAsNumber : input.value]));
  doAction("/api/run", {scenario: field.value, mode, inputs});
}

function renderMetrics(decision, current, verified, armed) {
  const projected = decision?.proposal_impact ?? decision?.impact;
  const groups = ["equipment", "load"];
  let key;
  let group;
  for (const section of groups) {
    const entries = Object.entries(projected?.[section] ?? {});
    const issue = entries.find(([, value]) => value.used > value.limit);
    if (issue) {
      [key] = issue;
      group = section;
      break;
    }
  }
  if (!key && projected) {
    group = "load";
    const entries = Object.entries(projected.load);
    const choice = entries.find(([name, value]) =>
      value.used !== decision.before.load[name]?.used || value.limit !== decision.before.load[name]?.limit);
    key = choice?.[0] ?? entries[0]?.[0];
  }
  const block = el("metrics");
  block.hidden = !key;
  if (!key) return;
  const location = key.replace("/", " · slot ");
  const captured = [
    ["Before", decision.before[group][key], ""],
    [decision.proposal_impact ? "If approved" : "Detected", projected[group][key], ""],
    [verified ? "Verified" : armed ? "Stored" : "At stop", current?.[group][key], verified ? "good" : ""],
  ];
  block.replaceChildren(...captured.map(([label, value, tone]) => {
    const card = make("div", undefined, "metric");
    card.dataset.tone = value && value.used > value.limit ? "warn" : tone;
    card.append(make("div", label, "metric-label"),
      make("div", value ? value.used + " / " + value.limit + " h" : "—", "metric-number"),
      make("small", location));
    return card;
  }));
}

function renderDecision(decision, stateView, inputs) {
  const box = el("decision");
  if (!decision) {
    box.replaceChildren(make("p", "The decision appears after the source check"));
    return;
  }
  const children = [
    make("p", "Evidence " + decision.source_reference + " · version " + decision.source_version),
    make("p", decision.reason[0].toUpperCase() + decision.reason.slice(1)),
  ];
  if (inputs) {
    const list = make("ul");
    for (const item of Object.values(inputs)) {
      list.append(make("li", item.label + " · " + item.display + (item.changed ? " (adjusted)" : "")));
    }
    children.push(make("p", "Inputs used for this run"), list);
  }
  const issues = (decision.proposal_impact ?? decision.impact).issues;
  if (issues.length) {
    const list = make("ul");
    for (const issue of issues) list.append(make("li", issue));
    children.push(list);
  }
  if (decision.moves.length) {
    const list = make("ul");
    for (const move of decision.moves) list.append(make("li", movement(move)));
    children.push(list);
  }
  if (decision.search) {
    const count = decision.search.checked;
    children.push(make("p", "Checked " + count + (count === 1 ? " alternative" : " alternatives") +
      (decision.search.feasible_at_best_size ? " · " + decision.search.feasible_at_best_size + " feasible at the selected size" : "")));
    if (decision.outcome === "review" && decision.search.rejected?.length) {
      const rejected = decision.search.rejected.flatMap(alternative => alternative.issues);
      const newIssues = [...new Set(rejected)].filter(issue => !issues.includes(issue));
      if (newIssues.length) {
        const constraints = make("ul");
        for (const issue of newIssues.slice(0, 3)) constraints.append(make("li", issue));
        children.push(make("p", "What blocked the attempted repair"), constraints);
      }
    }
  }
  if (decision.affected_commitments.length) {
    const list = make("ul");
    for (const name of decision.affected_commitments) {
      const promise = stateView.observed.commitments[name];
      if (promise) list.append(make("li", name + " · planned slot " + promise.finish + " · promised slot " + promise.promised));
    }
    if (list.children.length) children.push(make("p", "Affected commitments"), list);
  }
  if (decision.review_route) {
    children.push(make("p", "Suggested review queue · " + pretty(decision.review_route.label)));
  }
  box.replaceChildren(...children);
}

function renderAudit(entries) {
  const box = el("audit");
  if (!entries.length) {
    box.replaceChildren(make("p", "Tool calls and receipts appear here as they happen"));
    return;
  }
  const list = make("ol", undefined, "audit-list");
  for (const entry of entries) {
    const time = new Date(entry.at_ns / 1e6).toISOString().slice(11, 23);
    const item = make("li");
    item.append(make("code", time + " UTC"), document.createTextNode(" — " + pretty(entry.action)));
    if (entry.body.source) item.append(document.createTextNode(" · " + entry.body.source));
    if (entry.body.reference) item.append(document.createTextNode(" · " + entry.body.reference));
    if (Number.isInteger(entry.body.revision)) item.append(document.createTextNode(" · revision " + entry.body.revision));
    if (entry.body.readback) item.append(document.createTextNode(" · " + pretty(entry.body.readback)));
    if (entry.body.plan_hash) item.append(make("code", " · SHA-256 " + entry.body.plan_hash.slice(0, 12)));
    list.append(item);
  }
  box.replaceChildren(list);
}

function showState(view) {
  state.latest = view;
  const killed = !view.armed;
  const running = view.worker === "running";
  const item = state.cases[view.scenario ?? field.value];
  const events = view.audit ?? [];
  const activeJob = events.findLast(entry => entry.action === "claimed")?.job;
  const jobEvents = activeJob ? events.filter(entry => entry.job === activeJob) : [];
  const decision = last(jobEvents, "decided");
  const receipt = last(jobEvents, "readback");
  const stop = last(events, "operator_stop");
  const verified = receipt?.readback === "current" && receipt?.revision === view.revision;
  if (item) {
    setText("category", item.domain.toUpperCase());
    setText("result-title", item.label);
    setText("summary", item.intro.replace(/\.$/, ""));
  }

  const flag = killed ? "stopped" : running ? "running" : view.worker === "error" ? "error" : "ready";
  el("agent-status").dataset.state = flag;
  setText("agent-status", { stopped: "Stopped", running: "Running", error: "Error", ready: "Ready" }[flag]);
  field.disabled = running || state.busy;
  const disableInputs = running || killed || state.busy || !field.value;
  el('run-variant').disabled = disableInputs;
  el('reset-inputs').disabled = disableInputs;
  for (const input of el('scenario-inputs').querySelectorAll('[name]')) input.disabled = disableInputs;
  el("run").disabled = running || killed || state.busy || !field.value;
  el("kill").disabled = running || killed || state.busy || !field.value;
  el("stop").disabled = !view.scenario || killed || state.busy;
  el("arm").hidden = !killed;
  el("arm").disabled = running || state.busy;
  el("readback").hidden = !verified && !killed && !receipt;
  const underReview = verified && receipt.outcome === "review";
  el("readback").dataset.tone = killed || !verified || underReview ? "warn" : "good";
  setText("readback", killed ? "Writes blocked" : underReview ? "Review verified"
    : verified ? "Board verified" : "Check readback");

  let message = "Run the scenario to see the persisted result";
  if (running) message = last(events, "adapter_stalled") ? "Write pending · adapter stalled"
    : !activeJob && view.mode === "normal" ? "Listening for an update from the source"
    : decision ? "Applying the decision at the board boundary" : "Reading source and board evidence";
  if (verified) {
    const labels = {
      recover: receipt.moves.map(move => pretty(move.task) + " (" + move.hours + "h)").join(", ")
        + " moved · " + decision.affected_commitments.length + " affected commitments checked",
      review: "Review recorded · " + decision.reason,
      resolved: "Review resolved · verified approval is on the board",
      observe: "Update recorded · delivery plan fits capacity",
      approved: "Owner authorization applied · board verified",
      approval_declined: "Authorization needs review · " + decision.reason,
    };
    message = labels[receipt.outcome] ?? "Board readback confirmed";
  } else if (!running && receipt) {
    message = "Verification needs attention · " + pretty(receipt.readback);
  }
  if (killed) {
    message = "Stopped · " + (stop?.cancelled.length ?? 0) + " cancelled · board revision " + view.revision;
  } else if (events.at(-1)?.action === "operator_arm") {
    message = "Ready for a new run · cancelled work stays cancelled";
  }
  if (view.worker === "error") message = "Worker exited with an error · inspect the live audit trail";
  setText("outcome", message);

  const stageEvents = ["observed", "decided", "board_committed", "readback"];
  const progress = el("stages");
  progress.hidden = !view.scenario;
  const applyLabel = decision?.outcome === "review" ? "Record review" : "Apply";
  if (progress.children[2].textContent !== applyLabel) progress.children[2].textContent = applyLabel;
  let firstOpen = false;
  for (const [index, item] of [...progress.children].entries()) {
    const complete = jobEvents.some(entry => entry.action === stageEvents[index]);
    item.dataset.state = complete ? "done" : !firstOpen && killed ? "stopped"
      : !firstOpen && running ? "current" : "";
    if (!complete) firstOpen = true;
  }
  setText("decision-hint", decision ? "Source " + decision.source_version + " · " + decision.outcome : "Source, options and commitments");
  setText("audit-hint", events.length ? events.length + " recorded events" : "Waiting for a run");
  el("proof-actions").hidden = !view.proof_head;
  if (view.proof_head) setText("proof-head", "SHA-256 " + view.proof_head);
  setText("stop-hint", killed ? "Writes blocked until re-armed" : "Try stopping a pending write");
  el("kill-receipt").hidden = !stop;
  if (stop) {
    const initial = last(events, "board_initialized");
    const unchanged = initial?.plan_hash === view.plan_hash && view.revision === initial.revision;
    const integrity = unchanged ? " · board unchanged" : "";
    const supervised = last(events, "supervisor_stopped");
    const exitLabel = supervised?.worker_exit === "terminated" ? "stalled worker terminated"
      : running ? "waiting for worker exit" : "worker exited";
    setText("kill-receipt", "Stopped at revision " + stop.last_committed_revision + " · "
      + stop.cancelled.length + " cancelled · " + exitLabel + integrity);
  }

  const distinct = [view.scenario, view.worker, events.at(-1)?.at_ns].join("/");
  if (distinct !== state.detailKey) {
    state.detailKey = distinct;
    renderMetrics(decision, view.observed, verified, view.armed);
    renderDecision(decision, view, last(events, "scenario_inputs"));
    renderAudit(events);
  }
}

function renderSuite(report) {
  if (!report?.scenarios) return;
  const variants = report.input_combinations ?? [];
  const summary = report.scenarios.length + " scenarios · " + variants.length + " variants";
  setText("suite-hint", summary);
  const box = el("suite");
  const caseList = make("ul");
  for (const item of report.scenarios) caseList.append(make("li", item.label + " · " + pretty(item.outcome) + " · " + item.readback));
  const checks = make("details");
  checks.append(make("summary", "Technical checks (" + report.checks.length + ")"));
  const checksList = make("ul");
  for (const check of report.checks) checksList.append(make("li", check.label + " · " + check.result));
  checks.append(checksList);
  const variations = make("details");
  variations.append(make("summary", "Input variations (" + variants.length + ")"));
  const variantList = make("ul");
  for (const entry of variants) {
    const values = Object.values(entry.inputs).filter(input => input.changed)
      .map(input => input.label + " " + input.display).join(" · ");
    variantList.append(make("li", entry.label + " · " + values + " · " + pretty(entry.outcome)));
  }
  variations.append(variantList);
  const trap = report.trap_pack;
  const trapText = trap ? "Official Trap Pack · " + trap.rejected + "/" + trap.total
    + " rejected at the authority boundary · " + trap.board_mutations + " board writes" : "Trap Pack evidence unavailable";
  const liveCount = report.live_triggers?.length ?? 0;
  const drills = report.stop_drills?.length ?? 0;
  const parameterCount = (report.parameter_space ?? []).reduce((total, row) => total + row.combinations, 0);
  const coverage = make("p", new Intl.NumberFormat("en-US").format(parameterCount) + " planner input combinations");
  box.replaceChildren(make("p", liveCount + " live-trigger runs · " + drills + " stalled-worker stops"),
    coverage, make("p", trapText), caseList, variations, checks);
}

let actionVersion = 0;

async function doAction(path, body) {
  if (state.busy) return;
  state.busy = true;
  actionVersion++;
  if (state.latest) showState(state.latest);
  alert(null);
  try {
    await request(path, body);
    state.latest = await request("/api/state");
  } catch (error) {
    alert(error.message);
  } finally {
    state.busy = false;
    actionVersion++;
    if (state.latest) showState(state.latest);
  }
}

async function poll() {
  const started = actionVersion;
  try {
    const data = await request("/api/state");
    if (started === actionVersion && !state.busy) showState(data);
  } catch (error) {
    alert(error.message);
  }
  window.setTimeout(poll, 160);
}

async function start() {
  try {
    state.cases = await request("/api/cases");
    for (const [key, item] of Object.entries(state.cases)) {
      const option = make("option", item.label);
      option.value = key;
      field.append(option);
    }
    renderInputs();
    field.addEventListener("change", () => {
      renderInputs();
      if (state.latest) showState(state.latest);
    });
    el("run").addEventListener("click", () => runScenario("normal"));
    el("kill").addEventListener("click", () => runScenario("stop-test"));
    el("scenario-inputs").addEventListener("submit", event => {
      event.preventDefault();
      runScenario("normal");
    });
    el("reset-inputs").addEventListener("click", renderInputs);
    el("stop").addEventListener("click", () => doAction("/api/stop", {}));
    el("arm").addEventListener("click", () => doAction("/api/arm", {}));
    poll();
    renderSuite(await request("/api/evidence"));
  } catch (error) {
    alert(error.message);
  }
}
start();
