import { Link } from "react-router-dom";
import { LayoutDashboard, Camera, Users, ShieldCheck, Flag } from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { SidebarShell, type SidebarNavItem } from "@/components/layout/Sidebar";
import { NotificationBell } from "@/components/layout/NotificationBell";
import type { Role } from "@/types";

/** Roles that receive campaign alerts (see backend services/notifications.py). */
const NOTIFIED_ROLES: string[] = ["aspirant", "campaign_manager", "admin"];

const SIDEBAR_NAV: (SidebarNavItem & { roles: Role[] | null })[] = [
  { to: "/dashboard", label: "Dashboard", icon: LayoutDashboard, roles: null, end: true },
  { to: "/agent", label: "Agent upload", icon: Camera, roles: ["agent"] },
  { to: "/campaign-manager", label: "Campaign manager", icon: Users, roles: ["campaign_manager", "admin"] },
  { to: "/admin", label: "Moderation", icon: ShieldCheck, roles: ["coordinator", "admin"] },
  { to: "/aspirant", label: "Aspirant overview", icon: Flag, roles: ["aspirant", "admin"] },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const { agent, logout } = useAuth();

  if (agent) {
    // effective_role — a pending account must not be shown management nav it
    // can't actually use (see ProtectedRoute).
    const navItems = SIDEBAR_NAV.filter(
      (item) => !item.roles || item.roles.some((r) => r === agent.effective_role),
    );
    return (
      <SidebarShell
        navItems={navItems}
        userName={agent.full_name}
        role={agent.awaiting_activation ? `${agent.role} · pending approval` : agent.role}
        onLogout={logout}
      >
        <div className="mx-auto max-w-6xl">
          {NOTIFIED_ROLES.includes(agent.effective_role) && (
            <div className="mb-2 flex justify-end">
              <NotificationBell />
            </div>
          )}
          {children}
        </div>
      </SidebarShell>
    );
  }

  // Logged out: a minimal top bar. Signing up as any role — agent or
  // campaign manager — happens on "/" via a role picker, not via separate
  // header links. Dashboard is public (see App.tsx), so it's the one link
  // shown here — deliberately no link to Agent upload: submitting a form
  // requires signing in regardless (UploadPage's own guard), and a visible
  // link would misrepresent it as a public-facing feature the way
  // Dashboard genuinely is.
  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-border">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-5 py-3">
          <Link to="/" className="font-display text-lg font-bold">
            Tally333
          </Link>
          <nav className="flex items-center gap-4 text-sm font-medium text-muted-foreground">
            <Link to="/dashboard" className="hover:text-foreground">
              Dashboard
            </Link>
            <Link to="/privacy" className="hover:text-foreground">
              Privacy
            </Link>
          </nav>
          <Link to="/login">
            <Button size="sm">Sign in</Button>
          </Link>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-5 py-8">{children}</main>
    </div>
  );
}
