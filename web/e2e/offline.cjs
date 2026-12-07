// (etap Y2) Tryb offline w wozie i tryb kabiny: service worker i skorupa aplikacji, „Zapisz okolicę do pracy offline”
// z karty wyjazdowej (powiat wokół szkoły pod Krakowem), potem context.setOffline(true) i karta z pamięci urządzenia:
// obiekt, dojazd, trasa (graf województwa z pamięci), historia KSRG; tryb kabiny (kontrast, duże przyciski, noc), czytanie.
// Uruchom: node e2e/offline.cjs [URL] [katalog_zrzutów]   (wymaga builda produkcyjnego — w dev nie ma service workera)
const { args, ok, summary, launch, page } = require("./helpers.cjs");
const { base, out } = args("offline");
const SCHOOL = [50.1504, 19.9326];

(async () => {
  const b = await launch();
  const p = await page(b, { area: "pl" });
  const url = `${base}/#/mapa/pl?wyjazd=${SCHOOL[0]},${SCHOOL[1]}`;
  await p.goto(url);
  const sw = await p.evaluate(() => navigator.serviceWorker.ready.then((r) => !!r.active).catch(() => false));
  ok(sw, "service worker aktywny");
  const man = await p.evaluate(() => fetch("/manifest.webmanifest").then((r) => r.json()).then((m) => m.name + " · " + m.icons.length + " ikony").catch((e) => "błąd " + e));
  ok(/Pożoga/.test(man), "manifest PWA: " + man);
  await p.reload();                                       // strona pod kontrolą service workera
  await p.waitForSelector("[data-testid=dep-panel] .dep-sec[data-sec=braki]", { timeout: 60000 });
  ok(await p.evaluate(() => !!navigator.serviceWorker.controller), "strona pod kontrolą service workera");

  // 1. zapis okolicy
  await p.click("[data-testid=offline-prepare]");
  await p.waitForSelector("[data-testid=offline-plan]", { timeout: 60000 });
  const plan = (await p.locator("[data-testid=offline-plan]").innerText()).replace(/\s+/g, " ");
  const mb = +(plan.match(/ok\. ([\d,]+) MB/) || [0, "0"])[1].replace(",", ".");
  ok(/KP PSP|KM PSP/.test(plan) && mb > 5 && mb <= 200, `plan pobrania: ${plan.slice(0, 120)}`);
  const t0 = Date.now();
  await p.click("[data-testid=offline-go]");
  await p.waitForSelector("[data-testid=offline-saved]", { timeout: 15 * 60000 });
  const saved = (await p.locator("[data-testid=offline-saved]").innerText()).replace(/\s+/g, " ");
  ok(/Zapisano do pracy offline/.test(saved), `zapisano w ${Math.round((Date.now() - t0) / 1000)} s: ${saved.slice(0, 140)}`);

  // 2. bez sieci: nowe otwarcie karty z pamięci
  await p.context().setOffline(true);
  await p.reload();
  await p.waitForSelector("[data-testid=dep-panel] .dep-sec[data-sec=braki]", { timeout: 60000 });
  const off = await p.locator("[data-testid=dep-offline]").innerText().catch(() => "");
  ok(/Offline — karta z pamięci urządzenia \(okolica zapisana/.test(off), "etykieta offline: " + off.slice(0, 110));
  const sec = (id) => p.locator(`[data-testid=dep-panel] .dep-sec[data-sec=${id}]`).innerText();
  ok(/Szkoła/i.test(await sec("obiekt")), "offline: obiekt w miejscu (szkoła)");
  ok(/JRG PSP: ok\. \d+ min/.test(await sec("dojazd")), "offline: dojazd z modelu");
  await p.waitForSelector("[data-testid=dep-route]:not([data-state=wait])", { timeout: 90000 }).catch(() => {});
  const rt = await p.locator("[data-testid=dep-route]").getAttribute("data-state").catch(() => null);
  ok(rt === "ok", "offline: trasa z JRG na grafie z pamięci — " + ((await p.locator("[data-testid=dep-route]").innerText().catch(() => "")).split("\n")[0]));
  ok(/średnio na rok/.test(await sec("historia")), "offline: historia KSRG");
  ok(/niedostępna|brak połączenia/.test(await sec("warunki")), "offline: wiatr — jawnie niedostępny");
  const failed = await p.locator("[data-testid=dep-panel] .err").first().innerText().catch(() => "");
  ok(!/obiekty PSP|komórka Delty/.test(failed), "offline: bez braków obiektów i komórki" + (failed ? ` (${failed.slice(0, 80)})` : ""));
  await p.waitForTimeout(3000);
  await p.screenshot({ path: out + "/1_offline.png" });

  // 3. tryb kabiny i noc
  await p.click("[data-testid=dep-cabin]");
  const cab = await p.evaluate(() => ({ on: document.body.classList.contains("cabin"),
    fs: getComputedStyle(document.querySelector("[data-testid=dep-panel]")).fontSize,
    bh: document.querySelector("[data-testid=dep-cabin]").getBoundingClientRect().height }));
  ok(cab.on && parseFloat(cab.fs) >= 17 && cab.bh >= 44, `tryb kabiny: czcionka ${cab.fs}, przycisk ${Math.round(cab.bh)} px`);
  await p.click("[data-testid=dep-night]");
  ok(await p.evaluate(() => document.body.classList.contains("cabin-night")), "tryb nocny");
  await p.screenshot({ path: out + "/2_kabina_noc.png" });
  await p.click("[data-testid=dep-read]");
  await p.waitForTimeout(2500);
  const rd = await p.locator("[data-testid=dep-read]").innerText();
  const msg = await p.locator("[data-testid=dep-panel] [role=status]").allInnerTexts();
  ok(/Zatrzymaj/.test(rd) || msg.some((m) => /Czytanie niedostępne: brak lokalnego głosu/.test(m)), "czytanie: lokalny głos albo jawny brak — " + (/Zatrzymaj/.test(rd) ? "czyta" : "brak głosu lokalnego"));
  await p.click("[data-testid=dep-cabin]");
  ok(await p.evaluate(() => !document.body.classList.contains("cabin")), "wyłączenie trybu kabiny");
  await p.context().setOffline(false);
  ok(!p.errs.length, "bez błędów strony" + (p.errs.length ? ": " + p.errs.slice(0, 2).join(" | ") : ""));
  await b.close();
  summary("offline");
})();
