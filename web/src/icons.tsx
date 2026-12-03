import React from "react";

/** Ikony interfejsu: własny zestaw, jedna grubość linii (1,6 px na siatce 20 px), bez wypełnień poza akcentami.
 *  Zastępują emoji — te same na każdym systemie, skalują się z tekstem (1em), dziedziczą kolor. */

type P = { size?: number | string; className?: string; title?: string };

function Svg({ size = "1.15em", className, title, children }: P & { children: React.ReactNode }) {
  return (
    <svg viewBox="0 0 20 20" width={size} height={size} className={`ico ${className ?? ""}`} fill="none" stroke="currentColor"
      strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" role={title ? "img" : undefined}
      aria-hidden={title ? undefined : true} aria-label={title}>
      {title && <title>{title}</title>}
      {children}
    </svg>
  );
}

export const Flame = (p: P) => <Svg {...p}><path d="M10 2.5c.6 3 3.9 4.6 3.9 8.7a3.9 3.9 0 0 1-7.8 0c0-2 .9-3.1 1.7-4.4.3 1.3 1 2 1 2s-.4-3.6 1.2-6.3z" /></Svg>;
export const Waves = (p: P) => <Svg {...p}><path d="M2.5 7c1.25 0 1.25-1.2 2.5-1.2S6.25 7 7.5 7 8.75 5.8 10 5.8 11.25 7 12.5 7s1.25-1.2 2.5-1.2S16.25 7 17.5 7" /><path d="M2.5 11c1.25 0 1.25-1.2 2.5-1.2S6.25 11 7.5 11s1.25-1.2 2.5-1.2 1.25 1.2 2.5 1.2 1.25-1.2 2.5-1.2 1.25 1.2 2.5 1.2" /><path d="M2.5 15c1.25 0 1.25-1.2 2.5-1.2S6.25 15 7.5 15s1.25-1.2 2.5-1.2 1.25 1.2 2.5 1.2 1.25-1.2 2.5-1.2 1.25 1.2 2.5 1.2" /></Svg>;
export const Wind = (p: P) => <Svg {...p}><path d="M2.5 7.5h9a2.3 2.3 0 1 0-2.3-2.3" /><path d="M2.5 11h12.2a2.4 2.4 0 1 1-2.4 2.4" /><path d="M2.5 14.5h5" /></Svg>;
export const Sun = (p: P) => <Svg {...p}><circle cx="10" cy="10" r="3.3" /><path d="M10 2.5v1.8M10 15.7v1.8M2.5 10h1.8M15.7 10h1.8M4.7 4.7l1.3 1.3M14 14l1.3 1.3M4.7 15.3 6 14M14 6l1.3-1.3" /></Svg>;
export const Snow = (p: P) => <Svg {...p}><path d="M10 2.5v15M3.5 6.25l13 7.5M3.5 13.75l13-7.5" /><path d="m8 3.8 2 1.6 2-1.6M8 16.2l2-1.6 2 1.6" /></Svg>;
export const Bell = (p: P) => <Svg {...p}><path d="M5.2 13.6V9a4.8 4.8 0 0 1 9.6 0v4.6l1.3 1.6H3.9z" /><path d="M8.3 17.2a1.8 1.8 0 0 0 3.4 0" /></Svg>;
export const Search = (p: P) => <Svg {...p}><circle cx="8.8" cy="8.8" r="5.3" /><path d="m12.7 12.7 4.3 4.3" /></Svg>;
export const Menu = (p: P) => <Svg {...p}><path d="M3.5 5.5h13M3.5 10h13M3.5 14.5h13" /></Svg>;
export const Star = ({ filled, ...p }: P & { filled?: boolean }) => <Svg {...p}><path d="m10 2.8 2.2 4.6 5 .6-3.7 3.4 1 5-4.5-2.5-4.5 2.5 1-5L2.8 8l5-.6z" fill={filled ? "currentColor" : "none"} /></Svg>;
export const Info = (p: P) => <Svg {...p}><circle cx="10" cy="10" r="7.3" /><path d="M10 9v4.6M10 6.4v.1" /></Svg>;
export const Chevron = (p: P) => <Svg {...p}><path d="m5.5 8 4.5 4.5L14.5 8" /></Svg>;
export const Close = (p: P) => <Svg {...p}><path d="m5 5 10 10M15 5 5 15" /></Svg>;
export const Home = (p: P) => <Svg {...p}><path d="M3 9.2 10 3.5l7 5.7" /><path d="M5 8v8.5h10V8" /><path d="M8.3 16.5v-4.3h3.4v4.3" /></Svg>;
export const MapIcon = (p: P) => <Svg {...p}><path d="m2.8 5 4.6-1.8 5.2 1.8 4.6-1.8v11.8l-4.6 1.8-5.2-1.8L2.8 16.8z" /><path d="M7.4 3.2V15M12.6 5v11.8" /></Svg>;
export const Team = (p: P) => <Svg {...p}><circle cx="7.3" cy="7" r="2.7" /><path d="M2.6 16.3a4.7 4.7 0 0 1 9.4 0" /><path d="M12.6 4.5a2.6 2.6 0 0 1 0 5M14.2 12a4.6 4.6 0 0 1 3.2 4.3" /></Svg>;
export const Chart = (p: P) => <Svg {...p}><path d="M3 3v14h14" /><path d="M6.5 13.5v-3M10 13.5V7.2M13.5 13.5V9.6" /></Svg>;
export const Check = (p: P) => <Svg {...p}><path d="m4 10.5 3.8 3.8L16 6" /></Svg>;
export const Comment = (p: P) => <Svg {...p}><path d="M3.5 4.5h13v8.8H9l-3.8 3v-3H3.5z" /></Svg>;
export const Up = (p: P) => <Svg {...p}><path d="M10 15.5v-11M5.5 9 10 4.5 14.5 9" /></Svg>;
export const Down = (p: P) => <Svg {...p}><path d="M10 4.5v11M5.5 11l4.5 4.5 4.5-4.5" /></Svg>;
export const Plus = (p: P) => <Svg {...p}><path d="M10 4.5v11M4.5 10h11" /></Svg>;
export const Arrow = (p: P) => <Svg {...p}><path d="M4 10h12M11.5 5.5 16 10l-4.5 4.5" /></Svg>;
export const Swap = (p: P) => <Svg {...p}><path d="M3.5 7h12l-3-3M16.5 13h-12l3 3" /></Svg>;
export const Truck = (p: P) => <Svg {...p}><path d="M2.5 5.5h9v8h-9zM11.5 8.5h3.3l2.7 2.8v2.2h-6" /><circle cx="6" cy="14.6" r="1.5" /><circle cx="14.2" cy="14.6" r="1.5" /></Svg>;
export const Diamond = (p: P) => <Svg {...p}><path d="m10 3 7 7-7 7-7-7z" /></Svg>;
export const Print = (p: P) => <Svg {...p}><path d="M5.5 7.5V3h9v4.5M5.5 14H3.5V7.5h13V14h-2" /><path d="M5.5 11.5h9V17h-9z" /></Svg>;
export const Moon = (p: P) => <Svg {...p}><path d="M15.8 12.3A6.6 6.6 0 0 1 7.7 4.2a6.6 6.6 0 1 0 8.1 8.1z" /></Svg>;
export const Warn = (p: P) => <Svg {...p}><path d="M10 3.2 17.5 16.5h-15z" /><path d="M10 8.3v3.6M10 14.2v.1" /></Svg>;

const HZ: Record<string, (p: P) => React.ReactElement> = { wildfire: Flame, flood: Waves, wind: Wind, heat: Sun, cold: Snow };

/** Ikona zjawiska (pożary, powodzie, wichury, upał, mróz). */
export function HzIcon({ hazard, ...p }: P & { hazard?: string | null }) {
  const C = hazard ? HZ[hazard] : null;
  return C ? <C {...p} /> : null;
}
