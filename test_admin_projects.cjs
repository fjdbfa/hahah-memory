// 本地运行 node test_admin_projects.cjs。浏览器只访问拦截的合成响应。
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

(async () => {
  const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || undefined, headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 }, locale: "zh-CN" });
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.addInitScript(() => Object.defineProperty(navigator, "clipboard", {
      value: { writeText: async text => { window.copied = text; } },
    }));
    const project = "codex-local-demo";
    const projects = [
      { project, display_name: "设计项目", count: 1 },
      { project: "bad;code", display_name: "特殊项目", count: 1 },
      { project: "archive", display_name: "归档项目", archived: true, count: 1 },
      { project: "codex-local-personal", display_name: "个人记忆", count: 1 },
    ];
    const lists = [], posts = [];
    const now = Math.floor(Date.now() / 1000);
    const personal = {
      project, layer: "project", file_id: "p1", filename: "采访提纲.docx", library: "personal",
      version: 1, latest: 1, revision: "p1r1", owner: "作者", updated_by: "作者", updated_at: now - 600,
      summary: "已共享的个人文件", keywords: ["调研"], size: 7168, characters: 12, chunks: 1,
      indexed: true, importance: 0.6, importance_reason: "供项目参考", can_manage: true, can_write: true,
    };
    const shared = {
      ...personal, file_id: "s1", filename: "协作手册.md", library: "project", project_path: "文档/协作手册.md",
      version: 2, latest: 2, revision: "s1r2", updated_by: "设计组", updated_at: now - 300,
      summary: "每次交接前，请核对发布清单。", keywords: ["协作", "交接"],
    };
    const files = [personal, shared];
    let release;
    const changed = new Promise(resolve => { release = resolve; });
    const live = { memory: "m1", files: "f1" };
    await page.route("**/*", route => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== "https://ui.test") {
        errors.push("外部请求 " + url.origin);
        return route.abort();
      }
      const params = Object.fromEntries(url.searchParams);
      if (url.pathname !== "/memory/admin" && req.headers().authorization !== "Bearer synthetic")
        errors.push("请求未带管理端授权 " + url.pathname);
      if (req.method() === "POST") posts.push({ op: url.pathname, ...req.postDataJSON() });
      const reply = data => route.fulfill({ json: { ok: true, ...data } });
      switch (url.pathname) {
        case "/memory/admin":
          return route.fulfill({ path: path.join(__dirname, "admin.html") });
        case "/memory/stats":
          return reply({ identity: "admin", live, agents: [], total: 0, vectors: 0, public_count: 0, vector_ready: true });
        case "/memory/live":
          if (params.files === live.files) return changed.then(() => reply({ live: { ...live, files: "f2" } }));
          return;
        case "/memory/projects":
          return reply({ projects });
        case "/memory/list":
          return reply({ memories: [] });
        case "/memory/file_list":
        case "/memory/file_search": {
          lists.push(params);
          const visible = files.filter(f => ["library", "project", "layer"].every(k => !params[k] || params[k] === f[k])
            && (!params.q || f.filename.includes(params.q)));
          return reply({ files: visible.sort((a, b) => b.updated_at - a.updated_at), total: visible.length });
        }
        case "/memory/file_read": {
          const current = files.find(f => f.file_id === params.file_id);
          const version = Number(params.version);
          const versions = Array.from({ length: current.latest }, (_, i) => ({
            version: current.latest - i, filename: current.filename, size: current.size,
            updated_by: i ? "<mark>初稿作者</mark>" : current.updated_by, created_at: current.updated_at - i * 3600,
          }));
          return reply({ file: { ...current, version }, versions,
            chunks: [{ text: "正文 v" + version, position: 0, location: "第 1 段" }],
            document: params.document_preview ? { paragraphs: ["文档预览内容"] } : undefined });
        }
        case "/memory/file_update":
          Object.assign(personal, { layer: req.postDataJSON().layer, revision: personal.revision + "a" });
          return reply({ file: personal });
        case "/memory/file_restore":
        case "/memory/file_upload": {
          const { file_id, filename, project_path, expected_revision } = req.postDataJSON();
          const f = file_id ? files.find(item => item.file_id === file_id) :
            { ...shared, file_id: "s2", filename, project_path, latest: 0 };
          if (file_id && f.revision !== expected_revision)
            return route.fulfill({ status: 409, json: { ok: false, error: "文件已变更，请重新读取" } });
          if (!file_id) files.push(f);
          const version = f.latest + 1;
          Object.assign(f, { version, latest: version, revision: f.file_id + "r" + version,
            updated_by: "管理员", updated_at: now + posts.length });
          return reply({ file: f, duplicate: false });
        }
        default:
          errors.push("未预期请求 " + url.pathname);
          return route.abort();
      }
    });
    const button = name => page.getByRole("button", { name, exact: true });
    const detail = page.getByRole("region", { name: "文件详情" });
    const dialog = page.getByRole("dialog");
    async function checkLayout(name, width, height = 900) {
      await page.setViewportSize({ width, height });
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      const overflow = await page.evaluate(() => [
        document.documentElement, ...document.querySelectorAll(".tabs,.record,.toolbar,.details,.file-sync,dialog,.detail"),
      ].filter(el => el.clientWidth && el.scrollWidth - el.clientWidth > 1).map(el => el.className || el.tagName));
      assert.deepEqual(overflow, [], name + " " + width);
      if (process.env.ADMIN_PROJECT_EVIDENCE)
        await page.screenshot({ animations: "disabled", path: path.join(process.env.ADMIN_PROJECT_EVIDENCE, name + "-" + width + ".png") });
    }
    await page.goto("https://ui.test/memory/admin");
    await page.locator("#secret").fill("synthetic");
    await button("连接工作台").click();
    await button("文件记忆").click();
    await button("上传文件").waitFor();
    assert.equal(lists.at(-1).library, "personal", "默认只列出我的文件，包含已共享的个人文件");
    await button("撤销共享").waitFor();
    await button("在线预览").click();
    await dialog.getByText("文档预览内容").waitFor();
    await button("关闭").click();
    await button("项目文件").click();
    await button("上传项目文件").waitFor();
    assert.equal(lists.at(-1).library, "project");
    await button("上传新版").waitFor();
    assert.equal(await button("撤销共享").count(), 0);
    assert.equal(await button("共享到项目").count(), 0);
    assert.match(await detail.innerText(), /设计项目/);
    assert.match(await detail.innerText(), /文档\/协作手册.md/);
    assert.match(await detail.innerText(), /设计组/);
    await page.getByLabel("筛选项目").selectOption({ label: "设计项目" });
    const query = page.getByRole("searchbox", { name: "搜索文件" });
    await query.fill("协作");
    await query.press("Enter");
    await page.getByText("匹配文件", { exact: true }).waitFor();
    assert.deepEqual([lists.at(-1).library, lists.at(-1).project, lists.at(-1).q], ["project", project, "协作"]);
    await button("清空筛选").click();
    await button("上传新版").waitFor();
    assert.equal(lists.at(-1).library, "project");
    await checkLayout("project", 390, 844);
    await checkLayout("project", 1440, 960);

    await button("版本记录").click();
    await detail.getByText(/<mark>初稿作者<\/mark>/).waitFor();
    assert.equal(await page.locator("mark").count(), 0);
    await detail.getByRole("button", { name: /v1/ }).click();
    await detail.getByText("正文 v1").waitFor();
    await button("恢复为新版").click();
    assert.match(await dialog.innerText(), /v1.*v3/);
    await button("取消").click();
    assert.equal(posts.length, 0);
    await button("恢复为新版").click();
    await button("确认恢复").click();
    await detail.getByText("v3", { exact: true }).waitFor();
    assert.deepEqual(posts[0], { op: "/memory/file_restore", file_id: "s1", expected_revision: "s1r2", project, version: 1 });

    // 模拟另一位成员更新当前文件，长轮询应重新读取最新版本，保留未提交的搜索词。
    await button("正文").click();
    await detail.getByText("正文 v3").waitFor();
    await query.fill("尚未提交");
    Object.assign(shared, { latest: 4, version: 4, revision: "s1r4", updated_by: "远程编辑", updated_at: now + 2 });
    release();
    await detail.getByText("v4", { exact: true }).waitFor();
    assert.equal(await button("正文").getAttribute("aria-pressed"), "true");
    await detail.getByText("正文 v4").waitFor();
    await button("概览").click();
    await detail.getByText("远程编辑", { exact: true }).waitFor();
    assert.equal(await query.inputValue(), "尚未提交");
    await button("上传新版").click();
    const attachment = dialog.locator('input[type="file"]');
    const upload = name => attachment.setInputFiles({ name, mimeType: "text/plain", buffer: Buffer.from("abc") });
    await upload(shared.filename);
    await button("上传并建立索引").click();
    await detail.getByText("v5", { exact: true }).waitFor();
    assert.deepEqual(posts[1], { op: "/memory/file_upload", project, library: "project", file_id: "s1",
      project_path: "文档/协作手册.md", filename: "协作手册.md", expected_revision: "s1r4", content_base64: "YWJj" });

    await button("上传项目文件").click();
    const picker = dialog.getByRole("combobox", { name: "所属项目" });
    assert.equal(await picker.inputValue(), "");
    assert.deepEqual(await picker.locator("option").allTextContents(), ["请选择项目", "设计项目"]);
    await upload("查询.sql");
    await button("上传并建立索引").click();
    assert.equal(await picker.evaluate(el => el.validity.valueMissing), true);
    await picker.selectOption({ label: "设计项目" });
    const pathname = dialog.getByLabel("项目内路径");
    for (const invalid of ["../查询.sql", "C:/查询.sql", "资料 /查询.sql", "资料/查询?.sql"]) {
      await pathname.fill(invalid);
      await button("上传并建立索引").click();
      await dialog.getByRole("alert").getByText(/相对路径/).waitFor();
    }
    await pathname.fill("资料/另一个.sql");
    await button("上传并建立索引").click();
    await dialog.getByRole("alert").getByText(/同名/).waitFor();
    assert.equal(posts.length, 2);
    await pathname.fill("");
    await checkLayout("upload", 390, 844);
    await button("上传并建立索引").click();
    await dialog.waitFor({ state: "hidden" });
    assert.deepEqual(posts[2], { op: "/memory/file_upload", project, library: "project",
      project_path: "查询.sql", filename: "查询.sql", content_base64: "YWJj" });

    await button("最近更新").click();
    await page.getByText("全部文件", { exact: true }).waitFor();
    assert.equal(lists.at(-1).library, undefined);
    const records = page.locator(".file-record .open");
    assert.deepEqual(await records.locator("strong").allTextContents(), ["查询.sql", "协作手册.md", "采访提纲.docx"]);
    await checkLayout("recent", 390, 844);
    await records.nth(1).click();
    await detail.getByText("文档/协作手册.md", { exact: true }).waitFor();
    await checkLayout("detail", 390, 844);
    await button("版本记录").click();
    await detail.getByText(/当前版本/).waitFor();
    await checkLayout("versions", 390, 844);
    await button("概览").click();
    await button("上传新版").click();
    await upload(shared.filename);
    shared.revision = "s1r6";
    await button("上传并建立索引").click();
    await dialog.getByRole("alert").getByText(/已变更/).waitFor();
    assert.equal(posts[3].expected_revision, "s1r5", "冲突时不得覆盖最新版本");
    await button("取消").click();
    await page.keyboard.press("Escape");
    assert(await records.nth(1).evaluate(el => el === document.activeElement));

    await button("同步管理").click();
    const select = page.getByLabel("同步项目");
    assert.deepEqual(await select.locator("option").allTextContents(), ["请选择项目", "设计项目"]);
    assert.equal(await button("复制绑定命令").count(), 0);
    await select.selectOption(project);
    await button("深色模式").click();
    for (const width of [320, 390, 768, 992, 1440]) await checkLayout("sync", width);
    await button("复制绑定命令").click();
    assert.match(await page.evaluate(() => window.copied), /project_sync\.py" bind --project codex-local-demo --path "C:\\/);
    assert.match(await page.locator("main").innerText(), /list[\s\S]*watch[\s\S]*unbind --id ID/);
    assert.equal(posts.length, 4, "绑定只能在本机执行");
    shared.can_write = false;
    await button("项目文件").click();
    await records.nth(1).click();
    await detail.getByText("文档/协作手册.md", { exact: true }).waitFor();
    assert.equal(await button("上传新版").count(), 0);
    await button("版本记录").click();
    await detail.getByRole("button", { name: /v1/ }).click();
    await detail.getByText("正文 v1").waitFor();
    assert.equal(await button("恢复为新版").count(), 0);
    await button("我的文件").click();
    await button("撤销共享").click();
    await dialog.getByRole("button", { name: "撤销共享" }).click();
    await button("共享到项目").click();
    await button("确认共享").click();
    await button("撤销共享").waitFor();
    assert.deepEqual(posts.slice(4), [
      { op: "/memory/file_update", file_id: "p1", expected_revision: "p1r1", layer: "agent", share_preview: false },
      { op: "/memory/file_update", file_id: "p1", expected_revision: "p1r1a", layer: "project", share_preview: false },
    ]);
    assert.deepEqual(errors, []);
    console.log("PASS " + browser.version() + " 个人共享与预览、项目筛选、历史恢复、实时更新、上传修订、最近更新、本机绑定、布局 320/390/768/992/1440");
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
