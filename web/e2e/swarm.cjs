// (etap H) : rój agentów w demo statycznym — panel „Rój agentów”, karty z agentem, korekta SD od Krytyka po zmianie wiatru,
// punkt czerpania od Wody (warianty), auto-wpisy z „Cofnij”, przełącznik poziomu, widok KDR (telefon), plan sił MILP (wichura)
const { chromium } = require("playwright");
const fs = require("fs");
const base = process.argv[2] || "http://localhost:8090";
const out = process.argv[3] || __dirname + "/h_static_shots";
fs.mkdirSync(out, { recursive: true });
const ok = (c, msg) => { console.log((c ? "OK  " : "FAIL") + " " + msg); if (!c) process.exitCode = 1; };

async function startExercise(p, name) {
  await p.goto(base + "/#/pulpit/woj:22");
  const start = p.locator(`.live-strip button:has-text('${name}')`);
  await start.waitFor({ timeout: 30000 });
  await start.click();
  await p.waitForSelector(".exercise-bar", { timeout: 15000 });
  await p.click(".exercise-bar button:has-text('×8')");
}
async function openIncident(p, title) {
  const row = p.locator(`.inc-row:has-text('${title}')`);
  for (let i = 0; i < 40 && !(await row.count()); i++) {
    await p.locator(".live-seg button:has-text('Zdarzenia')").click().catch(() => {});
    await p.waitForTimeout(1500);
  }
  await row.first().click();
  await p.waitForSelector(".inc-card", { timeout: 15000 });
}

(async () => {
  const b = await chromium.launch({ args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  const errs = [];
  const mk = async (vp) => {
    const ctx = await b.newContext(vp);
    const p = await ctx.newPage();
    p.on("pageerror", (e) => errs.push("PAGEERR " + e.message));
    p.on("console", (m) => { if (m.type() === "error" && !/404|Failed to load resource|ERR_/.test(m.text())) errs.push(m.text()); });
    await p.addInitScript(() => { localStorage.setItem("pozoga.area", "woj:22"); localStorage.setItem("pozoga.onboarded", "1"); });
    return p;
  };

  // ---------------------------------------------------------------- pożar budynku: Krytyk + Woda + autopilot
  const p = await mk({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
  await startExercise(p, "Pożar budynku");
  await openIncident(p, "Pożar budynku");
  let korekta = false, woda = false;
  const t0 = Date.now();
  while (Date.now() - t0 < 180000 && !(korekta && woda)) {
    const cards = p.locator(".inc-card .prop-list .prop:has(button:has-text('Przyjmij'))");
    const n = await cards.count();
    let clicked = false;
    for (let i = 0; i < n && !clicked; i++) {
      const c = cards.nth(i);
      const txt = (await c.innerText().catch(() => "")) || "";
      if (/Krytyk/.test(txt) && /poza zagrożeniem|przenie/i.test(txt)) {
        await c.screenshot({ path: out + "/1_korekta.png" });
        ok(/wiatrem po zmianie/.test(txt), "Krytyk: SD w sektorze z wiatrem po zmianie → wariant z planu terenowego");
        await c.locator("button:has-text('Przyjmij')").first().click(); korekta = clicked = true;
      } else if (/punkt czerpania/.test(txt)) {
        ok(/Woda/.test(txt), "karta z podpisem agenta Woda");
        await c.locator("button:has-text('Zmień')").click().catch(() => {});
        const radios = await c.locator("input[type=radio]").count();
        ok(radios >= 1, `punkt wody: warianty do wyboru (${radios})`);
        await c.screenshot({ path: out + "/2_punkt_wody.png" });
        await c.locator("button:has-text('Przyjmij')").first().click(); woda = clicked = true;
      } else if (/Zadysponuj|Stanowisko dowodzenia/.test(txt)) {
        await c.locator("button:has-text('Przyjmij')").first().click(); clicked = true;
      }
    }
    await p.waitForTimeout(clicked ? 400 : 1200);
  }
  ok(korekta, "propozycja korekty SD od Krytyka przyjęta");
  ok(woda, "propozycja punktu czerpania od Wody przyjęta");
  await p.waitForTimeout(1500);
  const feats = await p.locator(".inc-card .tac-feats").innerText().catch(() => "");
  ok(/przeniesione/.test(feats), "mapa taktyczna: SD przeniesione");
  ok(/wod|czerp|hydrant/i.test(feats), "mapa taktyczna: punkt wody");
  // panel Rój
  const sw = p.locator(".inc-card details.swarm");
  await sw.waitFor({ timeout: 10000 });
  await sw.locator("summary").click();
  const nAg = await sw.locator(".sw-agent").count();
  ok(nAg >= 10, `panel Rój: ${nAg} agentów`);
  ok(/woda w cysternach/.test(await sw.innerText()), "agent Woda: co widzi (woda w cysternach)");
  const autos = sw.locator(".swarm-feed li.auto");
  ok(await autos.count() >= 2, `czynności autopilota w strumieniu: ${await autos.count()}`);
  await sw.screenshot({ path: out + "/3_roj.png" });
  const undoBtn = sw.locator(".swarm-feed li.auto button:has-text('Cofnij')").first();
  if (await undoBtn.count()) {
    await undoBtn.click();
    await p.waitForSelector(".inc-card .swarm-feed li .struck", { timeout: 10000 }).catch(() => {});
    ok(await p.locator(".inc-card .swarm-feed li .struck").count() >= 1, "Cofnij: czynność autopilota przekreślona");
    ok(await p.locator(".inc-card .timeline .retracted, .inc-card .struck").count() >= 1, "oś czasu: wpis wycofany");
  } else ok(false, "brak przycisku Cofnij");
  const prog = sw.locator(".sw-agent[data-agent='prognosta']");
  await prog.locator("button:has-text('wył.')").click();
  await p.waitForTimeout(600);
  ok(/lv-off/.test(await prog.getAttribute("class")), "przełącznik poziomu: Prognosta wyłączony");
  await prog.getByRole("button", { name: "auto", exact: true }).click();
  // widok KDR
  await p.locator(".inc-card button:has-text('Widok KDR')").click();
  await p.waitForSelector(".kdr", { timeout: 10000 });
  const ind = await p.locator(".kdr-ind").innerText();
  ok(/woda/i.test(ind) && /wiatr/i.test(ind) && /rota/i.test(ind), "KDR: wskaźniki woda / wiatr / rota — " + ind.replace(/\s+/g, " "));
  await p.setViewportSize({ width: 390, height: 844 });
  await p.waitForTimeout(1200);
  await p.screenshot({ path: out + "/4_kdr_telefon.png" });
  ok(await p.locator(".kdr-sheet").isVisible(), "KDR na telefonie: dolny arkusz");
  ok(await p.locator(".kdr-report textarea").count() === 1, "KDR: szybki meldunek");
  await p.locator(".kdr-report textarea").fill("KDR: ćwiczenie — test meldunku z widoku KDR");
  await p.locator(".kdr-report button:has-text('Wyślij')").click();
  await p.waitForSelector(".kdr [role=status]:has-text('Meldunek')", { timeout: 8000 }).catch(() => {});
  ok(await p.locator(".kdr [role=status]:has-text('Meldunek')").count() >= 1, "KDR: meldunek w osi czasu");
  await p.locator(".kdr button:has-text('Zamknij widok KDR')").click();
  await p.waitForSelector(".kdr", { state: "detached", timeout: 8000 }).catch(() => {});
  ok(!(await p.locator(".kdr").count()), "KDR: zamknięcie widoku");

  // ---------------------------------------------------------------- wichura: plan sił MILP
  const q = await mk({ viewport: { width: 1440, height: 950 }, deviceScaleFactor: 1 });
  await startExercise(q, "Wichura");
  await q.waitForSelector(".call-row", { timeout: 30000 });
  await openIncident(q, "Pożar lasu");
  const first = q.locator(".inc-card .prop-list .prop:has-text('Zadysponuj') button:has-text('Przyjmij')");
  await first.first().waitFor({ timeout: 60000 });
  await first.first().click();
  const plan = q.locator(".inc-card .prop:has(.plan-tab)");
  await plan.first().waitFor({ timeout: 120000 }).catch(() => {});
  ok(await plan.count() >= 1, "plan sił (Optymalizator) widoczny w karcie zdarzenia");
  if (await plan.count()) {
    const pt = await plan.first().innerText();
    ok(/Optymalizator/.test(pt), "karta planu z podpisem agenta");
    ok(/najbliższy wolny po kolei/.test(pt), "porównanie z heurystyką „najbliższy wolny”");
    const rows = await plan.first().locator(".plan-tab tbody tr").count();
    ok(rows >= 2, `tabela przydziałów: ${rows} wierszy, 2 zdarzenia`);
    await plan.first().screenshot({ path: out + "/5_plan.png" });
    const mine = plan.first().locator(".plan-tab tbody tr:has-text('Pożar lasu') td b").first();
    const unit = (await mine.innerText()).trim();
    await plan.first().locator("button:has-text('Przyjmij')").first().click();
    await q.waitForSelector(`.inc-card .disp-list li:has-text('${unit.slice(0, 20)}')`, { timeout: 10000 }).catch(() => {});
    ok(await q.locator(`.inc-card .disp-list li:has-text('${unit.slice(0, 20)}')`).count() >= 1, "plan przyjęty → zastęp w siłach zdarzenia: " + unit);
    await q.locator(".inc-card").screenshot({ path: out + "/6_po_planie.png" });
  }
  ok(!errs.length, "brak błędów konsoli: " + errs.slice(0, 3).join(" | "));
  await b.close();
})();
