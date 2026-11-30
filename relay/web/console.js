const el = id => document.getElementById(id);
const field = el("scenario");
const textileCase = "textile-shift";
const state = { cases: {}, busy: false, latest: null, detailKey: "", offline: false, actionError: null };

function make(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function setText(id, text) {
  if (el(id).textContent !== text) el(id).textContent = text;
}

const viewButtons = [...document.querySelectorAll("[data-show]")];
const viewPanels = [...document.querySelectorAll("[data-views]")];

function showView(name) {
  for (const button of viewButtons) {
    if (button.dataset.show === name) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
  }
  for (const panel of viewPanels) panel.hidden = !panel.dataset.views.split(" ").includes(name);
}

for (const button of viewButtons) {
  button.addEventListener("click", () => showView(button.dataset.show));
}

async function request(path, body) {
  const options = body ? {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  } : {};
  const controller = new AbortController();
  const deadline = window.setTimeout(() => controller.abort(), 4500);
  try {
    const response = await fetch(path, {...options, signal:controller.signal});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error ?? "Request failed");
    return result;
  } finally {
    window.clearTimeout(deadline);
  }
}

function showAlert() {
  const message = state.offline ? "Connection lost. The local console will retry automatically." : state.actionError;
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
  setText("dataset", state.cases[field.value]?.data ?? "Synthetic sandbox data");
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
  setText("input-hint", fields.length ? fields.length + (fields.length === 1 ? " adjustable input" : " adjustable inputs") : "Fixed public record");
  if (!fields.length) fields.push(make("p", "This case uses a fixed public record"));
  el("input-fields").replaceChildren(...fields);
}

async function runScenario(mode) {
  const form = el("scenario-inputs");
  if (!form.checkValidity()) {
    showView("scenarios");
    el("input-panel").open = true;
    form.reportValidity();
    return;
  }
  const inputs = Object.fromEntries([...form.querySelectorAll("[name]")].map(input =>
    [input.name, input.type === "number" ? input.valueAsNumber : input.value]));
  showView("run");
  el("decision-panel").open = false;
  el("audit-panel").open = false;
  const scenario = field.value;
  const started = await doAction("/api/run", {scenario, mode, inputs});
  if (started && scenario === textileCase && mode === "normal") {
    showView("evidence");
    el("evidence-title").focus();
  }
}

function renderMetrics(decision, current, origin, verified, armed) {
  const block = el("metrics");
  const projected = decision?.proposal_impact ?? decision?.impact;
  const finalLabel = verified ? "Verified" : armed ? "Stored" : "At stop";
  block.hidden = !projected;
  if (!projected) return;

  const series = [decision.before, projected, current];
  const kind = origin?.kind;
  const target = origin?.target;
  const context = kind === "dependency" ? "milestones" : kind === "approval" ? "approvals" : null;
  let values, location;
  let projectLabel = decision.proposal_impact ? "If approved" : "Detected";
  if (context && target in (projected[context] ?? {})) {
    location = pretty(target) + (context === "milestones" ? " milestone" : " approval");
    values = series.map(row => {
      const value = row?.[context]?.[target];
      return {
        text: value === undefined ? "—" : context === "milestones" ? "Slot " + value : value ? "Approved" : "On hold",
        warning: context === "approvals" && value === false,
      };
    });
    projectLabel = "Source update";
  } else {
    const equipment = kind === "availability" && target in projected.equipment;
    const overload = ["equipment", "load"].map(group =>
      [group, Object.entries(projected[group]).find(([, value]) => value.used > value.limit)?.[0]]);
    const [group, exceeded] = equipment ? ["equipment", target] : overload.find(([, key]) => key) ?? ["load", null];
    const entries = Object.entries(projected[group]);
    const changed = entries.find(([key, value]) =>
      value.used !== decision.before[group][key]?.used || value.limit !== decision.before[group][key]?.limit);
    const key = exceeded ?? changed?.[0] ?? entries[0]?.[0];
    if (!key) {
      block.hidden = true;
      return;
    }
    location = key.replace("/", " · slot ");
    values = series.map(row => {
      const value = row?.[group]?.[key];
      return {text:value ? value.used + " / " + value.limit + " h" : "—",
              warning:value && value.used > value.limit};
    });
  }
  const labels = ["Before", projectLabel, finalLabel];
  block.replaceChildren(...values.map(({text, warning}, index) => {
    const card = make("div", undefined, "metric");
    card.dataset.tone = warning ? "warn" : index === 2 && verified ? "good" : "";
    card.append(make("div", labels[index], "metric-label"), make("div", text, "metric-number"), make("small", location));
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
  const provenance = last(stateView.audit ?? [], "source_provenance");
  if (provenance?.record?.html_url) {
    const link = make("a", provenance.record.html_url);
    link.href = provenance.record.html_url;
    link.rel = "noopener noreferrer";
    const description = make("p", provenance.mode + " · " + provenance.record.published_at
      + " · mapped to slot " + provenance.mapped_slot + " " + provenance.timezone);
    description.append(document.createTextNode(" · "), link);
    children.push(description);
  }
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
    const inStorage = stateView.armed && last(stateView.audit ?? [], "readback")?.readback === "current";
    children.push(make("p", inStorage ? "Applied moves" : "Proposed moves"), list);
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
        for (const issue of newIssues.slice(-3)) constraints.append(make("li", issue));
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

function renderTextile(result) {
  const panel = el("textile-verification");
  panel.hidden = !result;
  if (!result) {
    el("textile-unchanged").open = false;
    return;
  }
  setText("textile-machine", result.machine);
  setText("textile-operation", result.task + " · " + result.product);
  setText("textile-original", result.from_local_shift_time);
  setText("textile-verified", result.to_local_shift_time);
  setText("textile-intervals", result.unchanged_machine_assignments + " assignments unchanged · "
    + result.overlaps + " overlaps across " + result.checked_machine_assignments + " intervals");
  el("textile-source").href = result.source;
  setText("textile-source", result.source_credit);
  setText("textile-simulation", "Simulated one-hour outage at " + result.from_local_shift_time
    + " · Authorized recovery starts " + result.authorized_starts.join(" and "));
  el("textile-schedule").replaceChildren(...result.unchanged_schedule.map(row =>
    make("li", row.start + "–" + row.end + " · " + row.task + (row.product ? " · " + row.product : ""))));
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
  const origin = last(jobEvents, "queued");
  const receipt = last(jobEvents, "readback");
  const stop = last(events, "operator_stop");
  const textile = last(events, "textile_readback");
  const textileError = last(events, "textile_readback_failed");
  const textileNormal = view.scenario === textileCase && view.mode === "normal";
  const verified = receipt?.readback === "current" && receipt?.revision === view.revision
    && (!textileNormal || textile?.revision === view.revision);
  if (item) {
    setText("category", item.domain.toUpperCase());
    setText("result-title", item.label);
    setText("summary", item.intro.replace(/\.$/, ""));
  }

  const different = Boolean(view.scenario && field.value !== view.scenario);
  el("last-run").hidden = !different;
  if (different) setText("last-run", "Last run · Next selected scenario is " + state.cases[field.value].label);

  const flag = state.offline ? "offline" : killed ? "stopped"
    : running ? "running" : view.worker === "error" ? "error" : "ready";
  el("agent-status").dataset.state = flag;
  setText("agent-status", {offline:"Offline", stopped:"Stopped", running:"Running", error:"Error", ready:"Ready"}[flag]);
  field.disabled = running || state.busy || state.offline;
  const disableInputs = running || killed || state.busy || state.offline || !field.value;
  el('run-variant').disabled = disableInputs;
  el('reset-inputs').disabled = disableInputs;
  for (const input of el('scenario-inputs').querySelectorAll('[name]')) input.disabled = disableInputs;
  el("run").disabled = disableInputs;
  el("kill").disabled = disableInputs;
  el("run-textile").disabled = disableInputs || !state.cases[textileCase];
  el("stop").disabled = !view.scenario || killed || state.busy || state.offline;
  el("arm").hidden = !killed;
  el("arm").disabled = running || state.busy || state.offline;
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
    const count = decision.affected_commitments.length;
    const commitments = count ? " · " + count + " affected " + (count === 1 ? "commitment" : "commitments") + " checked" : "";
    const repair = receipt.moves.length > 2 ? receipt.moves.length + " tasks moved"
      : receipt.moves.map(move => pretty(move.task) + " (" + move.hours + "h)").join(", ") + " moved";
    const labels = {
      recover: repair + commitments,
      review: "Review recorded · " + decision.reason,
      resolved: "Review resolved · verified approval is on the board",
      observe: "Update recorded · delivery plan meets its constraints",
      approved: "Owner authorization applied · board verified",
      approval_declined: "Authorization needs review · " + decision.reason,
    };
    message = textileNormal ? "Repair verified from the stored board" : labels[receipt.outcome] ?? "Board readback confirmed";
  } else if (!running && receipt) {
    message = "Verification needs attention · " + pretty(receipt.readback);
  }
  if (killed) {
    message = "Stopped · " + (stop?.cancelled.length ?? 0) + " cancelled · board revision " + view.revision;
  } else if (events.at(-1)?.action === "operator_arm") {
    message = "Ready for a new run · cancelled work stays cancelled";
  }
  if (Object.values(view.jobs ?? {}).includes("needs_review")) {
    message = "An attempt timed out twice. The pending write was blocked and needs review";
  }
  if (view.worker === "error") message = "Worker exited with an error · inspect the live audit trail";
  if (textileError) message = "Shift verification failed · " + textileError.reason;
  setText("outcome", message);
  setText("evidence-outcome", message);
  setText("evidence-title", view.scenario ? state.cases[view.scenario]?.label ?? "Run evidence" : "Run evidence");
  el("evidence-revision").hidden = !Number.isInteger(view.revision);
  if (Number.isInteger(view.revision)) {
    const status = verified ? "Verified revision " : "Stored revision ";
    setText("evidence-revision", status + view.revision);
  }
  const protectedDates = verified && receipt.outcome === "recover"
    ? decision.affected_commitments.map(name => name + " · slot " + view.observed.commitments[name].promised)
    : [];
  el("protected-dates").hidden = !protectedDates.length;
  if (protectedDates.length) setText("protected-dates", "Dates kept: " + protectedDates.join(" · "));

  const stageEvents = ["observed", "decided", "board_committed", "readback"];
  const progress = el("stages");
  progress.hidden = !view.scenario;
  const applyLabel = decision?.outcome === "review" ? "Record review" : "Apply";
  if (progress.children[2].textContent !== applyLabel) progress.children[2].textContent = applyLabel;
  let firstOpen = false;
  for (const [index, item] of [...progress.children].entries()) {
    const complete = jobEvents.some(entry => entry.action === stageEvents[index]);
    const checkFailed = index === 3 && receipt && !verified;
    const step = checkFailed ? "check" : complete ? "done" : !firstOpen && killed ? "stopped"
      : !firstOpen && running ? "current" : "";
    item.dataset.state = step;
    if (step === "current") item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
    if (!complete) firstOpen = true;
  }
  setText("decision-hint", decision ? "Source " + decision.source_version + " · " + decision.outcome : "Source, options and commitments");
  setText("audit-hint", events.length ? events.length + " recorded events" : "Waiting for a run");
  el("proof-actions").hidden = !view.proof_head || state.offline || state.busy;
  if (view.proof_head) {
    setText("proof-head", "SHA-256 " + view.proof_head);
    el("proof-download").href = "/api/proof?head=" + encodeURIComponent(view.proof_head);
  }
  setText("stop-hint", killed ? "Writes blocked until re-armed" : "Try stopping a pending write");
  el("kill-receipt").hidden = !stop;
  el("stop-summary").hidden = !stop;
  el("evidence-stop").hidden = !stop;
  if (stop) {
    const initial = last(events, "board_initialized");
    const unchanged = initial?.plan_hash === view.plan_hash && view.revision === initial.revision;
    const integrity = unchanged ? " · board unchanged" : "";
    const supervised = last(events, "supervisor_stopped");
    const exitLabel = supervised?.worker_exit === "terminated" ? "stalled worker terminated"
      : running ? "waiting for worker exit" : "worker exited";
    const receipt = "No further commit allowed for these jobs · "
      + stop.cancelled.length + " cancelled · " + exitLabel + integrity;
    setText("kill-receipt", "Stopped at revision " + stop.last_committed_revision + " · " + receipt);
    setText("stop-summary", receipt);
    setText("evidence-stop", receipt);
  }

  const distinct = [view.scenario, view.worker, events.at(-1)?.at_ns].join("/");
  if (distinct !== state.detailKey) {
    state.detailKey = distinct;
    renderMetrics(decision, view.observed, origin, verified, view.armed);
    renderDecision(decision, view, last(events, "scenario_inputs"));
    renderTextile(textile);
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
  if (state.busy || state.offline) return false;
  let succeeded = false;
  state.busy = true;
  actionVersion++;
  if (state.latest) showState(state.latest);
  state.actionError = null;
  showAlert();
  try {
    await request(path, body);
    state.latest = await request("/api/state");
    succeeded = true;
  } catch (error) {
    state.actionError = error.name === "AbortError" ? "The action timed out. Check the current state before retrying." : error.message;
    showAlert();
  } finally {
    state.busy = false;
    actionVersion++;
    if (state.latest) showState(state.latest);
  }
  return succeeded;
}

async function poll() {
  const started = actionVersion;
  try {
    const data = await request("/api/state");
    if (started === actionVersion && !state.busy) {
      const wasOffline = state.offline;
      state.offline = false;
      showState(data);
      if (wasOffline) showAlert();
    }
  } catch {
    if (started === actionVersion && !state.busy && !state.offline) {
      state.offline = true;
      showState(state.latest ?? {armed:true,audit:[]});
      showAlert();
    }
  }
  window.setTimeout(poll, state.latest?.worker === "running" ? 160 : 440);
}

async function start() {
  try {
    state.cases = await request("/api/cases");
  } catch {
    state.offline = true;
    el("agent-status").dataset.state = "offline";
    setText("agent-status", "Offline");
    showAlert();
    window.setTimeout(start, 1000);
    return;
  }
  state.offline = false;
  showAlert();
  const groups = new Map();
  for (const [key, item] of Object.entries(state.cases)) {
    const groupLabel = item.group === "Engineering proofs" ? item.group : item.domain;
    if (!groups.has(groupLabel)) {
      const group = make("optgroup");
      group.label = groupLabel;
      groups.set(groupLabel, group);
      field.append(group);
    }
    const option = make("option", item.label);
    option.value = key;
    groups.get(groupLabel).append(option);
  }
  renderInputs();
  field.addEventListener("change", () => {
    renderInputs();
    if (state.latest) showState(state.latest);
  });
  el("run").addEventListener("click", () => runScenario("normal"));
  el("run-textile").addEventListener("click", () => {
    field.value = textileCase;
    renderInputs();
    runScenario("normal");
  });
  el("kill").addEventListener("click", () => runScenario("stop-test"));
  el("scenario-inputs").addEventListener("submit", event => {
    event.preventDefault();
    runScenario("normal");
  });
  el("reset-inputs").addEventListener("click", renderInputs);
  el("stop").addEventListener("click", () => doAction("/api/stop", {}));
  el("arm").addEventListener("click", () => doAction("/api/arm", {}));
  poll();
  request("/api/evidence").then(renderSuite).catch(() => setText("suite-hint", "Evidence unavailable"));
}
start();
