export function MascotBot({
  mood = 'happy',
  size = 56,
  className = '',
}: {
  mood?: 'happy' | 'scanning' | 'wizard';
  size?: number;
  className?: string;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 80 80"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
    >
      <defs>
        <linearGradient id="neonHead" x1="12" y1="18" x2="68" y2="70" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#38bdf8" />
          <stop offset="55%" stopColor="#6366f1" />
          <stop offset="100%" stopColor="#a855f7" />
        </linearGradient>
        <linearGradient id="visor" x1="20" y1="32" x2="60" y2="52" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#0f172a" />
          <stop offset="100%" stopColor="#1e1b4b" />
        </linearGradient>
      </defs>

      {/* 天线/博士帽装饰 */}
      {mood === 'wizard' ? (
        <g>
          <path d="M40 7L64 17L40 26L16 17L40 7Z" fill="#facc15" stroke="#131d36" strokeWidth="2.5" strokeLinejoin="round" />
          <path d="M60 19V29" stroke="#f59e0b" strokeWidth="2.5" strokeLinecap="round" />
          <circle cx="60" cy="31" r="2.8" fill="#fb7185" stroke="#131d36" strokeWidth="1.5" />
        </g>
      ) : (
        <g>
          <path d="M40 20V11" stroke="#131d36" strokeWidth="3" strokeLinecap="round" />
          <circle cx="40" cy="8.5" r="4.5" fill="#22d3ee" stroke="#131d36" strokeWidth="2" />
          <circle cx="40" cy="8.5" r="7" stroke="#22d3ee" strokeOpacity="0.45" strokeWidth="1.5" />
        </g>
      )}

      {/* 耳朵 */}
      <rect x="6" y="36" width="9" height="18" rx="4.5" fill="#22d3ee" stroke="#131d36" strokeWidth="2.5" />
      <rect x="65" y="36" width="9" height="18" rx="4.5" fill="#f472b6" stroke="#131d36" strokeWidth="2.5" />

      {/* 圆润卡通头部 */}
      <rect x="13" y="21" width="54" height="46" rx="18" fill="url(#neonHead)" stroke="#131d36" strokeWidth="3" />
      {/* 高光 */}
      <path d="M22 27H37" stroke="#ffffff" strokeOpacity="0.55" strokeWidth="3" strokeLinecap="round" />

      {/* 护目镜面罩 */}
      <rect x="20" y="32" width="40" height="23" rx="11" fill="url(#visor)" stroke="#38bdf8" strokeWidth="2" />

      {/* 眼睛表情 */}
      {mood === 'scanning' ? (
        <g>
          <line x1="25" y1="43" x2="55" y2="43" stroke="#22d3ee" strokeWidth="3" strokeLinecap="round" />
          <circle cx="32" cy="43" r="3" fill="#67e8f9" />
          <circle cx="48" cy="43" r="3" fill="#67e8f9" />
        </g>
      ) : (
        <g>
          <circle cx="31.5" cy="42.5" r="4.2" fill="#22d3ee" />
          <circle cx="48.5" cy="42.5" r="4.2" fill="#22d3ee" />
          <circle cx="32.8" cy="41.2" r="1.4" fill="#ffffff" />
          <circle cx="49.8" cy="41.2" r="1.4" fill="#ffffff" />
          <path d="M36 49C38.5 51.5 41.5 51.5 44 49" stroke="#f472b6" strokeWidth="2.3" strokeLinecap="round" />
        </g>
      )}

      {/* 腮红 */}
      <circle cx="24" cy="48" r="2.5" fill="#fb7185" fillOpacity="0.65" />
      <circle cx="56" cy="48" r="2.5" fill="#fb7185" fillOpacity="0.65" />

      {/* 胸前霓虹小星星 */}
      <path
        d="M40 60L42 64L46 64.5L43 67.2L43.8 71L40 69L36.2 71L37 67.2L34 64.5L38 64L40 60Z"
        fill="#fde047"
        stroke="#131d36"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function NeonDividerChip({ text }: { text: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-[11px] font-extrabold tracking-wide bg-gradient-to-r from-cyan-400/20 via-blue-500/20 to-violet-500/20 text-cyan-200 border border-cyan-400/40">
      <span className="w-2 h-2 rounded-full bg-cyan-400 animate-pulse" />
      {text}
    </span>
  );
}
