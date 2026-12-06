/** Wspólne typy mapy sytuacyjnej. */
export type Selection = { type: string; id: string; lat?: number; lon?: number; kind?: string; name?: string; props?: any; at?: [number, number] } | null;
export type Tip = (html: string | null, info: any) => void;
export type Pick = (s: Selection) => void;
/** pad: odstęp kadru od krawędzi (px) — np. pod panelem karty po lewej, żeby punkt nie był zasłonięty. */
export type Focus = { lat: number; lon: number; zoom?: number; pad?: { left?: number; right?: number; top?: number; bottom?: number } } | null;
