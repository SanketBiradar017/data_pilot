import { useEffect } from "react";
import { Navigate, Route, Routes, useNavigate } from "react-router-dom";
import Layout from "./components/Layout";
import { Loading } from "./components/ui";
import { useAuth } from "./lib/auth";
import { NEXT_KEY } from "./lib/shared";
import AdminPage from "./pages/AdminPage";
import Advanced from "./pages/Advanced";
import Billing from "./pages/Billing";
import Chat from "./pages/Chat";
import DatasetDetail from "./pages/DatasetDetail";
import SharedDashboard from "./pages/SharedDashboard";
import DatabaseDetail from "./pages/DatabaseDetail";
import Databases from "./pages/Databases";
import WhatIf from "./pages/WhatIf";
import Dashboards from "./pages/Dashboards";
import DashboardView from "./pages/DashboardView";
import Datasets from "./pages/Datasets";
import GeoRevenue from "./pages/GeoRevenue";
import History, { HistoryDetail } from "./pages/History";
import Landing from "./pages/Landing";
import Intelligence from "./pages/Intelligence";
import Login from "./pages/Login";
import Overview from "./pages/Overview";
import Reports from "./pages/Reports";
import SettingsPage from "./pages/SettingsPage";
import SqlEditor from "./pages/SqlEditor";
import VerifyEmail from "./pages/VerifyEmail";
import Workspace from "./pages/Workspace";

export default function App() {
  const { user, loading } = useAuth();
  const nav = useNavigate();
  useEffect(() => {   // back to a private share link after signing in
    if (!user) return;
    try { const n = sessionStorage.getItem(NEXT_KEY); if (n && n.startsWith("/s/")) { sessionStorage.removeItem(NEXT_KEY); nav(n, { replace: true }); } } catch { /* ignore */ }
  }, [user, nav]);
  if (loading) return <Loading />;
  if (!user) return (
    <Routes>
      <Route path="/" element={<Landing />} />
      <Route path="/login" element={<Login />} />
      <Route path="/verify" element={<VerifyEmail />} />
      <Route path="/s/:token" element={<SharedDashboard />} />
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  );
  return (
    <Routes>
      <Route path="/verify" element={<VerifyEmail />} />
      <Route path="/s/:token" element={<SharedDashboard />} />
      <Route element={<Layout />}>
        <Route index element={<Overview />} />
        <Route path="datasets" element={<Datasets />} />
        <Route path="datasets/:id" element={<DatasetDetail />} />
        <Route path="workspace" element={<Workspace />} />
        <Route path="advanced" element={<Advanced />} />
        <Route path="intelligence" element={<Intelligence />} />
        <Route path="what-if" element={<WhatIf />} />
        <Route path="databases" element={<Databases />} />
        <Route path="databases/:id" element={<DatabaseDetail />} />
        <Route path="dashboards" element={<Dashboards />} />
        <Route path="dashboards/:id" element={<DashboardView />} />
        <Route path="geo-revenue" element={<GeoRevenue />} />
        <Route path="chat" element={<Chat />} />
        <Route path="sql" element={<SqlEditor />} />
        <Route path="reports" element={<Reports />} />
        <Route path="history" element={<History />} />
        <Route path="history/:id" element={<HistoryDetail />} />
        <Route path="admin" element={user.role === "super_admin" ? <Navigate to="/admin/overview" replace /> : <Navigate to="/" replace />} />
        <Route path="admin/:section" element={user.role === "super_admin" ? <AdminPage /> : <Navigate to="/" replace />} />
        <Route path="billing" element={<Billing />} />
        <Route path="settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
