/** One-colour line icons (24×24 grid). They take the colour and size of the text around them. */
const P: Record<string, string> = {
  map: "M9 4 3 6.5v13.5l6-2.5 6 2.5 6-2.5V4l-6 2.5L9 4zM9 4v13.5M15 6.5V20",
  heat: "M12 3c1 4 5 5.5 5 10.5a5 5 0 0 1-10 0c0-2 1-3.2 2-4.5.6 1 1.2 1.500 2 2C11.500 8 11 6 12 3z",
  hospital: "M4 21V7l8-4 8 4v14M2.500 21h19M12 8.500v6M9 11.500h6M10 21v-3.500h4V21",
  flask: "M9 3h6M10 3v6l-5.500 9.500A1.700 1.700 0 0 0 6 21h12a1.700 1.700 0 0 0 1.500-2.500L14 9V3M7.500 15h9",
  list: "M9 6h11M9 12h11M9 18h11M4.500 6h.01M4.500 12h.01M4.500 18h.01",
  road: "M7 3 4 21M17 3l3 18M12 4v3M12 10.500v3M12 17v3",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M18 6 6 18",
  ambulance: "M2.500 6h11v11h-11zM13.500 9.500h4l4 4V17h-8M8 8.500v5M5.500 11h5M6.500 20a1.800 1.800 0 1 0 0-3.600 1.800 1.800 0 0 0 0 3.600zM17.500 20a1.800 1.800 0 1 0 0-3.600 1.800 1.800 0 0 0 0 3.600z",
  bell: "M6 16V11a6 6 0 0 1 12 0v5l1.500 2h-15L6 16zM10 21h4",
  pin: "M12 21s7-6 7-11.500a7 7 0 0 0-14 0C5 15 12 21 12 21zM12 12a2.500 2.500 0 1 0 0-5 2.500 2.500 0 0 0 0 5z",
  water: "M3 9c2 0 2-1.500 4.500-1.500S10 9 12 9s2-1.500 4.500-1.500S19 9 21 9M3 15c2 0 2-1.500 4.500-1.500S10 15 12 15s2-1.500 4.500-1.500S19 15 21 15",
  block: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM5.700 5.700l12.600 12.600",
  people: "M9 11a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7zM2.500 20a6.500 6.500 0 0 1 13 0M16 4.500a3.500 3.500 0 0 1 0 6.500M18 14.500a6.500 6.500 0 0 1 3.500 5.500",
  arrow: "M7 17 17 7M9 7h8v8",
  check: "M5 12.500 10 17.500 19 7",
  phone: "M6 3h3.500l1.500 4.500-2 1.500a12 12 0 0 0 6 6l1.500-2 4.500 1.500V18a3 3 0 0 1-3 3A15 15 0 0 1 3 6a3 3 0 0 1 3-3z",
  sound: "M4 9.500v5h3.500L12 19V5L7.500 9.500H4zM15.500 9a4 4 0 0 1 0 6M18 6.500a8 8 0 0 1 0 11",
};
export function Icon({ name, size = 20 }: { name: keyof typeof P | string; size?: number }) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={P[name]} /></svg>
  );
}
