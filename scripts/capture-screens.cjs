/**
 * Capture the README screenshots from a running windowwise server.
 *
 * Usage:
 *   node scripts/capture-screens.cjs [url] [outDir]
 *
 * Needs Playwright. Set NODE_PATH to the folder that holds it when the
 * repo has no node_modules of its own:
 *   NODE_PATH=G:\dev\clawd\node_modules node scripts/capture-screens.cjs
 *
 * The script drives the smoke demo. That view is the point of the tool:
 * a dirty afternoon, a clean night, and a plan that changes between them.
 * It also captures the coil smoke trade-off panel in the same demo view.
 */
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const url = process.argv[2] ?? "http://127.0.0.1:8060/";
const outDir = process.argv[3] ?? "docs/screenshots";
const errors = [];

function watch(page) {
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(`[console] ${message.text()}`);
  });
  page.on("pageerror", (error) => errors.push(`[pageerror] ${String(error)}`));
  page.on("requestfailed", (request) => {
    errors.push(`[requestfailed] ${request.url()} ${request.failure()?.errorText ?? ""}`);
  });
}

(async () => {
  fs.mkdirSync(outDir, { recursive: true });

  const launchOptions = { args: ["--disable-gpu", "--no-sandbox"] };
  let browser;
  try {
    browser = await chromium.launch(launchOptions);
  } catch (error) {
    console.log(`Bundled Chromium unavailable, using system Chrome: ${error.message.split("\n")[0]}`);
    browser = await chromium.launch({ ...launchOptions, channel: "chrome" });
  }

  const context = await browser.newContext({
    viewport: { width: 1440, height: 1000 },
    deviceScaleFactor: 1,
  });
  const page = await context.newPage();
  watch(page);

  await page.goto(url, { waitUntil: "networkidle" });
  await page.waitForSelector("#strip .slot", { timeout: 20000 });

  const live = await page.locator("#strip .slot").count();
  console.log(`Live plan rendered: ${live} hours.`);

  await page.screenshot({ path: path.join(outDir, "plan-live.png"), fullPage: true });

  await page.click("#demo-btn");
  await page.waitForFunction(
    () => document.body.classList.contains("is-demo") && document.querySelectorAll("#strip .slot").length === 24,
    { timeout: 20000 }
  );
  await page.waitForFunction(
    () => (document.querySelector("#coil-decision")?.textContent ?? "").trim().length > 0,
    { timeout: 20000 }
  );
  await page.waitForTimeout(600);

  const demo = await page.evaluate(() => {
    const actions = [...document.querySelectorAll("#strip .slot")].map((el) =>
      el.className.replace("slot ", "")
    );
    return {
      actions,
      advice: document.querySelector("#advice")?.textContent ?? "",
      best: document.querySelectorAll("#summary .card")[3]?.textContent ?? "",
    };
  });
  console.log(`Demo actions: ${demo.actions.join(",")}`);
  console.log(`Demo advice: ${demo.advice}`);

  await page.screenshot({ path: path.join(outDir, "plan-desktop.png"), fullPage: true });
  await page.locator("#strip-panel").screenshot({ path: path.join(outDir, "plan-strip.png") });
  await page.locator("#reasons").screenshot({ path: path.join(outDir, "plan-reasons.png") });
  await page.locator("#coil-panel").screenshot({ path: path.join(outDir, "coil-panel.png") });

  await context.close();
  await browser.close();

  for (const file of fs.readdirSync(outDir).filter((name) => name.endsWith(".png"))) {
    const size = fs.statSync(path.join(outDir, file)).size;
    console.log(`${file}: ${Math.round(size / 1024)} KB`);
  }

  if (errors.length > 0) {
    console.error("CONSOLE_ERRORS");
    for (const error of errors) console.error(error);
    process.exit(1);
  }
  console.log("No console errors. No failed requests.");
})().catch((error) => {
  console.error(`FATAL: ${error instanceof Error ? error.message : String(error)}`);
  process.exit(1);
});