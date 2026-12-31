const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

async function checkMobile() {
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    const page = await browser.newPage({ isMobile: true, hasTouch: true });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(process.env.DASHBOARD_URL || "http://127.0.0.1:8000/");
    await page.waitForSelector("#machines tr:nth-child(3)");
    const architecture = page.locator("#architecture");
    const cloud = architecture.getByRole("button", { name: "Cloud", exact: true });
    const docker = architecture.getByRole("button", { name: "Local Docker" });
    assert.equal(await docker.getAttribute("aria-pressed"), "true");
    assert.match(await architecture.innerText(), /Mosquitto/);
    assert.match(await architecture.innerText(), /SQLite/);
    await cloud.click();
    assert.equal(await page.locator("#docker-flow").isVisible(), false);
    for (const name of ["Render", "EMQX", "Supabase"]) {
      assert.ok((await architecture.innerText()).includes(name));
    }
    for (const width of [320, 390, 768]) {
      await page.setViewportSize({ width, height: 844 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    }
    await docker.click();
    assert.equal(await page.locator("#cloud-flow").isVisible(), false);
    await page.click("#theme");
    await page.click("#disconnect");
    await page.waitForSelector("#broker:text('Simulated MQTT outage')");
    await page.waitForFunction(() => document.querySelector("#online").textContent.startsWith("0 /"));
    await page.click("#disconnect");
    await page.waitForFunction(() => !document.querySelector("#online").textContent.startsWith("0 /"));
    await page.selectOption("#scenario", "fault");
    await page.click("#simulate");
    const alert = page.locator(".event").filter({ hasText: "Simulated machine failure" }).first();
    await alert.getByText("Acknowledge", { exact: true }).click();
    await alert.getByText("Resolve", { exact: true }).click();
    assert.match(await alert.innerText(), /Operator closed case/);
    assert.match(await alert.innerText(), /Simulation running/);
    assert.doesNotMatch(await alert.innerText(), /Recovered|Active/);
    await alert.getByText(/Simulation ended/).waitFor({state: "visible"});
    assert.match(await alert.innerText(), /Operator closed case/);
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
}

checkMobile().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
