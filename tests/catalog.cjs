module.exports = async (page, assert) => {
  const click = (s) => page.click(s);
  const button = (name) =>
    page.locator("dialog").getByRole("button", { name, exact: true }).click();
  const confirm = async () => {
    await click("#confirmCatalog");
    await page.locator("dialog").waitFor({ state: "detached" });
    await page.locator("#manage").waitFor();
  };
  const edit = async () => {
    await page
      .locator("article")
      .filter({ hasText: "Synthetic" })
      .locator(".single button")
      .filter({ hasText: "格位 49" })
      .click();
    await click("#editBottle");
  };
  const enter = async (loc) => {
    await loc.press("Enter");
  };
  await page.setViewportSize({ width: 320, height: 640 });
  await enter(page.locator("#manage"));
  await enter(
    page.locator("dialog").getByRole("button", { name: "列表", exact: true }),
  );
  await page.locator("dialog input[name=name]").pressSequentially("Missing");
  await page.getByLabel("智能列表").press("Space");
  await page.getByLabel("字段", { exact: true }).selectOption("producer");
  await page.getByLabel("比较", { exact: true }).selectOption("unknown");
  await enter(page.locator("dialog").getByText("预览保存", { exact: true }));
  await page.locator("#confirmCatalog").waitFor();
  assert(
    await page
      .locator("dialog")
      .evaluate((el) => el.scrollWidth <= el.clientWidth),
  );
  await enter(page.locator("#confirmCatalog"));
  const options = page.locator("[aria-label=筛选列表]");
  await options.filter({ hasText: "Missing (4)" }).waitFor();
  await page.setViewportSize({ width: 360, height: 740 });
  await edit();
  await page.fill("[name=producer]", "Sample Estate");
  await page.fill("[name=region]", "Test Region");
  await button("预览档案");
  await confirm();
  await page
    .getByText(/Sample Estate/)
    .first()
    .waitFor();
  await edit();
  assert.match(await options.innerText(), /Missing \(2\)/);
  await button("酒标");
  const buffer = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 80;
    canvas.height = 120;
    canvas.getContext("2d").fillRect(10, 20, 60, 80);
    return canvas.toDataURL().split(",")[1];
  });
  await page
    .locator("input[type=file]")
    .first()
    .setInputFiles({
      name: "synthetic.png",
      mimeType: "image/png",
      buffer: Buffer.from(buffer, "base64"),
    });
  await confirm();
  await page.waitForFunction(
    () => document.querySelector("article img")?.naturalWidth === 80,
  );
  await click("#manage");
  await page.fill("input[name=name]", "Sample Tag");
  await button("预览保存");
  await confirm();
  await click("#manage");
  await button("添加已选");
  await page.getByText(/影响 2 瓶/).waitFor();
  await confirm();
  await page.getByText(/Sample Tag · 2/).waitFor();
  await click("#manage");
  await button("列表");
  await page.fill("input[name=name]", "Dynamic");
  await page.getByLabel("智能列表").check();
  await button("预览保存");
  await confirm();
  assert.match(
    await page.locator("[aria-label=筛选列表]").innerText(),
    /Dynamic \(3\)/,
  );
  await edit();
  await button("变更位置");
  await page.selectOption("[name=location]", "fridge");
  await button("预览位置");
  await confirm();
  await page
    .locator(".single button")
    .filter({ hasText: "冰箱" })
    .first()
    .waitFor();
  assert(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  );
  console.log(
    "C06-C12: metadata, image, dynamic list, batch, named location and mobile passed",
  );
};
