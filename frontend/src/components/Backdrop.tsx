/** Flat, decorative backdrop: a drifting grid, rising bars and a self-drawing trend line with travelling points. No data is implied. */
export function Backdrop() {
  const bars = [38, 56, 44, 70, 52, 84, 62, 96, 74, 110, 88, 126];
  const line = "M0 300 C 120 280 180 330 300 250 S 480 200 600 220 S 800 120 920 150 S 1120 60 1200 80";
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 -z-10 overflow-hidden">
      <svg className="absolute inset-0 h-full w-full"><defs><pattern id="lg-p" width="56" height="56" patternUnits="userSpaceOnUse"><path d="M56 0H0V56" fill="none" className="lg-gridline" /></pattern></defs><rect x="-56" y="-56" width="200%" height="200%" fill="url(#lg-p)" className="lg-grid" /></svg>
      <svg className="absolute inset-x-0 bottom-0 h-[55%] w-full" viewBox="0 0 1200 400" preserveAspectRatio="none">
        {bars.map((h, i) => <rect key={i} x={40 + i * 98} y={400 - h * 2.2} width="46" height={h * 2.2} rx="4" className="lg-bar" style={{ animationDelay: `${i * 260}ms`, transformOrigin: `${63 + i * 98}px 400px` }} />)}
        <path d={line} fill="none" className="lg-line" pathLength={1} />
        {[0, 1, 2].map((k) => <circle key={k} r="5" className="lg-dot" style={{ offsetPath: `path("${line}")`, animationDelay: `${k * 3}s` }} />)}
      </svg>
    </div>
  );
}
