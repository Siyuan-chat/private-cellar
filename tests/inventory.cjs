module.exports = async (page, assert) => {
  const click = (s) => page.click(s);
  const text = (s) => page.getByText(s, { exact: true }).first().waitFor();
  const approve = async () => {
    await page.locator("#content section").getByText("批准并执行").click();
    await text("已批准并执行。");
    await click("#home");
    await page.locator("#totals").waitFor();
  };
  const counts = async (s) =>
    assert.equal((await page.innerText("#totals")).replace(/\s+/g, " "), s);
  await page.waitForSelector("article .single");
  assert.equal(await page.locator("article").count(), 1);
  assert.equal(await page.locator("article .single").count(), 2);
  await counts("持有 2 未开 2 占位 2 / 52");
  await page.fill("#search", "sentinel");
  await page.locator(".single input").first().check();
  await click("#table");
  assert.equal(await page.inputValue("#search"), "sentinel");
  await page.getByRole("button", { name: "年份", exact: true }).click();
  await page.getByRole("button", { name: "位置", exact: true }).click();
  await text("位置 ↑2");
  await page.getByText("显示设置").click();
  await page.locator("dialog").getByLabel("版本", { exact: true }).check();
  await page.keyboard.press("Escape");
  await page.locator("thead").getByText("版本", { exact: true }).waitFor();
  await page.locator("thead input").check();
  await page.fill("#search", "absent");
  await text("没有匹配的酒瓶");
  await text("核对已选 2 · 隐藏 2");
  await click("#selection");
  assert.equal(await page.locator("dialog section").count(), 2);
  await page.keyboard.press("Escape");
  await page.fill("#search", "");
  await click("#rack");
  assert.equal(await page.locator(".rack .picked").count(), 2);
  await click("#slot1");
  await page.route(
    "**/owner/proposals",
    async (route) => {
      const r = await route.fetch();
      assert.equal(r.status(), 200);
      await route.abort();
    },
    { times: 1 },
  );
  await page.route("**/owner/approvals", (r) => r.abort(), { times: 1 });
  await click("#open");
  await page.getByText("查看待审批", { exact: true }).waitFor();
  await click("#open");
  await approve();
  await counts("持有 2 未开 1 占位 2 / 52");
  await page.getByText(/已移除 1 个失效选择/).waitFor();
  assert.match(await page.innerText("#slot1"), /已开/);
  await click("#slot1");
  await click("#outside");
  await approve();
  await counts("持有 2 未开 1 占位 1 / 52");
  assert.match(await page.innerText("#slot1"), /空位/);
  await page.setViewportSize({ width: 360, height: 740 });
  const fits = async () =>
    assert(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    );
  await fits();
  await click(".single button");
  await click("#finish");
  await approve();
  await counts("持有 1 未开 1 占位 1 / 52");
  await click("#slot3");
  await page.fill('[name="wine"]', "Synthetic");
  await page.fill('[name="slots"]', "3,49");
  await click("dialog button.primary");
  await approve();
  await counts("持有 3 未开 3 占位 3 / 52");
  await click("#table");
  const order = async () =>
    page.locator("tbody tr td:nth-child(5)").allInnerTexts();
  assert.deepEqual(await order(), ["格位 2", "格位 3", "格位 49"]);
  await page.locator("thead").getByText(/位置/).click();
  assert.deepEqual(await order(), ["格位 2", "格位 49", "格位 3"]);
  await page.locator("tbody input").nth(1).press("Space");
  await click("#rack");
  await text("核对已选 2 · 隐藏 1");
  await page.getByText("下一页", { exact: true }).click();
  assert.equal(await page.locator(".picked #slot49").count(), 1);
  await page.fill("#search", "sentinel");
  assert.match(await page.innerText("#slot49"), /已占/);
  await page.fill("#search", "");
  await page.press("#slot49", "Enter");
  await page.locator("dialog").waitFor();
  await page.keyboard.press("Escape");
  await page.locator("dialog").waitFor({ state: "detached" });
  assert(
    await page
      .locator("#slot49")
      .evaluate((el) => el === document.activeElement),
  );
  await click("#table");
  await fits();
  await click("#wall");
  await text("年份未知");
  await fits();
  await require("./catalog.cjs")(page, assert);
  assert.equal(await page.locator("script").count(), 1);
  console.log(
    "Inventory: gallery, table, rack, selection, responsive layout and Owner lifecycle passed",
  );
};
