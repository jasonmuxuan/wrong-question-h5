import { lazy, Suspense } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { Layout } from './components/Layout';
import { ToastContainer } from './components/Toast';
import { CycleWorkspacePage } from './pages/CycleWorkspacePage';
import { H5CollectPage } from './pages/H5CollectPage';
import { BooksPage } from './pages/BooksPage';
import { HandoutComposePage } from './pages/HandoutComposePage';
import { SettingsPage } from './pages/SettingsPage';
import { StudentDetailPage } from './pages/StudentDetailPage';
import { StudentsPage } from './pages/StudentsPage';

// 星云画布只有这一页用到，单独分包
const NebulaPage = lazy(() => import('./pages/NebulaPage'));

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          {/* 免登录扫码 H5 采集独立页 */}
          <Route
            path="/h5/:token"
            element={
              <div className="min-h-screen bg-canvas p-3">
                <H5CollectPage />
              </div>
            }
          />

          {/* 工作台与 H5 自适应壳 */}
          <Route element={<Layout />}>
            <Route path="/" element={<CycleWorkspacePage />} />
            <Route path="/collect" element={<H5CollectPage />} />
            <Route path="/books" element={<BooksPage />} />
            <Route path="/students" element={<StudentsPage />} />
            <Route path="/students/:id" element={<StudentDetailPage />} />
            <Route path="/handouts" element={<HandoutComposePage />} />
            <Route path="/handouts/:id" element={<HandoutComposePage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route
              path="/nebula"
              element={
                <Suspense fallback={<div className="p-6 text-slate-300">正在打开知识星云…</div>}>
                  <NebulaPage />
                </Suspense>
              }
            />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
      <ToastContainer />
    </QueryClientProvider>
  );
}

export default App;
