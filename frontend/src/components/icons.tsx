import type { SVGProps } from 'react'

type P = SVGProps<SVGSVGElement>
const base = (p: P) => ({
  width: 16, height: 16, viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor', strokeWidth: 1.75,
  strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const, 'aria-hidden': true, ...p,
})

export const CheckIcon = (p: P) => <svg {...base(p)}><path d="M3 8.5l3.2 3L13 4.5" /></svg>
export const CrossIcon = (p: P) => <svg {...base(p)}><path d="M4 4l8 8M12 4l-8 8" /></svg>
export const SkipIcon = (p: P) => <svg {...base(p)}><path d="M3 8h7M8 4.5L11.5 8 8 11.5M13 3.5v9" /></svg>
export const AlertIcon = (p: P) => <svg {...base(p)}><path d="M8 2.2l6 10.6H2L8 2.2zM8 6.5v3M8 11.3v.01" /></svg>
export const ClockIcon = (p: P) => <svg {...base(p)}><circle cx="8" cy="8" r="5.8" /><path d="M8 4.8V8l2.2 1.4" /></svg>
export const DotIcon = (p: P) => <svg {...base(p)}><circle cx="8" cy="8" r="3" fill="currentColor" stroke="none" /></svg>
export const HalfIcon = (p: P) => <svg {...base(p)}><circle cx="8" cy="8" r="5.5" /><path d="M8 2.5a5.5 5.5 0 010 11z" fill="currentColor" stroke="none" /></svg>
export const SunIcon = (p: P) => <svg {...base(p)}><circle cx="8" cy="8" r="2.8" /><path d="M8 1.5v1.4M8 13.1v1.4M1.5 8h1.4M13.1 8h1.4M3.4 3.4l1 1M11.6 11.6l1 1M12.6 3.4l-1 1M4.4 11.6l-1 1" /></svg>
export const MoonIcon = (p: P) => <svg {...base(p)}><path d="M13.2 9.6A5.6 5.6 0 016.4 2.8a5.6 5.6 0 106.8 6.8z" /></svg>
export const CopyIcon = (p: P) => <svg {...base(p)}><rect x="5.5" y="5.5" width="8" height="8" rx="1.5" /><path d="M10.5 5.5V3.8a1.3 1.3 0 00-1.3-1.3H3.8a1.3 1.3 0 00-1.3 1.3v5.4a1.3 1.3 0 001.3 1.3h1.7" /></svg>
export const StopIcon = (p: P) => <svg {...base(p)}><rect x="3.5" y="3.5" width="9" height="9" rx="1.5" fill="currentColor" stroke="none" /></svg>
export const SendIcon = (p: P) => <svg {...base(p)}><path d="M2.5 8h10M8.5 3.5L13 8l-4.5 4.5" /></svg>
export const ArrowIcon = (p: P) => <svg {...base(p)}><path d="M2.5 8h11M9.5 4l4 4-4 4" /></svg>
export const TrashIcon = (p: P) => <svg {...base(p)}><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5" /></svg>
export const BoltIcon = (p: P) => <svg {...base(p)}><path d="M9 1.8L3.5 9H8l-1 5.2L12.5 7H8l1-5.2z" /></svg>
