/** Bazy Lotniczego Pogotowia Ratunkowego (śmigłowcowe zespoły HEMS i samolotowy zespół transportowy).
 *  Źródło listy i godzin dyżurów: Ministerstwo Zdrowia, gov.pl/web/zdrowie/lotnicze-zespoly-ratownictwa-medycznego
 *  (stan 07.12.2026). Położenie: adres z listy geokodowany usługą UUG GUGiK; gdzie adres to tylko lotnisko —
 *  współrzędne lotniska / lądowiska z OpenStreetMap (acc „lotnisko”). Godziny lotów zależą też od pogody i dnia. */
export type LprBase = { name: string; lat: number; lon: number; h24: boolean; acc: "adres" | "ulica" | "lotnisko"; note?: string };

export const LPR_SOURCE = "Ministerstwo Zdrowia — lista baz LPR (gov.pl, 07.12.2026); położenie: UUG GUGiK / OSM";

export const LPR_BASES: LprBase[] = [
  { name: "LPR Wrocław", lat: 51.10394, lon: 16.89761, h24: true, acc: "adres" },
  { name: "LPR Bydgoszcz (Żołędowo)", lat: 53.20937, lon: 18.10436, h24: false, acc: "adres" },
  { name: "LPR Lublin (Janowice)", lat: 51.24019, lon: 22.73291, h24: true, acc: "adres" },
  { name: "LPR Zielona Góra (Przylep)", lat: 51.9787, lon: 15.4644, h24: false, acc: "lotnisko" },
  { name: "LPR Gorzów Wielkopolski", lat: 52.76075, lon: 15.23454, h24: false, acc: "adres" },
  { name: "LPR Łódź (Lublinek)", lat: 51.7219, lon: 19.3981, h24: false, acc: "lotnisko" },
  { name: "LPR Kraków (Kokotów)", lat: 50.02236, lon: 20.07038, h24: true, acc: "adres" },
  { name: "LPR Warszawa (Babice)", lat: 52.27278, lon: 20.91028, h24: true, acc: "adres" },
  { name: "LPR Płock", lat: 52.56296, lon: 19.71231, h24: false, acc: "adres" },
  { name: "LPR Sokołów Podlaski", lat: 52.42231, lon: 22.21663, h24: false, acc: "adres" },
  { name: "LPR Samolotowy Zespół Transportowy (Warszawa)", lat: 52.17303, lon: 20.97431, h24: true, acc: "adres",
    note: "transport lotniczy, nie zespół śmigłowcowy" },
  { name: "LPR Opole (Polska Nowa Wieś)", lat: 50.63597, lon: 17.78254, h24: false, acc: "adres" },
  { name: "LPR Sanok", lat: 49.5765, lon: 22.20439, h24: false, acc: "ulica" },
  { name: "LPR Białystok (Krywlany)", lat: 53.10325, lon: 23.16084, h24: false, acc: "adres" },
  { name: "LPR Suwałki", lat: 54.07256, lon: 22.90694, h24: false, acc: "adres" },
  { name: "LPR Gdańsk", lat: 54.37326, lon: 18.49588, h24: true, acc: "adres" },
  { name: "LPR Katowice (Muchowiec)", lat: 50.24077, lon: 19.0301, h24: false, acc: "adres" },
  { name: "LPR Kielce (Masłów)", lat: 50.90139, lon: 20.7299, h24: false, acc: "adres" },
  { name: "LPR Olsztyn (Gryźliny)", lat: 53.61111, lon: 20.35442, h24: false, acc: "adres" },
  { name: "LPR Poznań (Ławica)", lat: 52.42007, lon: 16.84403, h24: true, acc: "adres" },
  { name: "LPR Ostrów Wielkopolski (Michałków)", lat: 51.70141, lon: 17.83775, h24: false, acc: "adres" },
  { name: "LPR Szczecin (Goleniów)", lat: 53.5847, lon: 14.9022, h24: false, acc: "lotnisko" },
  { name: "LPR Koszalin — baza sezonowa (Zegrze Pomorskie)", lat: 54.05208, lon: 16.28019, h24: false, acc: "lotnisko",
    note: "czynna od 1 czerwca do 5 września" },
];

/** Czy baza ma dyżur w danej chwili (wg listy MZ; pogoda i loty z innymi zadaniami — nieznane). */
export function lprOnDuty(b: LprBase, d = new Date()): boolean {
  if (b.note?.startsWith("czynna od 1 czerwca")) {
    const md = (d.getMonth() + 1) * 100 + d.getDate();
    if (md < 601 || md > 905) return false;
  }
  if (b.h24) return true;
  const h = d.getHours() + d.getMinutes() / 60;
  return h >= 7 && h < 20;
}
