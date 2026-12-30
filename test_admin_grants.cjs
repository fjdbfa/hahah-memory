// 用本地 Playwright 运行 node test_admin_grants.cjs。所有请求使用合成数据。
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");

(async () => {
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || undefined, headless: true });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(5000);
    const project = "codex-local-demo";
    let agent = { name: "example", role: "writer", projects: ["demo"], desktop_projects: true, readonly_projects: [] };
    await page.route("**/*", route => {
      const url = new URL(route.request().url());
      if (url.origin !== "https://ui.test") return route.abort();
      switch (url.pathname) {
        case "/memory/admin":
          return route.fulfill({ path: path.join(__dirname, "admin.html") });
        case "/memory/agent_permissions":
          return route.fulfill({ json: { ok: true, agents: [agent] } });
        case "/memory/agent_grant": {
          const { projects, desktop_projects, readonly_projects } = route.request().postDataJSON();
          agent = { ...agent, projects, desktop_projects, readonly_projects };
          return route.fulfill({ json: { ok: true } });
        }
        default:
          return route.abort();
      }
    });
    await page.goto("https://ui.test/memory/admin");
    await page.evaluate(id => {
      projects = [{ project: id, display_name: "自动授权项目" }];
      return editAgent("example");
    }, project);
    const readonly = page.locator('[name="readonly"][value="codex-local-demo"]');
    await readonly.check();
    async function saveAndReopen() {
      await page.getByRole("button", { name: "保存授权" }).click();
      await page.getByRole("button", { name: "编辑授权" }).click();
    }
    await saveAndReopen();
    assert.deepEqual(agent.readonly_projects, [project], "提交时丢失了自动项目的只读限制");
    assert.deepEqual(agent.projects, ["demo"], "不能新增显式授权");
    assert.equal(await readonly.isChecked(), true, "重新打开时应保留只读勾选");
    // 项目目录暂时为空时再次保存，不能丢失已有只读限制。
    await page.evaluate(() => { projects = []; });
    await saveAndReopen();
    await saveAndReopen();
    assert.deepEqual(agent.readonly_projects, [project]);
    await page.getByRole("checkbox", { name: "允许自动项目空间" }).uncheck();
    await saveAndReopen();
    assert.equal(agent.desktop_projects, false);
    assert.deepEqual(agent.readonly_projects, []);
    assert.deepEqual(agent.projects, ["demo"]);
    console.log("PASS 自动项目只读授权保存、回显、目录缺项与撤销");
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
