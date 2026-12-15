import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { BookOpen, Camera, FileSpreadsheet, Layers, Orbit, Settings, Users } from 'lucide-react';
import { MascotBot, NeonDividerChip } from './CartoonArt';
import { TelemetryBar } from './TelemetryBar';

const NAVS = [
  { to: '/', label: '周集切题', icon: Layers, accent: 'from-cyan-400 to-blue-500' },
  { to: '/collect', label: '三端H5', icon: Camera, accent: 'from-pink-400 to-violet-500' },
  { to: '/books', label: '教辅与试卷', icon: BookOpen, accent: 'from-emerald-400 to-teal-500' },
  { to: '/students', label: '学生名册', icon: Users, accent: 'from-sky-400 to-indigo-500' },
  { to: '/handouts', label: '搜题排版', icon: FileSpreadsheet, accent: 'from-amber-400 to-orange-500' },
  { to: '/settings', label: '引擎定时', icon: Settings, accent: 'from-violet-400 to-indigo-500' },
  { to: '/nebula', label: '知识星云', icon: Orbit, accent: 'from-rose-400 to-violet-500' },
];

export function Layout() {
  // 星云是满屏画布，不套内容宽度限制，也不显示算力条
  const immersive = /^\/nebula\/?$/.test(useLocation().pathname);
  return (
    <div className="min-h-screen flex flex-col md:flex-row">
      {/* 桌面端深空霓虹卡通侧边栏 */}
      <aside className="hidden md:flex md:w-64 md:flex-col bg-gradient-to-b from-[#0b1224] via-[#121e3b] to-[#1e1b4b] text-white border-r-2 border-cyan-400/25 p-4 shrink-0 relative overflow-hidden">
        {/* 背景柔和霓虹光斑 */}
        <div className="pointer-events-none absolute -top-12 -right-12 w-40 h-40 rounded-full bg-cyan-500/15 blur-2xl" />
        <div className="pointer-events-none absolute bottom-10 -left-10 w-36 h-36 rounded-full bg-violet-500/20 blur-2xl" />

        <div className="relative mb-6 rounded-3xl bg-white/5 border border-cyan-400/30 p-3.5 backdrop-blur-sm">
          <div className="flex items-center gap-3">
            <MascotBot mood="wizard" size={54} className="shrink-0 drop-shadow-[0_4px_10px_rgba(56,189,248,0.4)]" />
            <div className="min-w-0">
              <NeonDividerChip text="NEON EDU · AI" />
              <div className="text-base font-extrabold tracking-tight text-white mt-1.5 leading-snug">
                错题星航工作台
              </div>
              <div className="text-[11px] text-cyan-200/80">只切题 · 选错 · 举一反三</div>
            </div>
          </div>
        </div>

        <nav className="relative flex flex-col gap-1.5">
          {NAVS.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.to === '/'}
              className={({ isActive }) =>
                `group flex items-center gap-3 px-3.5 py-3 rounded-2xl text-sm font-bold transition-all ${
                  isActive
                    ? 'bg-gradient-to-r from-cyan-500/25 via-blue-500/25 to-violet-500/25 text-white border border-cyan-400/50 shadow-[0_0_18px_rgba(34,211,238,0.22)]'
                    : 'text-slate-300 hover:text-white hover:bg-white/10 border border-transparent'
                }`
              }
            >
              {({ isActive }) => (
                <>
                  <span
                    className={`w-8 h-8 rounded-xl flex items-center justify-center transition ${
                      isActive
                        ? `bg-gradient-to-br ${n.accent} text-white shadow-sm`
                        : 'bg-white/10 text-cyan-200 group-hover:bg-white/15'
                    }`}
                  >
                    <n.icon className="w-4 h-4" />
                  </span>
                  <span>{n.label}</span>
                  {isActive && <span className="ml-auto w-2 h-2 rounded-full bg-cyan-300 shadow-[0_0_8px_#67e8f9]" />}
                </>
              )}
            </NavLink>
          ))}
        </nav>

        <div className="mt-auto pt-4 relative">
          <div className="rounded-2xl bg-gradient-to-r from-cyan-500/10 to-violet-500/10 border border-white/10 p-3 text-[11px] text-cyan-100/80 leading-relaxed">
            <div className="font-bold text-cyan-300 mb-0.5">✨ 学习小贴士</div>
            每周五自动汇总错题，先诊断思维盲点，再配教辅变式题一举拿捏！
          </div>
        </div>
      </aside>

      {/* 主内容区 */}
      {immersive ? (
        <main className="flex-none md:flex-1 min-w-0 bg-[#070b1a] h-[100dvh] pb-20 md:pb-0 md:sticky md:top-0">
          <Outlet />
        </main>
      ) : (
        <main className="flex-1 min-w-0 pb-24 md:pb-8">
          <div className="max-w-6xl mx-auto p-3 sm:p-5">
            <TelemetryBar />
            <Outlet />
          </div>
        </main>
      )}

      {/* 手机端悬浮霓虹胶囊导航栏 */}
      <nav className="md:hidden fixed bottom-2 left-3 right-3 z-30 bg-[#0f172a]/95 backdrop-blur-md border-2 border-cyan-400/40 rounded-3xl shadow-neon-blue grid grid-cols-7 h-16 px-1.5">
        {NAVS.map((n) => (
          <NavLink
            key={n.to}
            to={n.to}
            end={n.to === '/'}
            className={({ isActive }) =>
              `flex flex-col items-center justify-center gap-0.5 text-[11px] font-bold rounded-2xl my-1 transition ${
                isActive ? 'text-cyan-300 bg-white/10' : 'text-slate-400'
              }`
            }
          >
            <n.icon className="w-5 h-5" />
            <span>{n.label}</span>
          </NavLink>
        ))}
      </nav>
    </div>
  );
}
