/* Run against an installed build with an isolated learning database. */
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
(async () => {
  const browser = await chromium.launch({channel:"msedge",headless:true});
  try {
    const page=await browser.newPage();
    await page.goto("http://127.0.0.1:17841/");
    if (process.argv.includes("--reopen")) {
      await page.locator("#book").click();
      await page.locator("#items li").filter({hasText:"They went home."}).waitFor();
      console.log("Restart: saved sentence visible");
      return;
    }
    await page.locator("#edit").click();
    await page.locator("#draft").fill("They went home.");
    await page.locator("#apply").click();

    await page.getByText("went",{exact:true}).click();
    await page.waitForFunction(()=>document.querySelector("#word").textContent==="go");
    assert.match(await page.locator("#meaning").textContent(),/去/);
    assert.ok((await page.locator("#meta").textContent()).length>1);
    await page.locator("#save").click();
    await page.locator("#book").click();
    await page.locator("#items li").filter({hasText:"They went home."}).waitFor();
    await page.locator("#edit").click();
    await page.locator("#draft").fill("give up");
    await page.locator("#apply").click();
    await page.locator("#line span").filter({hasText:/^give$/}).waitFor();
    const tokens=page.locator("#line span");
    const start=await tokens.first().boundingBox(), end=await tokens.last().boundingBox();
    await page.mouse.move(start.x+1,start.y+start.height/2);
    await page.mouse.down();
    await page.mouse.move(end.x+end.width+1,end.y+end.height/2,{steps:12});
    await page.mouse.up();
    await page.waitForFunction(()=>document.querySelector("#word").textContent==="give up");
    assert.match(await page.locator("#meaning").textContent(),/放弃/);
    console.log("Edge: drag-select phrase give up passed");
    console.log("Edge: manual correction, click, go, Chinese definition, save, favorites passed");
  } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});



