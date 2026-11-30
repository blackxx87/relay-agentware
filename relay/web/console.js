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
  const report = el("report-view").value;
  for (const panel of viewPanels) {
    panel.hidden = !panel.dataset.views.split(" ").includes(name) ||
      (name === "reports" && panel.dataset.reports && !panel.dataset.reports.split(" ").includes(report));
  }
  for (const panel of document.querySelectorAll("[data-impact-view]")) {
    panel.hidden = panel.dataset.impactView !== report;
  }
}

for (const button of viewButtons) {
  button.addEventListener("click", () => showView(button.dataset.show));
}
el("report-view").addEventListener("change", () => showView("reports"));
el("inspect-saved").addEventListener("click", () => {
  const saved = el("catalog-case");
  if ([...saved.options].some(item => item.value === field.value)) {
    saved.value = field.value;
    saved.dispatchEvent(new Event("change"));
  }
  el("report-view").value = "catalog";
  showView("reports");
  el("report-view").focus();
});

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


function inputFields(controls, prefix) {
  const fields = [];
  for (const [key, spec] of Object.entries(controls)) {
    const group = make("div", undefined, "input-field");
    const input = make(spec.choices ? "select" : "input");
    input.id = prefix + key;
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
  return fields;
}

function renderInputs() {
  const controls = state.cases[field.value]?.controls ?? {};
  const fields = inputFields(controls, "scenario-value-");
  setText("dataset", state.cases[field.value]?.data ?? "Synthetic sandbox data");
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

function timeAfter(clock, minutes) {
  const [hours, remainder] = clock.split(":").map(Number);
  const end = hours * 60 + remainder + minutes;
  return [Math.floor(end / 60), end % 60].map(value => String(value).padStart(2, "0")).join(":");
}

function renderTextile(result) {
  const panel = el("textile-verification");
  panel.hidden = !result;
  const schedule = el("textile-unchanged");
  schedule.hidden = !result;
  if (!result) {
    schedule.open = false;
    return;
  }
  setText("textile-machine", result.machine);
  setText("textile-operation", result.task + " · " + result.product);
  setText("textile-original", result.from_local_shift_time);
  setText("textile-verified", result.to_local_shift_time);
  setText("textile-finish", timeAfter(result.to_local_shift_time, result.duration_minutes));
  setText("textile-outage-end", timeAfter(result.from_local_shift_time, result.duration_minutes));
  setText("textile-intervals", result.unchanged_machine_assignments + " assignments unchanged · "
    + result.overlaps + " overlaps across " + result.checked_machine_assignments + " intervals");
  el("textile-source").href = result.source;
  setText("textile-source", result.source_credit);
  setText("textile-simulation", "Permitted recovery starts " + result.authorized_starts.join(" and "));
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

  const stageStatus = [
    events.some(entry => entry.action === "queued"), Boolean(decision),
    jobEvents.some(entry => entry.action === "board_committed"), Boolean(verified),
  ];
  for (const id of ["stages", "evidence-stages"]) {
    const progress = el(id);
    progress.hidden = !view.scenario;
    const applyLabel = decision?.outcome === "review" ? "Record review" : id === "stages" ? "Apply" : "Save";
    if (progress.children[2].textContent !== applyLabel) progress.children[2].textContent = applyLabel;
    const current = stageStatus.indexOf(false);
    for (const [index, item] of [...progress.children].entries()) {
      const state = index === 3 && receipt && !verified && !running ? "check"
        : stageStatus[index] ? "done" : index === current && killed ? "stopped"
        : index === current && running ? "current" : "";
      item.dataset.state = state;
      if (state === "current") item.setAttribute("aria-current", "step");
      else item.removeAttribute("aria-current");
    }
  }
  setText("decision-hint", decision ? "Source " + decision.source_version + " · " + decision.outcome : "Source, options and commitments");
  setText("audit-hint", events.length ? events.length + " recorded events" : "Waiting for a run");
  el("proof-actions").hidden = !view.proof_head || state.offline || state.busy;
  if (view.proof_head) {
    setText("proof-head", "SHA-256 " + view.proof_head);
    el("proof-download").href = "/api/proof?head=" + encodeURIComponent(view.proof_head);
  }
  syncImpactReceipt();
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

const countFormat = new Intl.NumberFormat("en-US");
const ms = nanoseconds => (nanoseconds / 1e6).toFixed(2) + " ms";
const outcomeLabels = {
  recover:"Plan repaired and verified",
  review:"Review opened or updated",
  resolved:"Open review resolved",
  observe:"Update saved and verified",
};

function downloadLink(path, text) {
  const link = make("a", text);
  link.href = path;
  link.download = "";
  return link;
}

function recordedCard(row, version, revision, params) {
  const measurement = row.engines[version];
  const card = make("article", undefined, "comparison-card " + version);
  const title = make("h3", version === "baseline" ? "Baseline " : "Candidate ");
  title.append(make("code", revision.slice(0, 7)));
  const result = make("p", outcomeLabels[measurement.steps.at(-1).outcome], "comparison-outcome");
  const decisions = make("ol");
  for (const step of measurement.steps) {
    const outcome = measurement.steps.length > 1 ? outcomeLabels[step.outcome] + " · " : "";
    decisions.append(make("li", "Revision " + step.revision + " · " + outcome + step.moves +
      " moves · " + step.configurations + " search configurations. " + step.reason + "."));
  }
  const query = new URLSearchParams(params);
  query.set("proof", version);
  const proof = downloadLink("/api/matrix/row?" + query, version === "baseline" ? "Baseline receipt" : "Candidate receipt");
  proof.title = "SHA-256 " + measurement.head;
  card.append(title, result, decisions, proof);
  return card;
}

function configurationIndex(controls, form) {
  let index = 0;
  for (const key of Object.keys(controls).sort()) {
    const spec = controls[key];
    const input = form.elements.namedItem(key);
    if (spec.choices) {
      const choices = Object.keys(spec.choices).sort();
      index = index * choices.length + choices.indexOf(input.value);
    } else {
      index = index * (spec.max - spec.min + 1) + input.valueAsNumber - spec.min;
    }
  }
  return index;
}

function renderCatalogRow(report, row, scenario, params) {
  const versions = ["baseline", "candidate"];
  el("catalog-pair").replaceChildren(...versions.map(version =>
    recordedCard(row, version, report.source_revisions[version], params)));
  const labels = Object.values(row.display).map(item => item.label + ": " + item.display);
  setText("catalog-selection", labels.join(" · ") || "Fixed inputs");
  const timing = row.repeated
    ? versions.map(version => {
        const group = row.repeated[version];
        return ms(group.median_ns) + " median (" + ms(group.min_ns) + "–" + ms(group.max_ns) + ")";
      }).join(" → ") + " · six alternating pairs"
    : versions.map(version => ms(row.engines[version].elapsed_ns)).join(" → ") + " · " + row.timing_class +
      " in a single paired screening sample";
  setText("catalog-timing", "Local processing through readback · " + timing + ".");
  const notes = {
    "flask-release":"Both engines processed the same archived public release event against a sandbox plan. The candidate also ran through the native connector.",
    "textile-shift":"Both engines processed the same projection of the published industrial schedule with a simulated outage. The candidate also verified all 13 native machine intervals.",
    "four-extra-destinations":"Additional benchmark outside the run selector. Both engines used the same four additional permitted destinations.",
  };
  setText("catalog-source", notes[scenario] ?? "");
  const shortCommand = 'python3 tests/compare_catalog.py --baseline "$replay/baseline" --candidate "$replay/candidate"'
    + " --scenario " + scenario + " --index " + row.index + " --output replay-result.json";
  setText("catalog-command", shortCommand);
  el("catalog-heads").replaceChildren(...versions.flatMap(version => {
    const definition = make("dd");
    definition.append(make("code", row.engines[version].head));
    return [make("dt", version === "baseline" ? "Baseline SHA-256" : "Candidate SHA-256"), definition];
  }));
  const proofs = el("catalog-control-proofs");
  proofs.replaceChildren();
  for (const [kind, label] of [["stopped","Stop receipt"], ["rearmed","Re-arm receipt"], ["native","Native source receipt"]]) {
    const supported = kind === "native" ? report.native.native_sources : report.native.stop_and_rearm;
    if (Object.hasOwn(supported, scenario)) {
      const query = new URLSearchParams({scenario, proof:kind});
      proofs.append(downloadLink("/api/matrix/control?" + query, label));
    }
  }
  el("catalog-result").hidden = false;
}

function renderCatalog(report) {
  const form = el("catalog-config");
  const select = el("catalog-case");
  const keys = Object.keys(state.cases).filter(key => Object.hasOwn(report.catalog, key));
  const totals = keys.reduce((sum, key) => {
    const record = report.scenarios[key];
    sum.count += record.configurations;
    for (const type of ["faster", "similar", "slower"]) sum[type] += record.timing_class[type] ?? 0;
    sum.avoided += record.reviews_avoided;
    sum.added += record.new_reviews;
    return sum;
  }, {count:0, faster:0, similar:0, slower:0, avoided:0, added:0});
  const f = value => countFormat.format(value);
  setText("catalog-coverage", f(totals.count) + " configurations across " + keys.length +
    " scenarios · " + Object.keys(report.native.stop_and_rearm).length +
    " real-process Stop and re-arm drills. Timing screen: " + f(totals.faster) + " faster, " +
    f(totals.similar) + " similar, " + f(totals.slower) + " slower. Normal settings: " +
    f(totals.avoided) + " reviews avoided, " + f(totals.added) + " added.");
  for (const key of [...keys, "four-extra-destinations"]) {
    const option = make("option", report.catalog[key]?.label ?? "Four extra destinations");
    option.value = key;
    select.append(option);
  }
  select.disabled = false;
  el("catalog-show").disabled = false;
  let generation = 0;
  async function showSamples() {
    const nonce = ++generation;
    const scenario = select.value;
    const controls = report.catalog[scenario]?.controls ?? {};
    const index = configurationIndex(controls, form);
    const params = new URLSearchParams({scenario, index});
    el("catalog-result").hidden = true;
    setText("catalog-status", "Loading saved result");
    try {
      const row = await request("/api/matrix/row?" + params);
      if (nonce !== generation) return;
      renderCatalogRow(report, row, scenario, params);
      setText("catalog-status", "");
    } catch {
      if (nonce === generation) setText("catalog-status", "This saved result is unavailable.");
    }
  }
  function changeScenario() {
    const controls = report.catalog[select.value]?.controls ?? {};
    el("catalog-fields").replaceChildren(...inputFields(controls, "catalog-value-"));
    el("catalog-show").hidden = Object.keys(controls).length === 0;
    showSamples();
  }
  select.addEventListener("change", changeScenario);
  form.addEventListener("submit", event => {
    event.preventDefault();
    showSamples();
  });
  form.addEventListener("input", () => {
    generation++;
    el("catalog-result").hidden = true;
    setText("catalog-status", "");
  });
  changeScenario();
}

const impactPaths = {ordinary:"Ordinary procedure", relay:"With Relay"};
const impactProfiles = {conservative:"Conservative", central:"Central", unfavorable:"Unfavorable"};
const impactUnit = (minutes, unit) => minutes == null ? "Insufficient data" :
  (Math.abs(minutes) / 60).toFixed(2) + " " + unit;
const laborHours = minutes => impactUnit(minutes, "person-h");
const laborNet = minutes => Math.abs(minutes) < 1e-8 ? "0.00 person-h change" :
  laborHours(minutes) + (minutes > 0 ? " saved" : " added");
const impactSigned = minutes => (minutes < 0 ? "−" : minutes > 0 ? "+" : "") + laborHours(minutes);

function impactRange(profiles) {
  const values = Object.values(profiles);
  return impactSigned(Math.min(...values)) + " to " + impactSigned(Math.max(...values)) + " net";
}

function renderImpact(result) {
  const {labor, paths, period} = result;
  setText("impact-basis", result.basis);
  for (const path of Object.keys(impactPaths)) setText("impact-" + path, laborHours(labor[path]));
  setText("impact-net", laborNet(labor.difference));
  setText("impact-range", labor.ordinary + " vs " + labor.relay + " active minutes. Three reference profiles · " +
    impactRange(result.profiles) + ".");
  const roles = [...new Set(Object.values(labor.activities).flat().map(row => row.role))];
  const roleMinutes = (role, path) => labor.activities[path].filter(row => row.role === role)
    .reduce((total, row) => total + row.minutes_total, 0);
  setText("impact-role-totals", roles.map(role => role + " " + roleMinutes(role, "ordinary") +
    " → " + roleMinutes(role, "relay") + " min").join(" · "));
  const operational = Object.keys(impactPaths).map(path => paths[path].operational);
  const operation = operational[1].operation;
  const delivery = operational.map(row => impactUnit(row.delivery_delay_minutes, "h")).join(" / ");
  const machinery = operational.map(row => impactUnit(row.machine_downtime_minutes, "machine-h")).join(" / ");
  const starts = operational.map(row => row.operation?.to_local_shift_time).join(" / ");
  setText("impact-operational", (operation ? "MAQ118 start (ordinary / Relay) " + starts +
    ". Physical downtime " + machinery + ". " : "") +
    "Planned delivery delay (ordinary / Relay) " + delivery + ". " + result.note);
  const source = el("impact-source");
  source.replaceChildren();
  source.hidden = !result.time_assumption_source;
  if (result.time_assumption_source) {
    const link = make("a", "de Beurs, Table 5");
    link.href = result.time_assumption_source.url;
    source.append("One modeled schedule entry uses a 2-minute starting proxy from ", link,
      ". The other active minutes are assumptions.");
  }
  const crew = operational.map(row => impactUnit(row.crew_idle_minutes, "person-h")).join(" / ");
  setText("impact-extra-clock", "Physical downtime (ordinary / Relay) " + machinery +
    ". Crew idle time (ordinary / Relay) " + crew + ".");
  el("impact-paths").replaceChildren(...Object.entries(impactPaths).map(([path, label]) => {
    const panel = make("article", undefined, "comparison-card " + (path === "ordinary" ? "baseline" : "candidate"));
    const sequence = paths[path].events.map(event => pretty(event.outcome) + " · " + event.moves.length + " moves").join(" → ");
    const list = make("ul");
    for (const row of labor.activities[path]) {
      list.append(make("li", row.role + " · " + row.activity + " · " +
        row.count + " × " + row.minutes_each + " min"));
    }
    panel.append(make("h3", label), make("p", sequence), list);
    return panel;
  }));
  const limit = labor.break_even_receipt_minutes;
  setText("impact-break-even", limit >= 0 ? "Break-even receipt review for this incident: " +
    limit.toLocaleString("en-US", {maximumFractionDigits:2}) +
    " active minutes in total, with all other activities fixed." :
    "In this profile the other Relay activities already exceed the ordinary total.");
  const proofLinks = Object.entries(impactPaths).map(([mode, label]) => {
    const query = new URLSearchParams({case:result.case, mode});
    return downloadLink("/api/impact/proof?" + query, label + " receipt");
  });
  proofLinks.push(downloadLink("/evidence/business-impact.json", "Download both workflow traces"),
    downloadLink("/evidence/josse-replay.json", "Software ticket replay"),
    downloadLink("/evidence/josse-sample.json", "Jira source rows"));
  el("impact-proofs").replaceChildren(...proofLinks);
  setText("impact-period", period.incidents + " modeled incidents · " + laborHours(period.ordinary) +
    " ordinary / " + laborHours(period.relay) + " with Relay · " + laborNet(period.difference) + ".");
  setText("impact-period-range", "Three reference profiles for this mix · " + impactRange(result.period_profiles) + ".");
  const metrics = {
    delivery_delay_minutes:["Delivery delay", "h"],
    machine_downtime_minutes:["Machine downtime", "machine-h"],
    crew_idle_minutes:["Crew idle time", "person-h"],
  };
  el("impact-period-operations").replaceChildren(...Object.entries(metrics).map(([id, [label, unit]]) => {
    const value = period.operational_known_subtotals[id];
    const coverage = value.unknown ? " · insufficient data for " + value.unknown + " incidents" : "";
    const totals = value.unknown === period.incidents && period.incidents ? "Insufficient data" :
      impactUnit(value.ordinary, unit) + " ordinary / " + impactUnit(value.relay, unit) + " with Relay" + coverage;
    return make("li", label + " · " + totals);
  }));
  el("impact-results").hidden = false;
  syncImpactReceipt();
}

function syncImpactReceipt() {
  const view = state.latest;
  const show = el("impact-case").value === textileCase && view?.scenario === textileCase &&
    view.mode === "normal" && view.proof_head && last(view.audit ?? [], "textile_readback");
  el("impact-run-proof").hidden = !show;
  if (show) {
    el("impact-run-download").href = "/api/proof?head=" + encodeURIComponent(view.proof_head);
    setText("impact-run-head", "SHA-256 " + view.proof_head);
  }
}

function installImpact(model) {
  const form = el("impact-form");
  const selected = el("impact-case");
  const preset = el("impact-preset");
  const makeOptions = (control, options) => {
    for (const [value, label] of Object.entries(options)) {
      const option = make("option", label);
      option.value = value;
      control.add(option);
    }
    control.disabled = false;
  };
  makeOptions(selected, model.cases);
  makeOptions(preset, impactProfiles);
  selected.value = model.initial.case;
  preset.value = "central";
  const fields = (group, inputs, max, step) => {
    el("impact-" + group).replaceChildren(...Object.entries(inputs).map(([name, label]) => {
      const block = make("div", undefined, "input-field");
      const input = make("input");
      input.id = "impact-" + group + "-" + name;
      input.name = name;
      input.type = "number";
      input.min = 0;
      input.max = max;
      input.step = step;
      input.required = true;
      const caption = make("label", label);
      caption.htmlFor = input.id;
      block.append(caption, input);
      return block;
    }));
  };
  fields("minutes", Object.fromEntries(Object.entries(model.tasks).map(([name, spec]) =>
    [name, spec.role + " · " + spec.activity])), 240, "any");
  fields("counts", model.cases, 1000, 1);
  const writeFields = (group, data) => {
    for (const input of el("impact-" + group).querySelectorAll("input")) input.value = data[input.name] ?? 0;
  };
  const readFields = group => Object.fromEntries(Array.from(el("impact-" + group).querySelectorAll("input"),
    input => [input.name, input.valueAsNumber]));
  writeFields("minutes", model.initial.rates);
  writeFields("counts", model.counts);
  const settings = () => ({case:selected.value, preset:preset.value,
    minutes:readFields("minutes"), counts:readFields("counts")});
  el("impact-export").addEventListener("click", () => {
    if (!form.reportValidity()) return;
    const file = new Blob([JSON.stringify(settings(), null, 2)], {type:"application/json"});
    const url = URL.createObjectURL(file);
    const anchor = downloadLink(url, "");
    anchor.download = "impact-settings.json";
    anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  let latest = 0;
  async function recalculate() {
    if (!form.reportValidity()) return;
    const current = ++latest;
    try {
      const result = await request("/api/impact", settings());
      if (current !== latest) return;
      renderImpact(result);
      setText("impact-status", "");
    } catch (error) {
      if (current === latest) setText("impact-status", error.message);
    }
  }
  selected.addEventListener("change", () => {
    syncImpactReceipt();
    recalculate();
  });
  el("textile-impact-link").addEventListener("click", event => {
    event.preventDefault();
    el("report-view").value = "impact";
    showView("reports");
    el("business-impact").scrollIntoView({block:"start"});
    el("impact-title").focus({preventScroll:true});
    if (selected.value === textileCase) {
      syncImpactReceipt();
      return;
    }
    selected.value = textileCase;
    recalculate();
  });
  preset.addEventListener("change", () => {
    writeFields("minutes", model.presets[preset.value]);
    recalculate();
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    recalculate();
  });
  renderImpact(model.initial);
  const central = model.initial.labor;
  setText("textile-work-total", central.ordinary + " → " + central.relay + " person-minutes · " +
    central.difference + " saved");
  el("textile-work").hidden = false;
  setText("impact-status", "");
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
  field.value = textileCase;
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
  request("/api/impact").then(installImpact).catch(() => setText("impact-status", "Simulation evidence unavailable."));
  request("/api/matrix").then(renderCatalog).catch(() => setText("catalog-coverage", "Comparison archive unavailable."));
  request("/api/evidence").then(renderSuite).catch(() => setText("suite-hint", "Evidence unavailable"));
}
start();
