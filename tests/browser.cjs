// Optional browser test, no persistent profile, no external requests.
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const [origin, code, operation] = JSON.parse(
  require("fs").readFileSync(0, "utf8"),
);
(async () => {
  const browser = await chromium.launch({
    executablePath:
      process.platform === "darwin"
        ? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        : "/usr/bin/google-chrome",
    chromiumSandbox: true,
    args: [
      "--disable-background-networking",
      "--disable-sync",
      "--no-first-run",
    ],
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
    });
    page.setDefaultTimeout(5000);
    const external = [],
      errors = [];
    page.on("pageerror", () => errors.push("script error"));
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) {
        external.push(url.protocol);
        return route.abort();
      }
      return route.continue();
    });
    await page.goto(origin);
    await page.fill("#code", code);
    await page.click("#enter");
    const press = (name) =>
      page.getByRole("button", { name, exact: true }).click();
    const sentinel = "<script>approve()</script>";
    if (!operation) {
      await page.locator("#rack[aria-pressed=true]").waitFor();
      assert.match(await page.innerText("#slot3"), /Synthetic/);
      await page.getByText(/Sample Tag · 2/).waitFor();
      await press("品鉴手记");
      await page.getByText(sentinel, { exact: false }).first().waitFor();
      await press("关闭");
      await page
        .locator(".single button")
        .filter({ hasText: "冰箱" })
        .waitFor();
      await page.click("#wall");
      await page.waitForFunction(
        () => document.querySelector("article img")?.naturalWidth === 80,
      );
      assert.deepEqual(errors, []);
      assert.deepEqual(external, []);
      console.log("Restart: preferred rack and inventory restored");
      return;
    }
    await page.locator("#wall[aria-pressed=true]").waitFor();
    await page.getByText("还没有藏酒").waitFor();
    await page.click("#queue");
    const card = (key) =>
      page
        .locator("#content section")
        .filter({ has: page.getByText(key, { exact: true }) });
    await page.getByText("已过期，请重新提案").waitFor();
    assert(await card("expiring").getByText("批准并执行").isDisabled());
    assert.equal(await page.locator("script").count(), 1);
    assert(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
    await card("reject").getByText("拒绝", { exact: true }).click();
    await page.getByText("已拒绝。").waitFor();
    await page.setViewportSize({ width: 1200, height: 800 });
    await page.route(
      "**/approve-execute",
      async (route) => {
        const response = await route.fetch();
        assert.equal(response.status(), 200);
        await route.abort();
      },
      { times: 1 },
    );
    await card("approve").getByText("批准并执行").click();
    await page.getByText(/请求未确认/).waitFor();
    await page.click("#history");
    await page.getByText(operation, { exact: true }).waitFor();
    await page.click("#queue");
    await page.getByText("版本冲突，请重新提案").waitFor();
    await page.click("#verify");
    await page.getByText(/核验通过/).waitFor();
    await page.click("#clients");
    await page.getByText("生成配对码").waitFor();
    await page.click("#home");
    await require("./inventory.cjs")(page, assert);
    await press("品鉴手记");
    await press("新建品鉴");
    await press("添加观察 · 复饮或对比");
    for (const field of await page.locator(".journal textarea").all())
      await field.fill(sentinel);
    await page.locator(".journal summary").first().click();
    await page.getByLabel("酸度").first().fill("高");
    await press("预览品鉴");
    await press("拒绝并返回");
    await press("预览品鉴");
    assert.equal(await page.locator(".journal script").count(), 0);
    await press("确认保存");
    await page.locator("dialog").waitFor({ state: "detached" });
    await press("品鉴手记");
    await page.getByText("酸度 · 高").waitFor();
    assert((await page.locator(".journal section").count()) >= 2);
    await press("关闭");
    console.log(
      "C13-C16 journal preview, reject, compare, save and inert text passed",
    );
    await Promise.all([
      page.waitForResponse(
        (r) =>
          r.url().endsWith("/owner/view") &&
          r.request().postData()?.includes("rack") &&
          r.ok(),
      ),
      page.click("#rack"),
    ]);
    await page.click("#exit");
    await page.locator("#enter").waitFor();
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    console.log(
      "Browser: phone, desktop, expiry, rejection, lost response recovery, stale, verification and logout passed",
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(
    e.name,
    e.stack
      .split("\n")
      .filter((l) => l.includes(".cjs:"))
      .map((l) => l.split("/").pop()),
  );
  process.exitCode = 1;
});
