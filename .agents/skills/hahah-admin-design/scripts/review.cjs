// 所有请求由本地合成数据接管。测试不访问真实服务器，截图目录由调用者指定。
const { chromium } = require("playwright");
const path = require("node:path");
const out = path.resolve(process.argv[3] || "work/ui-review");
const source = path.resolve(process.argv[2] || "admin.html");
const fs = require("fs"),
  assert = require("assert");
const admin = fs.readFileSync(source, "utf8");
fs.mkdirSync(out, { recursive: true });
const samples = [
  [
    "Codex",
    "项目交接时，先记录已完成的任务和验证结果，再列出待确认的问题。下一位 Agent 可以通过项目上下文继续工作。",
    "shared-memory",
    ["开发规范", "协作"],
    "project",
  ],
  [
    "Muse",
    "用户偏好简洁的中文回答。技术方案先给结论，再说明具体步骤，涉及代码时附上可运行的示例。",
    "",
    ["用户偏好", "语言"],
    "public",
  ],
  [
    "Codex",
    "记忆检索采用全文匹配与向量相似度融合排序，项目别名统一转换为标准名称后再进行筛选。",
    "shared-memory",
    ["混合检索", "向量"],
    "project",
  ],
  [
    "Muse",
    "本周设计评审优先检查移动端导航和详情阅读体验，确认键盘操作可覆盖主要流程。",
    "design-system",
    ["设计评审", "移动端"],
    "project",
  ],
  ["Writer", "完成工作后生成简短的变更清单，按模块记录测试范围和遗留问题。", "", ["工作习惯"], "agent"],
  ["Muse", "整理读书笔记时，保留书名、章节和页码。", "reading", ["读书笔记"], "project"],
];
const projects = ["shared-memory", "design-system", "reading", "daily-notes", "research"].map(
  (project, i) => ({
    project,
    count: [26, 19, 12, 10, 7][i],
    agents: 2,
    access: 8,
    last_at: Date.now() / 1000 - 5000,
  }),
);
const now = Math.floor(Date.now() / 1000);
let rows = Array.from({ length: 13 }, (_, i) => {
  const [agent, content, project, tags, layer] = samples[i % 6];
  return {
    id: 128 - i,
    project,
    agent,
    content,
    tags,
    layer,
    access_count: 12 - i,
    importance: 0.85,
    pinned: i == 0 || i == 1,
    created_at: now - 87123,
    updated_at: now - [300, 1080, 3600, 7200, 14400, 18000][i % 6],
    revision: "r" + i,
    assessment: {
      importance: 0.5,
      importance_reason: "一般记录",
      layer: layer === "public" ? "agent" : layer,
      scope_reason:
        layer === "public" ? "涉及个人偏好" : layer === "agent" ? "保持作者私有" : "限当前授权项目",
    },
  };
});
let requests = [];
let conflictId;
let saved;
const live = { memory: "m1", files: "f1" };
let pendingPoll = null,
  liveSearch = false;
const fixtures = {
  organization: {
    hooks: {
      open: 2,
      tasks: 12,
      events: 8,
      webhooks: 0,
      retrying: 0,
      recent: [{ project: "demo", kind: "created", mid: 10, created: now }],
    },
    batch: 12,
    policy: { enabled: true, archive_days: 90, merge_enabled: true, archive_enabled: true },
    counts: { active: 92 },
    total: 92,
    can_undo: true,
    briefs: rows
      .filter((r) => r.project)
      .slice(0, 4)
      .map((r) => ({ mid: r.id, excerpt: r.content, project: r.project })),
    events: [{ id: 12, started: now, job: "startup", status: "success", summary: '{"excerpts":4}' }],
    changes: [],
  },
  stats: {
    identity: "admin",
    version: "5.3.1",
    live,
    vector_ready: true,
    vectors: 92,
    total: 92,
    public_count: 18,
    agents: ["Codex", "Muse", "Writer"].map((agent, i) => ({ agent, count: 30 + i })),
  },
  projects: { projects },
  neighbors: { neighbors: rows.slice(1, 3) },
  history: { versions: [rows[1]] },
  "consolidation-report": {
    active: 92,
    expired: 0,
    superseded: 1,
    stale_never_accessed_90d: 0,
    near_duplicate_pairs: [{ ids: [127, 128], distance: 0.12 }],
  },
  analytics: {
    counts: { total_access: 123, pinned: 18, never_accessed: 3 },
    db_size: 5689320,
    backups: [],
    tags: [{ tag: "设计", count: 4 }],
    top_accessed: rows.slice(0, 2),
    growth: [{ date: "2026-01-12", count: 4 }],
  },
  graph: { nodes: rows, edges: rows.slice(1).map((n) => ({ source: 128, target: n.id })) },
  trash: { memories: [rows[0]] },
  update: { memory: rows[0] },
  write: { memory: rows[0] },
};
// 文件样本只用于本地交互检查，所有二进制内容均为合成数据。
const sampleFile = {
  file_id: "demo",
  project: "shared-memory",
  owner: "Codex",
  version: 2,
  latest: 2,
  revision: "rev2",
  layer: "agent",
  filename: "共享记忆服务上线检查表.pdf",
  importance: 0.7,
  importance_reason: "已完成项目里程碑",
  indexed: true,
  keywords: ["上线检查", "数据库", "回滚"],
  size: 1580000,
  characters: 3254,
  chunks: 12,
  summary: "发布前核对数据库备份与恢复步骤。发布后检查索引状态，并验证同一项目中不同 Agent 的可见范围。",
  updated_at: now - 900,
  created_at: now - 1800,
};
let documents = [
  sampleFile,
  {
    ...sampleFile,
    file_id: "brief",
    filename: "设计评审纪要.docx",
    layer: "project",
    owner: "Muse",
    project: "design-system",
    summary: "移动端采用单栏阅读。用户返回列表后保留选择、搜索词和阅读位置。",
    size: 85722,
    updated_at: now - 10800,
  },
  {
    ...sampleFile,
    file_id: "table",
    filename: "检索质量评估.xlsx",
    layer: "project",
    owner: "Writer",
    summary: "对比关键词检索和语义检索在项目交接、规则变更、来源定位等场景中的召回表现。",
    size: 238992,
    updated_at: now - 23400,
  },
  {
    ...sampleFile,
    file_id: "private",
    filename: "项目会议白板.png",
    blocked: "疑似含敏感值",
    project: "research",
    size: 880022,
    summary: "疑似含敏感信息，已隐藏摘要与关键词。",
    updated_at: now - 89900,
  },
];
(async () => {
  const browser = await chromium.launch({
    ...(process.env.BROWSER_CHANNEL ? { channel: process.env.BROWSER_CHANNEL } : {}),
    headless: true,
  });
  try {
    const p = await browser.newPage({ viewport: { width: 1440, height: 960 }, locale: "zh-CN" });
    p.setDefaultTimeout(5000);
    let errors = [];
    p.on("pageerror", (e) => {
      console.log(e.stack);
      errors.push(e.message);
    });
    await p.route("**/*", (route) => {
      const u = new URL(route.request().url());
      if (u.origin !== "https://ui.test") {
        errors.push("unexpected external request");
        return route.abort();
      }
      const op = u.pathname.split("/").at(-1),
        params = u.searchParams;
      if (op === "admin") return route.fulfill({ contentType: "text/html; charset=utf-8", body: admin });
      requests.push(op);
      if (op === "live") {
        assert.equal(route.request().headers().authorization, "Bearer fake");
        assert(!u.search.includes("fake"));
        if (params.get("memory") !== live.memory || params.get("files") !== live.files)
          return route.fulfill({ json: { ok: true, live } });
        assert.equal(pendingPoll, null);
        pendingPoll = route;
        return;
      }
      if (op === "search" && params.get("live") === "1") liveSearch = true;
      if (op === "write" || op === "update") saved = route.request().postDataJSON();
      let result = fixtures[op] || {};
      if (op === "project_manage") {
        const body = route.request().postDataJSON();
        if (body.action === "create") {
          projects.push({project:"fixture-space", managed_name:body.name, count:0, access:0, last_at:0});
        } else {
          const project = projects.find(item => item.project === body.project);
          assert(project);
          if (body.action === "rename") project.managed_name = body.name;
          else project.archived = body.action === "archive";
        }
        result = {ok:true};
      }
      if (op === "memory_move") {
        const body = route.request().postDataJSON();
        const row = rows.find(item => item.id === body.id);
        assert.equal(body.expected_revision, row.revision);
        row.project = body.project;
        row.layer = "agent";
        row.tags = [...row.tags, "route-manual"];
        result = {ok:true, memory:row};
      }
      if (op.startsWith("file_")) {
        const body =
          route.request().method() === "POST" ? route.request().postDataJSON() : Object.fromEntries(params);
        const f = documents.find((x) => x.file_id === body.file_id);
        if (op === "file_list" || op === "file_search") {
          const docs = documents
            .filter((x) => !body.layer || body.layer === x.layer)
            .map((x) =>
              body.q ? { ...x, excerpt: "备份后验证", location: "第 3 页", match: "正文", position: 2 } : x,
            );
          result = { files: docs, total: docs.length };
        } else if (op === "file_upload") {
          assert(body.content_base64 && body.filename);
          const next = {
            ...sampleFile,
            file_id: f?.file_id || "added",
            filename: body.filename,
            latest: f ? f.latest + 1 : 1,
            version: f ? f.latest + 1 : 1,
            revision: "newrev",
            project: body.project,
          };
          documents = [next, ...documents.filter((x) => x !== f)];
          result = { file: next };
        } else if (op === "file_read") {
          const start = Number(body.offset || 0);
          result = {
            file: { ...f, version: Number(body.version) },
            content_base64: "YQ==",
            versions: [f, { ...f, version: 1 }],
            chunks: Array.from({ length: 5 }, (_, j) => ({
              position: j + start,
              location: "第 " + (1 + j + start) + " 页",
              text: "备份后验证数据库完整性。<script>不可执行</script>",
            })),
          };
        } else {
          assert(f && f.revision === body.expected_revision);
          if (op === "file_update") f.layer = body.layer;
          if (op === "file_delete") documents = documents.filter((x) => x !== f);
        }
      }
      if (op === "delete") {
        const { id, expected_revision } = route.request().postDataJSON();
        const item = rows.find((row) => row.id === id);
        if (!item || item.revision !== expected_revision || id === conflictId)
          return route.fulfill({ status: 409, json: { ok: false, error: "记忆已更新" } });
        rows = rows.filter((row) => row !== item);
        fixtures.stats.total--;
        fixtures.stats.vectors--;
        if (item.layer === "public") fixtures.stats.public_count--;
        result = { deleted: 1 };
      }
      if (["list", "search"].includes(op))
        result = {
          memories: rows
            .filter(
              (x) =>
                ["layer", "project", "agent"].every((k) => !params.get(k) || x[k] === params.get(k)) &&
                (!params.get("q") || x.content.includes(params.get("q"))),
            )
            .slice(+params.get("offset"), +params.get("offset") + Number(params.get("limit") || 100)),
        };
      return route.fulfill({ json: { ok: true, ...result } });
    });
    await p.goto("https://ui.test/memory/admin");
    const shot = async (name) => p.screenshot({ path: path.join(out, name + ".png") });
    const click = (a, v) =>
      p
        .locator('[data-act="' + a + '"]' + (v != null ? '[data-v="' + v + '"]' : ""))
        .filter({ visible: true })
        .first()
        .click();
    await shot("login");
    await p.fill("#secret", "fake");
    await p.locator("#auth .primary").click();
    await p.waitForSelector(".record");
    // 测量语义色配对，明暗两套主题均需满足项目的 4.5:1 文字对比度目标。
    async function contrast() {
      const results = await p.evaluate(() => {
        const root = getComputedStyle(document.documentElement);
        const luminance = (name) => {
          const hex = root
            .getPropertyValue("--" + name)
            .trim()
            .slice(1);
          const value =
            hex.length === 3
              ? hex
                  .split("")
                  .map((v) => v + v)
                  .join("")
              : hex;
          const parts = value.match(/../g).map((pair) => {
            const v = parseInt(pair, 16) / 255;
            return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
          });
          return parts[0] * 0.2126 + parts[1] * 0.7152 + parts[2] * 0.0722;
        };
        const pairs = [
          ["ink", "canvas"],
          ["ink", "panel"],
          ["muted", "rail"],
          ["faint", "selected"],
          ["muted", "soft"],
          ["on-accent", "accent"],
          ["on-accent", "accent-hover"],
          ["secondary", "panel"],
        ];
        return pairs.map(([fg, bg]) => {
          const a = luminance(fg),
            b = luminance(bg);
          return [fg, bg, (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)];
        });
      });
      for (const [fg, bg, ratio] of results) assert(ratio >= 4.5, fg + "/" + bg + " ratio " + ratio);
      console.log("contrast min", Math.min(...results.map((x) => x[2])).toFixed(2));
    }
    await contrast();
    await shot("desktop");
    const checkWidth = async (name) => {
      const over = await p.evaluate(() =>
        [
          document.documentElement,
          ...document.querySelectorAll(
            ".columns,.details,.title,.toolbar,.record,.detailhead,.listhead,.modal,.metrics,.hook-stats,.tabs,dialog",
          ),
        ]
          .filter((e) => e.clientWidth > 0 && e.scrollWidth - e.clientWidth > 1)
          .map((e) => e.className || e.tagName),
      );
      assert.deepStrictEqual(over, [], name + " overflow " + over.join(","));
    };
    const setWidth = async (w) => {
      await p.setViewportSize({ width: w, height: 900 });
      await p.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
    };
    await p.keyboard.press("Control+k");
    assert(await p.locator("#q").evaluate((x) => x === document.activeElement));
    await p.selectOption("#project", "shared-memory");
    await p.waitForSelector("[data-act=clear]");
    assert.equal(await p.locator("#project").inputValue(), "shared-memory");
    await click("clear");
    await p.waitForSelector(".record");
    await p.fill("#q", "absent-xyz");
    await p.press("#q", "Enter");
    await p.waitForSelector(".list .empty");
    await click("clear");
    await p.waitForSelector(".record");
    await p.waitForSelector(".details");
    await click("tab", 1);
    await p.waitForSelector("[data-act=related]");
    await click("tab", 2);
    await p.waitForSelector("[data-act=revision]");
    await click("tab", 0);
    await click("edit");
    assert.equal(await p.locator('[name="autoImportance"]').count(), 0);
    await p.click("#editor .primary");
    await p.waitForSelector("dialog", { state: "hidden" });
    assert.equal(saved.importance, 0.85);
    assert.equal(saved.layer, "project");
    await click("new");
    assert.equal(await p.inputValue('[name="layer"]'), "auto");
    assert(await p.isDisabled('[name="importance"]'));
    await p.fill("[name=content]", "test");
    await p.click("#editor .primary");
    await p.waitForSelector("dialog", { state: "hidden" });
    assert(!("layer" in saved) && !("importance" in saved));
    await click("new");
    await p.selectOption('[name="layer"]', "agent");
    await p.uncheck('[name="autoImportance"]');
    await p.fill('[name="importance"]', "0");
    await p.fill("[name=content]", "手动选择");
    await p.click("#editor .primary");
    await p.waitForSelector("dialog", { state: "hidden" });
    assert.equal(saved.importance, 0);
    assert.equal(saved.layer, "agent");
    await p.fill("#q", "项目");
    await p.press("#q", "Enter");
    await p.waitForSelector(".record");
    await click("clear");
    await p.waitForSelector(".record");
    await click("next");
    await click("prev");
    await p.check("#all");
    await click("batch");
    await click("close");
    await p.waitForSelector("#toast", { state: "hidden" });
    await p.uncheck("#all");
    await click("theme");
    await p.mouse.move(1, 1);
    await contrast();
    await shot("dark");
    await click("theme");
    await click("view", "organization");
    await p.waitForSelector("[data-act=settings]");
    await p.waitForSelector("#hookStatus");
    assert((await p.innerText("#hookStatus")).includes("站内通知已开启"));
    await shot("center");
    await click("settings");
    await p.click("#settingsForm .primary");
    await p.waitForSelector("dialog", { state: "hidden" });
    await click("runJob");
    await click("undoJob");
    await click("close");
    await p.waitForSelector("#toast", { state: "hidden" });
    for (let v of ["projects", "agents", "report", "analytics", "graph", "trash", "guide", "public", "mem"]) {
      await click("view", v);
      await p.waitForTimeout(140);
      if (v === "graph") {
        await p.locator("circle").first().click();
        await p.waitForSelector("#nodeInfo b");
        await shot("graph");
      }
      if (v === "report") {
        await click("compare");
        await click("close");
      }
      assert(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), v);
    }
    await p.waitForSelector("#toast", { state: "hidden" });
    await p.setViewportSize({ width: 390, height: 844 });
    await p.waitForTimeout(200);
    await shot("mobile");
    await click("select", 0);
    await shot("detail");
    await click("back");
    await click("nav");
    await click("view", "projects");
    await click("project", "shared-memory");
    // 验证桌面、平板与手机的布局临界点，确保焦点和选中项随内容一起保留。
    await p.waitForSelector(".record");
    await click("clear");
    await p.waitForSelector(".record");
    await click("select", 1);
    await p.waitForSelector(".detail.show");
    await p.keyboard.press("Escape");
    assert(await p.locator(".record.active .open").evaluate((x) => x === document.activeElement));
    await click("nav");
    await p.keyboard.press("Escape");
    assert(await p.locator(".mobile").evaluate((x) => x === document.activeElement));
    await click("select", 1);
    await setWidth(992);
    assert(await p.locator(".detail").isVisible());
    assert.equal(await p.locator(".record.active").getAttribute("data-row"), "1");
    assert(!(await p.locator("body").evaluate((b) => b.classList.contains("reading"))));
    await setWidth(991);
    assert(!(await p.locator(".detail").isVisible()));
    await setWidth(768);
    await shot("tablet");
    const widths = [
      320, 360, 390, 575, 576, 767, 768, 900, 991, 992, 1080, 1199, 1200, 1366, 1440, 1599, 1600, 1920,
    ];
    for (let w of widths) {
      await setWidth(w);
      await checkWidth("mem " + w);
      assert.equal(await p.locator("aside").isVisible(), w >= 1200);
      assert.equal(await p.locator(".detail").isVisible(), w >= 992);
      if (w < 992) {
        await click("select", 0);
        await checkWidth("detail " + w);
        await click("back");
      }
      if (w < 768) {
        const small = await p.evaluate(() =>
          [...document.querySelectorAll(".title button,.filter-slot,header button,.search button")]
            .filter((b) => b.offsetWidth > 0 && (b.offsetHeight < 44 || b.offsetWidth < 44))
            .map((b) => b.className),
        );
        assert.deepStrictEqual(small, [], "touch sizes " + w + " " + small.join(","));
      }
    }
    console.log("breakpoints and keyboard OK", widths.join(","));
    await setWidth(360);
    for (let v of [
      "projects",
      "agents",
      "organization",
      "report",
      "analytics",
      "graph",
      "trash",
      "guide",
      "public",
      "mem",
    ]) {
      await click("nav");
      await click("view", v);
      await p.waitForTimeout(100);
      await checkWidth("mobile " + v);
    }
    await click("new");
    await p.waitForSelector("#editor");
    await checkWidth("mobile editor");
    await p.keyboard.press("Escape");
    const originalRows = rows;
    rows = [
      {
        ...rows[0],
        agent: "agent".repeat(12),
        project: "example".repeat(9),
        content: "EnglishLongWord".repeat(100),
        tags: ["long-tag".repeat(14)],
      },
    ];
    await click("refresh");
    await p.waitForSelector(".record");
    await checkWidth("long list");
    await click("select", 0);
    await checkWidth("long detail");
    await click("back");
    await setWidth(1200);
    await checkWidth("long desktop");
    // 原值与建议并列显示，刷新不得触发保存。窄屏验证同时存在两个建议标签的布局。
    rows = [
      {
        ...originalRows[0],
        content: "已记录用户偏好，回复尽量简洁。",
        importance: 0.5,
        pinned: false,
        assessment: {
          layer: "agent",
          scope_reason: "涉及个人偏好",
          importance: 0.85,
          importance_reason: "个人偏好",
        },
      },
    ];
    const since = requests.length;
    await click("refresh");
    await p.waitForSelector(".record .pill:text('建议私有')");
    assert((await p.innerText(".record")).includes("建议重要"));
    assert((await p.innerText("#inspect")).includes("项目共享"));
    assert((await p.innerText("#inspect")).includes("50%"));
    assert((await p.innerText("#inspect")).includes("85% · 个人偏好"));
    assert((await p.innerText("#inspect")).includes("作者私有 · 涉及个人偏好"));
    assert(requests.slice(since).every((op) => ["stats", "projects", "list"].includes(op)));
    await shot("assessment");
    await setWidth(320);
    await checkWidth("assessment badges");
    await click("select", 0);
    await checkWidth("assessment details");
    await click("back");
    await setWidth(1200);
    console.log("read-only recommendations and independent manual overrides OK");
    rows = originalRows;
    // 验证删除不清空工作区，保留未删除的行和输入内容，翻页记录按需补齐。
    await click("refresh");
    await p.waitForSelector('[data-check="128"]');
    await p.fill("#q", "未提交的搜索");
    await click("select", 6);
    const kept = await p.locator('[data-check="121"]').elementHandle();
    const toolbar = await p.locator("#filters").elementHandle();
    const scroll = await p.evaluate(() => scrollY);
    await click("delete");
    await p.click("#ok");
    await p.waitForSelector('[data-check="116"]');
    assert(await kept.evaluate((el) => el.isConnected));
    assert(await toolbar.evaluate((el) => el.isConnected));
    assert.equal(await p.inputValue("#q"), "未提交的搜索");
    assert.equal(await p.evaluate(() => scrollY), scroll);
    assert.equal(await p.innerText(".detailhead small"), "#121");
    assert.equal(await p.locator('[data-check="122"]').count(), 0);
    // 删除搜索结果不重复计入检索次数。部分失败只移除已成功的记录。
    await p.fill("#q", "项目");
    await p.press("#q", "Enter");
    await p.waitForSelector("#listLabel:text('相关结果')");
    const searches = requests.filter((op) => op === "search").length;
    const selected = p.locator("[data-check]");
    const firstId = await selected.first().getAttribute("data-check");
    conflictId = Number(await selected.nth(1).getAttribute("data-check"));
    await selected.first().check();
    await selected.nth(1).check();
    await click("batch");
    await p.click("#ok");
    await p.waitForSelector("dialog", { state: "hidden" });
    assert.equal(await p.locator(`[data-check="${firstId}"]`).count(), 0);
    assert(await p.isChecked(`[data-check="${conflictId}"]`));
    assert.equal(requests.filter((op) => op === "search").length, searches);
    assert.equal(await p.inputValue("#q"), "项目");
    assert((await p.innerText("#toast")).includes("其余未删除"));
    console.log("inline deletion, pagination, partial failure and search preservation OK");
    await setWidth(1440);
    await click("view", "files");
    await p.waitForSelector(".file-name");
    await p.locator("#toast").waitFor({ state: "hidden" });
    await shot("files");
    await click("theme");
    await shot("files-dark");
    await click("theme");
    for (const w of widths) {
      await setWidth(w);
      await checkWidth("file list " + w);
      if (w === 390) await shot("files-mobile");
      if (w < 992) {
        await click("fileSelect", 0);
        await p.waitForSelector(".file-name");
        await checkWidth("file details " + w);
        if (w === 390) await shot("files-detail");
        await click("back");
      }
    }
    await click("fileTab", 2);
    await click("fileVersion", 1);
    await p.waitForSelector(".file-evidence");
    assert.equal(await p.locator(".file-evidence script").count(), 0);
    const download = p.waitForEvent("download");
    await click("fileDownload");
    assert.equal((await download).suggestedFilename(), sampleFile.filename);
    await click("fileTab", 0);
    await click("fileScope");
    await p.click("#ok");
    await p.waitForSelector('[data-act="fileScope"][aria-label="撤销共享"]');
    await p.fill("#q", "备份");
    await p.press("#q", "Enter");
    await p.waitForSelector(".file-evidence.hit");
    await click("fileStep", 7);
    await p.waitForSelector(".file-evidence");
    await click("clear");
    await p.waitForSelector(".file-name");
    await click("fileNew");
    await setWidth(320);
    await checkWidth("file upload");
    await p.setInputFiles("input[name=attachment]", {
      name: "合成样本.md",
      mimeType: "text/markdown",
      buffer: Buffer.from("样本"),
    });
    await p.click("#uploadNow");
    await p.waitForSelector("dialog", { state: "hidden" });
    await click("fileSelect", 0);
    await p.waitForSelector(".file-name");
    assert.equal(await p.innerText(".file-name"), "合成样本.md");
    await click("fileDelete");
    await p.click("#ok");
    await p.waitForSelector("dialog", { state: "hidden" });
    await p.waitForSelector(".file-record");
    assert.equal(documents.length, 4);
    console.log("file layouts, untrusted preview, versions, download, sharing, search, upload, deletion OK");
    // 合成变更从第二个写入方发出，无需人工点击刷新。
    const waitPoll = async () => {
      for (let i = 0; i < 100 && !pendingPoll; i++) await new Promise((r) => setTimeout(r, 25));
      assert(pendingPoll, "missing long poll");
    };
    const publish = async (kind, disconnect = false) => {
      await waitPoll();
      const signal = pendingPoll;
      pendingPoll = null;
      live[kind] += "x";
      if (disconnect) await signal.abort("failed");
      else await signal.fulfill({ json: { ok: true, live } });
    };
    const incoming = async (id, content, disconnect = false) => {
      rows.unshift({
        ...originalRows[0],
        id,
        content,
        revision: "live" + id,
        project: "newspace",
        agent: "NewAgent",
        layer: "project",
        updated_at: now,
      });
      fixtures.stats.total++;
      fixtures.stats.vectors++;
      await publish("memory", disconnect);
    };
    await setWidth(1440);
    documents.unshift({ ...sampleFile, file_id: "newdoc", filename: "实时文件.md", revision: "doc3" });
    await publish("files");
    await p.waitForSelector('.file-record:has-text("实时文件.md")');
    assert.equal(await p.innerText(".file-name"), sampleFile.filename);
    // 前一组已删除部分记录，恢复完整样本以覆盖第 12 条跨页的情况。
    rows = [...originalRows];
    assert.equal(rows.length, 13);
    await click("view", "mem");
    await p.waitForSelector("[data-check]");
    await click("select", 11);
    const reading = await p.innerText(".detailhead small");
    const chosen = p.locator("[data-check]").nth(11);
    await chosen.check();
    const id = await chosen.getAttribute("data-check");
    await p.fill("#q", "保留输入");
    const toolbarBefore = await p.locator("#filters").elementHandle();
    const detailBefore = await p.locator("#inspect").elementHandle();
    projects.unshift({ project: "newspace", count: 1 });
    fixtures.stats.agents.unshift({ agent: "NewAgent", count: 1 });
    await incoming(201, "实时监测样例 A");
    await p.waitForSelector('[data-check="201"]');
    assert.equal(await p.locator(".record").count(), 13);
    assert.equal(await p.innerText(".title .count"), String(fixtures.stats.total));
    assert.equal(await p.inputValue("#q"), "保留输入");
    assert(await p.locator("#q").evaluate((x) => x === document.activeElement));
    assert(await p.isChecked(`[data-check="${id}"]`));
    assert.equal(await p.innerText(".detailhead small"), reading);
    assert(await toolbarBefore.evaluate((el) => el.isConnected));
    assert(await detailBefore.evaluate((el) => el.isConnected));
    assert.equal(await p.locator('#project option[value="newspace"]').count(), 1);
    assert.equal(await p.locator('#agent option[value="NewAgent"]').count(), 1);
    assert.equal(await p.locator('.nav-project[data-v="newspace"]').count(), 1);
    await click("edit");
    await p.fill("#editor textarea", "未提交的合成草稿");
    await incoming(202, "实时监测样例 B");
    await p.waitForTimeout(350);
    assert.equal(await p.inputValue("#editor textarea"), "未提交的合成草稿");
    await click("close");
    await p.waitForSelector('[data-check="202"]');
    await p.fill("#q", "实时监测样例");
    await p.press("#q", "Enter");
    await p.waitForSelector("#listLabel:text('相关结果')");
    await incoming(203, "无关内容");
    await waitPoll();
    assert.equal(await p.locator('[data-check="203"]').count(), 0);
    assert(liveSearch, "background search must not count as a user access");
    await incoming(204, "实时监测样例 C", true);
    await p.waitForSelector('[data-check="204"]');
    assert.equal(await p.inputValue("#q"), "实时监测样例");
    await click("clear");
    await p.waitForSelector('[data-check="203"]');
    await setWidth(390);
    await click("select", 1);
    const mobile = await p.innerText(".detailhead small");
    await incoming(205, "新增移动端记录");
    await p.waitForSelector('[data-check="205"]', { state: "attached" });
    assert.equal(await p.innerText(".detailhead small"), mobile);
    assert(await p.locator(".detail.show").isVisible());
    await click("back");
    await checkWidth("live mobile");
    assert.equal((await p.locator(".record").first().innerText()).includes("新增移动端记录"), true);
    await setWidth(1440);
    await click("view", "public");
    await p.waitForSelector("#listLabel");
    await incoming(206, "仅项目可见");
    await waitPoll();
    assert.equal(await p.locator('[data-check="206"]').count(), 0);
    assert.equal(await p.innerText(".title .count"), String(fixtures.stats.public_count));
    console.log(
      "live memory and files, active detail, draft, checkbox, counts, silent search, reconnect, filters and mobile OK",
    );

    projects.push(
      { ...projects[0], project: "codex-local-personal", count: 3 },
      { ...projects[0], project: "codex-local-kb95598", count: 4 },
      { ...projects[0], project: "95598", count: 10 },
      { ...projects[0], project: "codex-local-0123456789abcdef01234567", display_name: "海风排班演练", count: 1 },
    );
    await click("view", "projects");
    await click("refresh");
    const kbCard = p.locator('.tile[data-v="codex-local-kb95598"]');
    await kbCard.waitFor();
    const namedCard = p.locator('.tile[data-v="codex-local-0123456789abcdef01234567"]');
    assert.match(await namedCard.innerText(), /海风排班演练/);
    assert.doesNotMatch(await namedCard.innerText(), /codex-local-/);
    assert.match(await kbCard.innerText(), /9598 知识库[\s\S]*14 条记忆/);
    assert.equal(await p.locator('.tile[data-v="95598"],.tile[data-v="codex-local-personal"]').count(), 0);
    const personalRequest = p.waitForRequest((request) => {
      const url = new URL(request.url());
      return url.pathname.endsWith("/list") &&
        url.searchParams.get("project") === "codex-local-personal" &&
        url.searchParams.get("layer") === "agent";
    });
    await click("view", "personal");
    await personalRequest;
    assert.equal(await p.locator(".title h1").innerText(), "个人记忆");
    assert.equal(await p.locator(".title .count").innerText(), "3");
    await click("view", "projects");
    await click("createSpace");
    await p.getByRole("textbox", {name:"项目名称", exact:true}).fill("空项目样本");
    await p.getByRole("button", {name:"保存", exact:true}).click();
    const emptySpace = p.locator('.tile[data-v="fixture-space"]');
    await emptySpace.waitFor();
    assert.match(await emptySpace.innerText(), /空项目样本[\s\S]*0 条记忆/);
    await click("manageProjects");
    await click("renameSpace", "fixture-space");
    await p.getByRole("textbox", {name:"项目名称", exact:true}).fill("改名后的空间");
    await p.getByRole("button", {name:"保存", exact:true}).click();
    await emptySpace.filter({hasText:"改名后的空间"}).waitFor();
    await click("manageProjects");
    await click("archiveSpace", "fixture-space");
    await p.locator("#ok").click();
    await emptySpace.waitFor({state:"detached"});
    await click("manageProjects");
    await click("restoreSpace", "fixture-space");
    await p.locator("#ok").click();
    await emptySpace.waitFor();
    console.log("project creation, renaming, archiving and restoring OK");
    await click("view", "mem");
    await p.locator(".record").first().waitFor();
    await click("select", 0);
    await p.getByRole("button", {name:"移动记忆", exact:true}).click();
    await p.getByRole("combobox", {name:"目标空间"}).selectOption("codex-local-personal");
    await p.getByRole("button", {name:"移动", exact:true}).click();
    await p.getByText("管理员已纠正归属", {exact:true}).waitFor();
    console.log("version-checked move and routing explanation OK");
    assert(!errors.length);
    assert(requests.includes("update") && requests.includes("write") && requests.includes("search"));
    console.log("passed");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
