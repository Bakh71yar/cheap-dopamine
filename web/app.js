import { connectAccount } from "./auth.js";
import { actions, habits, installPauseTimer } from "./guide.js";
import { planStorage } from "./storage.js";

const el = (id) => document.getElementById(id);
const form = el("plan-form");
const timeline = el("timeline");
const status = el("plan-status");
const limits = { windows: 4, commitments: 8, goals: 8 };
const messages = {
  required_goals_do_not_fit: "Required goals do not fit. Shorten a goal, make it optional, or add availability.",
  overlap: "Two activities overlap.",
  outside_availability: "An activity falls outside your available hours.",
  changed_commitment: "Keep fixed commitments at their original times.",
  wrong_duration: "Activity lengths must match your goals.",
  out_of_order: "Put activities in chronological order.",
  missing_required_goal: "A required goal is missing.",
  duplicate_activity: "An activity appears twice.",
  unknown_activity: "An activity references an unknown goal.",
  sign_in_required: "Sign in to use AI, or turn off AI to plan locally.",
  ai_disabled: "AI scheduling is disabled. Turn off AI to plan without a provider.",
  ai_invitation_required: "AI scheduling is invitation-only. Turn off AI to plan without a provider.",
  invalid_session: "Sign in again to use AI, or turn off AI to plan locally.",
  authentication_unavailable: "Account verification is unavailable. Try local planning.",
  rate_limited: "Too many requests. Wait a minute or try after the limit resets.",
  scheduler_busy: "AI scheduling is busy. Try again shortly or use the local planner.",
};
const example = {
  availability: [{ start: 480, end: 720 }, { start: 780, end: 1140 }],
  commitments: [{ title: "Algorithms lecture", start: 600, end: 660 }, { title: "Team check-in", start: 900, end: 930 }],
  goals: [
    { title: "Solve two practice problems", minutes: 65, required: true, period: "morning" },
    { title: "Read a chapter", minutes: 35, required: true, period: "afternoon" },
    { title: "Go for a walk", minutes: 30, required: false, period: "evening" },
  ],
  distraction: "Scrolling during study breaks",
  preferences: "Keep deep work together.",
};
let user = null;
let auth = null;
let authEnabled = false;
let aiEnabled = false;
let record = null;
let editing = false;
let revision = 0;
let version = 0;
const steps = [...document.querySelectorAll("[data-plan-step]")];
const stepLinks = [...document.querySelectorAll("[data-step-link]")];
const navigation = [...document.querySelectorAll("[data-nav]")];
const screens = [...document.querySelectorAll("[data-screen]")];
const guide = el("guide-message");

function showScreen(focus = true) {
  const hash = location.hash.slice(1);
  const step = steps.find((node) => node.dataset.planStep === hash);
  const screen = step ? "journey" : hash === "toolkit" ? "toolkit" : "home";
  for (const node of screens) node.hidden = node.id !== screen;
  for (const node of steps) node.hidden = node !== step;
  for (const link of stepLinks) {
    if (link.dataset.stepLink === hash) link.setAttribute("aria-current", "step");
    else link.removeAttribute("aria-current");
  }
  for (const link of navigation) {
    if (link.dataset.nav === (step ? "planner" : screen)) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (focus) (step || el(screen)).querySelector("h1[tabindex], h2[tabindex]")?.focus({ preventScroll: true });
}

function goTo(screen, focus = true) {
  if (location.hash !== "#" + screen) history.pushState(null, "", "#" + screen);
  showScreen(focus);
}

window.addEventListener("hashchange", () => showScreen());
document.querySelector(".skip").addEventListener("click", (event) => {
  event.preventDefault();
  el("content").focus();
});

function clock(minutes) {
  return String(Math.floor(minutes / 60)).padStart(2, "0") + ":" + String(minutes % 60).padStart(2, "0");
}

function minute(value) {
  const [hours, minutes] = value.split(":").map(Number);
  return hours * 60 + minutes;
}

function control(label, name, value, options = {}) {
  const wrapper = document.createElement("label");
  const input = document.createElement(options.values ? "select" : "input");
  wrapper.append(label, input);
  input.name = name;
  if (options.values) {
    for (const [key, text] of options.values) input.append(new Option(text, key));
  } else {
    input.type = options.type || "text";
    input.required = input.type !== "checkbox";
    if (input.type === "text") input.maxLength = 80;
    if (input.type === "number") {
      input.min = "5";
      input.max = "360";
    }
  }
  if (input.type === "checkbox") {
    wrapper.className = "check";
    input.checked = value;
    wrapper.prepend(input);
  } else {
    input.value = value;
  }
  return wrapper;
}

function refreshLimits() {
  for (const [name, id] of Object.entries({ windows: "add-window", commitments: "add-commitment", goals: "add-goal" })) {
    el(id).disabled = el(name).children.length >= limits[name];
  }
  refreshSummary();
}

function addRow(group, item, focus = false) {
  const list = el(group);
  if (list.children.length >= limits[group]) return;
  const row = document.createElement("div");
  row.className = "row " + ({ commitments: "commitment", goals: "goal" }[group] || "");
  if (group === "goals") {
    row.append(control("Activity", "title", item.title ?? ""));
    row.append(control("Minutes", "minutes", item.minutes ?? 30, { type: "number" }));
    row.append(control("Preferred time", "period", item.period ?? "any", {
      values: [["any", "Any"], ["morning", "Morning"], ["afternoon", "Afternoon"], ["evening", "Evening"]],
    }));
  } else {
    if (group === "commitments") row.append(control("Commitment", "title", item.title ?? ""));
    row.append(control("From", "start", clock(item.start ?? 540), { type: "time" }));
    row.append(control("To", "end", clock(item.end ?? 600), { type: "time" }));
  }
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "secondary remove";
  remove.textContent = "×";
  remove.setAttribute("aria-label", "Remove " + ({ windows: "window", commitments: "commitment", goals: "goal" })[group]);
  remove.addEventListener("click", () => {
    row.remove();
    refreshLimits();
    document.querySelector({ windows: "#add-window", commitments: "#add-commitment", goals: "#add-goal" }[group]).focus();
  });
  row.append(remove);
  if (group === "goals") row.append(control("Required", "required", item.required ?? true, { type: "checkbox" }));
  list.append(row);
  refreshLimits();
  if (focus) row.querySelector("input").focus();
}

function loadProfile(profile = { availability: [{ start: 480, end: 1080 }], commitments: [], goals: [{}] }) {
  for (const [group, items] of Object.entries({ windows: profile.availability, commitments: profile.commitments, goals: profile.goals })) {
    el(group).replaceChildren();
    for (const item of items) addRow(group, item);
  }
  el("distraction").value = profile.distraction || "";
  el("preferences").value = profile.preferences || "";
  refreshHabit();
  refreshSummary();
}

function profileFromForm() {
  const rows = (group, convert) => Array.from(el(group).children, convert);
  const field = (row, name) => row.querySelector('[name="' + name + '"]');
  const times = (row) => ({ start: minute(field(row, "start").value), end: minute(field(row, "end").value) });
  return {
    availability: rows("windows", times),
    commitments: rows("commitments", (row) => ({ ...times(row), title: field(row, "title").value })),
    goals: rows("goals", (row) => ({
      title: field(row, "title").value,
      minutes: Number(field(row, "minutes").value),
      period: field(row, "period").value,
      required: field(row, "required").checked,
    })),
    distraction: el("distraction").value,
    preferences: el("preferences").value,
  };
}

function show(target, text, error = false) {
  target.hidden = !text;
  target.textContent = text;
  target.classList.toggle("error", error);
}

function refreshSummary() {
  const profile = profileFromForm();
  const minutes = profile.availability.reduce((sum, { start, end }) =>
    Number.isFinite(end - start) ? sum + Math.max(0, end - start) : sum, 0);
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  el("summary-distraction").textContent = profile.distraction.trim() || "No distraction selected";
  el("summary-time").textContent = [hours && hours + " h", remainder && remainder + " min"].filter(Boolean).join(" ") || "No hours set";
  el("summary-commitments").textContent = String(profile.commitments.length);
  const goals = profile.goals.filter((goal) => goal.title.trim());
  el("summary-goals").replaceChildren(...(goals.length ? goals : [{ title: "No goals yet" }]).map((goal) => {
    const item = document.createElement("li");
    item.textContent = goal.title + (goal.minutes ? " · " + goal.minutes + " min" : "");
    return item;
  }));
}

function refreshHabit() {
  const value = el("distraction").value.trim();
  const active = Object.values(habits).find((habit) => habit.label === value);
  for (const button of document.querySelectorAll("[data-habit]")) {
    button.setAttribute("aria-pressed", String(habits[button.dataset.habit] === active));
  }
  el("habit-swap").hidden = !value;
  el("habit-prompt").textContent = active?.prompt || "Pick something short and easy to do when you notice the distraction.";
  el("swap-options").replaceChildren(...(active?.swaps || ["reset", "walk"]).map((key) => {
    const action = actions[key];
    const button = document.createElement("button");
    button.type = "button";
    button.className = "secondary";
    button.textContent = action.title + " · " + action.minutes + " min";
    button.addEventListener("click", () => addSuggestedGoal(action));
    return button;
  }));
}

function addSuggestedGoal(action) {
  const inputs = [...el("goals").querySelectorAll('[name="title"]')];
  const known = inputs.find((input) => input.value.trim().toLowerCase() === action.title.toLowerCase());
  const blank = inputs.find((input) => !input.value.trim());
  if (known) {
    show(guide, "That activity is already in your goals.");
  } else if (blank) {
    blank.value = action.title;
    blank.closest(".row").querySelector('[name="minutes"]').value = action.minutes;
    show(guide, "Added to your goals: " + action.title + ".");
  } else if (inputs.length < limits.goals) {
    addRow("goals", action);
    show(guide, "Added to your goals: " + action.title + ".");
  } else {
    show(guide, "You already have eight goals. Remove one before adding this activity.", true);
  }
  refreshSummary();
  goTo("goals");
}

function validateStep(name) {
  const section = steps.find((step) => step.dataset.planStep === name);
  const invalid = section.querySelector(":invalid");
  if (invalid) {
    goTo(name, false);
    invalid.reportValidity();
    return false;
  }
  if ((name === "goals" && !el("goals").children.length) || (name === "time" && !el("windows").children.length)) {
    goTo(name);
    show(guide, name === "goals" ? "Add at least one goal." : "Add at least one availability window.", true);
    return false;
  }
  show(guide, "");
  return true;
}

function renderCompletion() {
  const goals = record?.plan.schedule.blocks.filter((block) => block.ref.startsWith("g")) || [];
  const completed = goals.filter((block) => record.completed.includes(block.ref)).length;
  el("completion").hidden = goals.length === 0;
  el("completion-label").textContent = completed + " of " + goals.length + " activities completed";
  el("completion-progress").max = goals.length || 1;
  el("completion-progress").value = completed;
}

function labelFor(profile, ref) {
  const items = ref.startsWith("c") ? profile.commitments : profile.goals;
  return items[Number(ref.slice(1)) - 1]?.title || ref;
}

function render() {
  timeline.replaceChildren();
  const note = el("schedule-note");
  show(note, "");
  el("schedule-actions").hidden = !record;
  el("resume").hidden = !record;
  renderCompletion();
  el("edit").hidden = editing;
  el("validate").hidden = !editing;
  el("save").disabled = editing;
  const tip = el("distraction-tip");
  show(tip, "");
  const caption = el("result-caption");
  if (!record) {
    caption.textContent = "Your plan will appear here after you set your hours and goals.";
    return;
  }
  const { profile, plan } = record;
  caption.textContent = {
    local: "Built locally using the availability and activity constraints you entered.",
    ai: "AI proposal checked against your availability, goals, and commitments.",
    fallback: "A local plan was used because the AI proposal was unavailable or invalid.",
    edited: "Your changes passed the schedule checks.",
  }[plan.source] || "Saved schedule";
  for (const block of plan.schedule.blocks) {
    const row = document.createElement("li");
    const time = document.createElement("span");
    time.className = "clock";
    time.textContent = clock(block.start) + " – " + clock(block.end);
    const title = document.createElement("span");
    title.className = "activity";
    title.textContent = labelFor(profile, block.ref);
    row.append(time, title);
    if (block.ref.startsWith("c")) {
      row.classList.add("fixed");
    } else if (!editing) {
      const check = control("Done", block.ref, record.completed.includes(block.ref), { type: "checkbox" });
      check.className = "task-check";
      const input = check.querySelector("input");
      input.setAttribute("aria-label", "Mark " + title.textContent + " complete");
      row.classList.toggle("completed", input.checked);
      input.addEventListener("change", () => {
        if (input.checked) record.completed.push(block.ref);
        else record.completed = record.completed.filter((ref) => ref !== block.ref);
        row.classList.toggle("completed", input.checked);
        renderCompletion();
      });
      row.append(check);
    }
    if (editing && block.ref.startsWith("g")) {
      const field = control("New start", block.ref, clock(block.start), { type: "time" });
      field.className = "edit-start";
      row.append(field);
    }
    timeline.append(row);
  }
  const notices = [];
  if (plan.omitted.length) notices.push("Optional activities left out: " + plan.omitted.map((ref) => labelFor(profile, ref)).join(", ") + ".");
  if (plan.warnings.includes("preferred_period_unmet")) notices.push("Some preferred periods did not fit.");
  if (plan.warnings.includes("provider_repaired")) notices.push("AI returned a valid proposal after one correction.");
  show(note, notices.join(" "));
  if (profile.distraction) show(tip, "Distraction to plan around: " + profile.distraction + ".");
}

async function post(path, body, token) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(24000),
  });
  const result = await response.json();
  if (!response.ok) {
    const detail = result.detail;
    if (typeof detail === "string" && messages[detail]) throw new Error(messages[detail]);
    const issues = detail?.issues || result.issues;
    if (Array.isArray(issues) && issues.length) {
      throw new Error(issues.map((issue) => messages[issue] || issue.message ||
        (issue.field?.startsWith("body.goals") ? "Check the goal name and duration." : "Check the available hours and activity details.")).join(" "));
    }
    throw new Error("The request could not be completed. Check your inputs and try again.");
  }
  return result;
}

function onAccount(next) {
  if (user?.uid !== next?.uid) {
    version += 1;
    user = next;
    restore();
    el("use-ai").checked = false;
  }
  el("session").textContent = user ? "Signed in" : "Guest mode";
  el("google").hidden = !authEnabled || Boolean(user);
  el("email-panel").hidden = !authEnabled || Boolean(user);
  el("logout").hidden = !user;
  el("ai-option").hidden = !user || !aiEnabled;
  el("ai-preferences").hidden = !user || !aiEnabled;
}

function storage() {
  return planStorage(window.localStorage, user?.uid);
}

function restore() {
  editing = false;
  revision = 0;
  try {
    record = storage().load();
    loadProfile(record?.profile);
    render();
  } catch {
    record = null;
    loadProfile();
    render();
  }
  el("generate").textContent = record ? "Regenerate schedule" : "Build my schedule";
  show(status, "");
  show(guide, "");
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const current = steps.find((step) => !step.hidden);
  if (current?.dataset.planStep !== "plan") {
    current?.querySelector("[data-next]")?.click();
    return;
  }
  const scope = version;
  const button = el("generate");
  if (!validateStep("goals") || !validateStep("time")) return;
  const profile = profileFromForm();
  button.disabled = true;
  el("result").setAttribute("aria-busy", "true");
  show(status, "Building your schedule…");
  try {
    const ai = Boolean(user && aiEnabled && el("use-ai").checked);
    const token = ai ? await user.getIdToken() : null;
    const plan = await post("/api/schedules", { profile, mode: ai ? "ai" : "local", revision: revision % 21 }, token);
    if (scope !== version) return;
    const completed = record && JSON.stringify(record.profile) === JSON.stringify(profile) ? record.completed : [];
    record = { profile, plan, completed: completed.filter((ref) => plan.schedule.blocks.some((block) => block.ref === ref)) };
    editing = false;
    revision += 1;
    button.textContent = "Regenerate schedule";
    render();
    show(status, "Schedule ready.");
  } catch (error) {
    if (scope === version) show(status, error.name === "TimeoutError" ? "The planner timed out. Try again." : error.message, true);
  } finally {
    button.disabled = false;
    el("result").setAttribute("aria-busy", "false");
  }
});

el("edit").addEventListener("click", () => {
  editing = true;
  render();
  timeline.querySelector("input")?.focus();
});
el("validate").addEventListener("click", async () => {
  const active = record;
  const button = el("validate");
  try {
    const blocks = active.plan.schedule.blocks.map((block) => {
      if (block.ref.startsWith("c")) return block;
      const input = timeline.querySelector('[name="' + block.ref + '"]');
      if (!input?.value) throw new Error("Enter a start time for every editable activity.");
      const start = minute(input.value);
      return { ref: block.ref, start, end: start + block.end - block.start };
    }).sort((a, b) => a.start - b.start);
    button.disabled = true;
    const plan = await post("/api/schedules/validate", { profile: active.profile, schedule: { blocks } });
    if (record !== active) return;
    record = { ...active, plan };
    editing = false;
    render();
    show(el("schedule-note"), "Edits validated. Save if you want to keep them on this device.");
  } catch (error) {
    if (record === active) show(el("schedule-note"), error.message, true);
  } finally {
    button.disabled = false;
  }
});

el("save").addEventListener("click", () => {
  try {
    storage().save(record.profile, record.plan, record.completed);
    show(el("schedule-note"), "Saved on this device.");
  } catch {
    show(el("schedule-note"), "This browser could not save the plan.", true);
  }
});
el("clear").addEventListener("click", () => {
  try {
    storage().clear();
    show(el("schedule-note"), "Saved copy cleared. The current schedule is still shown.");
  } catch {
    show(el("schedule-note"), "This browser could not clear the saved copy.", true);
  }
});

for (const [id, group] of Object.entries({ "add-window": "windows", "add-commitment": "commitments", "add-goal": "goals" })) {
  el(id).addEventListener("click", () => addRow(group, {}, true));
}
for (const button of document.querySelectorAll("[data-load-example]")) {
  button.addEventListener("click", () => {
    loadProfile(example);
    show(guide, "Example loaded. Build its schedule or edit the example first.");
    goTo("plan");
  });
}
for (const button of document.querySelectorAll("[data-habit]")) {
  button.addEventListener("click", () => {
    const field = el("distraction");
    const habit = habits[button.dataset.habit];
    field.value = field.value === habit.label ? "" : habit.label;
    refreshHabit();
    refreshSummary();
  });
}
for (const button of document.querySelectorAll("[data-tool-goal]")) {
  button.addEventListener("click", () => addSuggestedGoal(actions[button.dataset.toolGoal]));
}
for (const button of document.querySelectorAll("[data-next]")) {
  button.addEventListener("click", () => {
    if (validateStep(button.closest("[data-plan-step]").dataset.planStep)) goTo(button.dataset.next);
  });
}
form.addEventListener("input", refreshSummary);
el("distraction").addEventListener("input", refreshHabit);
installPauseTimer(el("reset-clock"), el("reset-toggle"), el("reset-clear"), el("reset-status"));
el("google").addEventListener("click", () => accountAction(() => auth.google()));
el("logout").addEventListener("click", () => accountAction(() => auth.logout()));
el("email-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const data = new FormData(event.currentTarget);
  const password = event.currentTarget.elements.password;
  password.value = "";
  const action = event.submitter?.id === "email-create" ? "create" : "email";
  void accountAction(() => auth[action](data.get("email"), data.get("password")));
});

async function accountAction(action) {
  try {
    show(el("account-status"), "");
    await action();
  } catch {
    show(el("account-status"), "Sign-in or sign-out could not complete. Check your account and try again.", true);
  }
}

restore();
showScreen(false);
el("generate").disabled = false;
try {
  const reply = await fetch("/api/config", { signal: AbortSignal.timeout(5000) });
  if (reply.ok) {
    const config = await reply.json();
    aiEnabled = config.ai_enabled;
    auth = await connectAccount(config, onAccount);
    authEnabled = Boolean(auth);
    el("email-submit").disabled = !authEnabled;
    el("email-create").disabled = !authEnabled;
    onAccount(user);
  }
} catch {
  show(el("account-status"), "Account service is unavailable. Guest planning is still available.", true);
}
