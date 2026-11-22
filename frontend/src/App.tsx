import { NavLink, Routes, Route } from "react-router-dom";
import DashboardPage from "./pages/DashboardPage.tsx";
import InventoryPage from "./pages/InventoryPage.tsx";
import ProcurementPage from "./pages/ProcurementPage.tsx";
import ShipmentsPage from "./pages/ShipmentsPage.tsx";
import RoutesPage from "./pages/RoutesPage.tsx";
import AgentsPage from "./pages/AgentsPage.tsx";
import TrendsPage from "./pages/TrendsPage.tsx";

interface NavItem {
  to: string;
  label: string;
  end?: boolean;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/", label: "Dashboard", end: true },
  { to: "/inventory", label: "Inventory" },
  { to: "/procurement", label: "Procurement" },
  { to: "/shipments", label: "Shipments" },
  { to: "/routes", label: "Routes" },
  { to: "/trends", label: "Trends" },
  { to: "/agents", label: "Workflow" },
];

export default function App() {
  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">◆</span>
          <div>
            <div className="brand-title">Supply Chain</div>
            <div className="brand-subtitle">Agent Workflow</div>
          </div>
        </div>
        <nav className="topnav">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => "nav-link" + (isActive ? " active" : "")}
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
      </header>
      <main className="content">
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/inventory" element={<InventoryPage />} />
          <Route path="/procurement" element={<ProcurementPage />} />
          <Route path="/shipments" element={<ShipmentsPage />} />
          <Route path="/routes" element={<RoutesPage />} />
          <Route path="/trends" element={<TrendsPage />} />
          <Route path="/agents" element={<AgentsPage />} />
        </Routes>
      </main>
    </div>
  );
}
