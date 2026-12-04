// Browser end-to-end smoke test (Mock provider, no API key).
// Usage: node scripts/e2e_smoke.js <video_path> [base_url] [screenshot_dir]
const { chromium } = require("playwright");

(async () => {
  const video = process.argv[2];
  const base = process.argv[3] || "http://127.0.0.1:8765";
  const shots = process.argv[4] || ".";
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1280, height: 1600 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  const step = (s) => console.log("✓", s);

  await page.goto(base);
  await page.waitForSelector("#statusBar .pill");
  await page.fill("#inPath", video);
  await page.fill("#inMap", "Ascent");
  await page.fill("#inAgent", "Jett");
  await page.selectOption("#inSide", "attack");
  await page.click("#btnImport");
  await page.waitForSelector("#secPlayer:not(.hidden)");
  await page.waitForFunction(() => document.getElementById("video").readyState >= 1);
  step("imported, player loaded");

  for (const [a, b] of [[12, 30], [40, 58]]) {
    await page.evaluate((t) => { const v = document.getElementById("video"); v.currentTime = t; }, a);
    await page.waitForFunction((t) => Math.abs(document.getElementById("video").currentTime - t) < 0.05, a);
    await page.click("#btnIn");
    await page.evaluate((t) => { document.getElementById("video").currentTime = t; }, b);
    await page.waitForFunction((t) => Math.abs(document.getElementById("video").currentTime - t) < 0.05, b);
    await page.click("#btnOut");
    await page.click("#btnAddSeg");
    await page.waitForFunction((n) => document.querySelectorAll("#segList li b").length === n, a === 12 ? 1 : 2);
  }
  step("selected 2 segments with the player (I/O)");

  await page.click("#btnPrepare");
  await page.waitForSelector("#prepOut .thumbs img", { timeout: 120000 });
  step("local cut + scan done: " + (await page.locator("#prepOut .warnc").allTextContents()).join(", "));

  await page.selectOption("#selProvider", "mock");
  await page.click("#btnPlan");
  await page.waitForSelector("#planOut .plan");
  if (await page.isDisabled("#btnRun")) throw new Error("plan not ok: " + (await page.textContent("#planOut")));
  step("plan shown: " + (await page.textContent("#planOut .plan div")).trim());
  await page.screenshot({ path: `${shots}/e2e_plan.png`, fullPage: true });

  await page.click("#btnRun");
  await page.waitForSelector("#cards .fcard", { timeout: 60000 });
  step(`analysis done, ${await page.locator("#cards .fcard").count()} cards`);

  const card = page.locator("#cards .fcard").nth(2);
  const tCard = parseFloat(await card.getAttribute("data-t"));
  await card.locator(".time").click();
  await page.waitForFunction((t) => { const v = document.getElementById("video"); return v.currentTime >= t - 0.05 && v.currentTime < t + 1.5; }, tCard);
  const cur = await page.evaluate(() => document.getElementById("video").currentTime);
  if (tCard < 40) throw new Error("expected a card in segment #1 (original time >= 40s), got " + tCard);
  step(`clicked card -> video.currentTime=${cur.toFixed(2)} (original time ${tCard}, not clip-relative)`);
  await page.evaluate(() => document.getElementById("video").pause());

  const thumb = card.locator(".thumbs figure").first();
  const thumbT = await thumb.locator("figcaption").textContent();
  await thumb.click();
  const [mm, ss] = thumbT.split(":").map(Number);
  await page.waitForFunction((t) => Math.abs(document.getElementById("video").currentTime - t) < 0.05, mm * 60 + ss);
  step(`clicked evidence frame ${thumbT} -> video.currentTime matches the frame's original time`);

  const mdHref = await page.getAttribute("#lnkMd", "href");
  const md = await page.evaluate(async (h) => (await fetch(h)).text(), mdHref);
  const js = await page.evaluate(async (h) => (await fetch(h.replace("fmt=md", "fmt=json"))).json(), mdHref);
  if (!md.includes("原片") || !js.analysis.findings.length) throw new Error("export failed");
  step(`export md (${md.length} chars) + json (${js.analysis.findings.length} findings)`);

  await page.screenshot({ path: `${shots}/e2e_result.png`, fullPage: true });
  if (errors.length) throw new Error("console errors: " + errors.join(" | "));
  console.log("E2E OK");
  await browser.close();
})().catch((e) => { console.error("E2E FAILED:", e.message); process.exit(1); });
