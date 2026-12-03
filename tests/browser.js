import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { chromium } from "playwright";

const origins = { guest: "http://127.0.0.1:18810", account: "http://127.0.0.1:18811", auth: "http://127.0.0.1:9099" };

async function contextFor(browser, origin, emulator = false) {
  const context = await browser.newContext({ viewport: { width: 1370, height: 1000 }, serviceWorkers: "block" });
  context.setDefaultTimeout(15000);
  await context.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    if (url.origin === origin) return route.continue();
    if (emulator && url.origin === origins.auth) {
      return route.fulfill({ response: await route.fetch({ timeout: 8000 }) });
    }
    if (emulator && url.origin === "https://www.gstatic.com" && url.pathname.startsWith("/firebasejs/11.10.0/")) {
      return route.continue();
    }
    return route.abort();
  });
  return context;
}

function visibleText(locator, text) {
  return locator.filter({ hasText: text }).waitFor();
}

async function generateExample(page) {
  await page.getByRole("button", { name: "Load example" }).click();
  await page.locator("#generate").click();
  await visibleText(page.locator("#plan-status"), "Schedule ready.");
}

async function exerciseGuest(browser, screenshotDirectory = "") {
  const context = await contextFor(browser, origins.guest);
  try {
    const page = await context.newPage();
    await page.goto(origins.guest);
    await visibleText(page.locator("#session"), "Guest mode");
    await page.getByRole("link", { name: "Start my plan" }).click();
    await page.getByRole("button", { name: "Social scrolling" }).click();
    await visibleText(page.locator("#summary-distraction"), "Scrolling during study breaks");
    await page.getByRole("button", { name: "Take a short walk · 10 min" }).click();
    assert.equal(await page.locator("#goals input[name=title]").inputValue(), "Take a short walk");
    await page.getByRole("button", { name: "Add goal" }).click();
    await page.locator("#goals input[name=title]").last().fill("<b>Study</b>");
    await page.getByRole("button", { name: "Continue to time" }).click();
    await page.getByRole("button", { name: "Review my plan" }).click();
    await page.locator("#generate").click();
    await visibleText(page.locator("#timeline"), "<b>Study</b>");
    await visibleText(page.locator("#timeline"), "Take a short walk");
    assert.equal(await page.locator("#timeline .activity b").count(), 0);

    await generateExample(page);
    assert.equal(await page.locator("#timeline li").count(), 5);
    assert.equal(await page.locator("#timeline li.fixed").count(), 2);
    if (screenshotDirectory) {
      await page.screenshot({ path: screenshotDirectory + "/planner.png", fullPage: true });
      await page.setViewportSize({ width: 390, height: 844 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await page.locator("#result").screenshot({ path: screenshotDirectory + "/mobile-schedule.png" });
      await page.setViewportSize({ width: 1370, height: 1000 });
    }
    await page.getByRole("button", { name: "Edit times" }).click();
    await page.locator("#timeline input[name=g1]").fill("10:00");
    await page.getByRole("button", { name: "Validate edits" }).click();
    await visibleText(page.locator("#schedule-note"), "Two activities overlap.");
    await page.locator("#timeline input[name=g1]").fill("08:20");
    await page.getByRole("button", { name: "Validate edits" }).click();
    await visibleText(page.locator("#schedule-note"), "Edits validated");
    const complete = page.getByRole("checkbox", { name: "Mark Solve two practice problems complete" });
    await complete.check();
    await visibleText(page.locator("#completion-label"), "1 of 3 activities completed");
    await page.getByRole("button", { name: "Save on this device" }).click();
    await visibleText(page.locator("#schedule-note"), "Saved on this device.");
    await page.reload();
    await visibleText(page.locator("#timeline"), "08:20");
    assert.equal(await complete.isChecked(), true);
    await page.getByRole("button", { name: "Clear saved plan" }).click();
    await page.reload();
    assert.equal(await page.locator("#timeline li").count(), 0);
    await page.getByRole("link", { name: "Toolkit", exact: true }).click();
    await page.getByRole("button", { name: "Start pause" }).click();
    await page.getByRole("button", { name: "Pause timer" }).waitFor();
    await page.getByRole("button", { name: "Reset timer" }).click();
    assert.equal(await page.locator("#reset-clock").textContent(), "1:00");
    await page.getByRole("button", { name: "Add a five-minute reset" }).click();
    assert.equal(await page.locator("#goals input[name=title]").inputValue(), "Take a screen-free reset");
  } finally {
    await context.close();
  }
}

async function exerciseAccount(browser, invited) {
  const context = await contextFor(browser, origins.account, true);
  try {
    const email = "test-" + randomUUID() + "@example.test";
    const password = randomUUID();
    const page = await context.newPage();
    await page.goto(origins.account);
    await generateExample(page);
    await page.getByRole("button", { name: "Save on this device" }).click();
    await page.locator("#email-panel summary").click();
    await page.locator("#email-form input[name=email]").fill(email);
    await page.locator("#email-form input[name=password]").fill(password);
    await page.locator("#email-create").click();
    await visibleText(page.locator("#session"), "Signed in");
    assert.equal(await page.locator("#timeline li").count(), 0);

    await page.getByRole("button", { name: "Load example" }).click();
    await page.locator("#use-ai").check();
    const denied = page.waitForResponse((res) => res.url() === origins.account + "/api/schedules");
    await page.locator("#generate").click();
    assert.equal((await denied).status(), 403);
    await visibleText(page.locator("#plan-status"), "invitation-only");
    await page.locator("#logout").click();
    await visibleText(page.locator("#result-caption"), "Built locally");
    if (!(await page.locator("#email-panel").evaluate((panel) => panel.open))) {
      await page.locator("#email-panel summary").click();
    }
    await page.locator("#email-form input[name=email]").fill(invited.email);
    await page.locator("#email-form input[name=password]").fill(invited.password);
    await page.locator("#email-submit").click();
    await visibleText(page.locator("#session"), "Signed in");
    await page.getByRole("button", { name: "Load example" }).click();
    await page.locator("#use-ai").check();
    const response = page.waitForResponse((res) => res.url() === origins.account + "/api/schedules");
    await page.locator("#generate").click();
    const reply = await response;
    assert.equal(reply.status(), 200);
    assert.equal((await reply.json()).source, "fallback");
    await visibleText(page.locator("#result-caption"), "A local plan was used");
    await page.getByRole("button", { name: "Save on this device" }).click();
    await page.reload();
    await visibleText(page.locator("#session"), "Signed in");
    await visibleText(page.locator("#timeline"), "Algorithms lecture");
    await page.locator("#logout").click();
    await visibleText(page.locator("#session"), "Guest mode");
    await visibleText(page.locator("#result-caption"), "Built locally");
    await page.locator("#email-panel summary").click();
    await page.locator("#email-form input[name=email]").fill(invited.email);
    await page.locator("#email-form input[name=password]").fill(invited.password);
    await page.locator("#email-submit").click();
    await visibleText(page.locator("#session"), "Signed in");
    await visibleText(page.locator("#result-caption"), "A local plan was used");
  } finally {
    await context.close();
  }
}

function launch(port, invitedUid) {
  const firebase = JSON.stringify({
    apiKey: "AIza" + "T".repeat(35), projectId: "demo-cheap-dopamine",
    authDomain: "demo-cheap-dopamine.firebaseapp.com", appId: "1:123:web:abc",
  });
  return spawn(process.env.PYTHON || "python", ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
    "--port", String(port), "--no-proxy-headers", "--no-access-log"], {
    env: { ...process.env, FIREBASE_WEB_CONFIG: invitedUid ? firebase : "", GROQ_API_KEY: "",
      APP_ALLOWED_ORIGIN: "", AI_ENABLED: invitedUid ? "true" : "false",
      AI_ALLOWED_UIDS: JSON.stringify(invitedUid ? [invitedUid] : []),
      FIREBASE_AUTH_EMULATOR_HOST: invitedUid ? "127.0.0.1:9099" : "" },
    stdio: ["ignore", "ignore", "inherit"],
  });
}

async function waitReady(origin, child) {
  const end = Date.now() + 10000;
  while (Date.now() < end && child.exitCode === null) {
    if (await fetch(origin + "/api/config", { signal: AbortSignal.timeout(600) })
      .then((response) => response.ok, () => false)) return;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error("App did not start at " + origin);
}

async function seedInvite() {
  const credentials = { email: "invited-" + randomUUID() + "@example.test", password: randomUUID() };
  const response = await fetch(origins.auth + "/identitytoolkit.googleapis.com/v1/accounts:signUp?key=demo", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...credentials, returnSecureToken: false }),
    signal: AbortSignal.timeout(6000),
  });
  assert.equal(response.status, 200);
  const { localId } = await response.json();
  assert.ok(localId, "Auth emulator returned a synthetic UID");
  return { ...credentials, uid: localId };
}

const invited = await seedInvite();
const guest = launch(18810);
const account = launch(18811, invited.uid);
let browser;
try {
  await Promise.all([waitReady(origins.guest, guest), waitReady(origins.account, account)]);
  browser = await chromium.launch();
  await exerciseGuest(browser, process.env.SCREENSHOT_DIRECTORY || "");
  console.log("Chromium: habit guide, planner, editing, local progress, and toolkit passed.");
  await exerciseAccount(browser, invited);
  console.log("Chromium: Auth emulator, denied and invited accounts, account-scoped saves, and AI fallback passed.");
} finally {
  await browser?.close();
  await Promise.all([guest, account].map(async (child) => {
    if (child.exitCode !== null || child.signalCode !== null) return;
    const exited = once(child, "exit");
    child.kill();
    await exited;
  }));
}
