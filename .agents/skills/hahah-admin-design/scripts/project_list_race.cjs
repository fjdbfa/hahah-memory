const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");

(async () => {
  const html = fs.readFileSync(process.argv[2] || "admin.html", "utf8");
  const browser = await chromium.launch({ ...(process.env.BROWSER_CHANNEL ? { channel: process.env.BROWSER_CHANNEL } : {}), headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    page.setDefaultTimeout(5000);
    const stats = { ok: true, identity: "admin", agents: [], total: 5, vectors: 5,
      vector_ready: true, public_count: 0, live: { memory: "m", files: "f" } };
    const projects = { ok: true, projects: [
      { project: "codex-local-personal", count: 2, agents: 1, access: 0, last_at: 1 },
      { project: "demo", display_name: "慢请求测试项目", count: 3, agents: 1, access: 0, last_at: 1 },
    ] };
    let first;
    let catalogRequests = 0;
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.origin !== "https://ui.test") return route.abort();
      switch (url.pathname) {
        case "/memory/admin": return route.fulfill({ contentType: "text/html", body: html });
        case "/memory/stats": return route.fulfill({ json: stats });
        case "/memory/projects":
          catalogRequests++;
          if (catalogRequests === 1) {
            first = route;
            return;
          }
          return route.fulfill({ json: projects });
        case "/memory/live": return;
        default: return route.fulfill({ json: { ok: true, memories: [] } });
      }
    });
    await page.goto("https://ui.test/memory/admin");
    await page.locator("#secret").fill("fixture");
    const firstCatalog = page.waitForRequest("https://ui.test/memory/projects");
    await page.locator("#auth button[type=submit]").click();
    await firstCatalog;
    await page.getByRole("button", { name: "项目空间", exact: true }).click();
    assert(first, "initial request must be pending");
    await first.fulfill({ json: projects });
    await page.getByRole("button", { name: /慢请求测试项目/ }).first().waitFor();
    assert.equal(await page.locator(".title .count").innerText(), "1");
    assert.match(await page.locator('nav [data-v="personal"]').innerText(), /2/);
    assert(catalogRequests >= 2);
    console.log("PASS navigation while first directory request is pending");
  } finally {
    await browser.close();
  }
})().catch((error) => { console.error(error); process.exitCode = 1; });
