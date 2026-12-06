import { createFileRoute, Link, Outlet } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { BookOpen, Building2, LayoutDashboard, LogOut, MessagesSquare, ScrollText, ExternalLink, Settings, ShieldAlert, Store } from "lucide-react";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { useCompany } from "@/lib/company-context";
import { clearAdminSession, useAdminSession } from "@/lib/admin-auth";
import { adminLogout, fetchAdminMe, type AdminAccessInfo } from "@/lib/admin-api";
import { AdminAuthCard } from "@/components/admin/AdminAuthCard";

export const Route = createFileRoute("/admin")({
  head: () => ({
    meta: [
      { title: "Admin console — Relay" },
      { name: "description", content: "Manage conversations, knowledge base, prompts and company settings." },
      { property: "og:title", content: "Relay admin console" },
      { property: "og:description", content: "Manage conversations, knowledge base, prompts and company settings." },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary" },
    ],
  }),
  component: AdminLayout,
});

import { BrainCircuit } from "lucide-react";

const nav = [
  { to: "/admin", label: "Overview", icon: LayoutDashboard, exact: true },
  { to: "/admin/companies", label: "Companies", icon: Store },
  { to: "/admin/conversations", label: "Conversations", icon: MessagesSquare },
  { to: "/admin/knowledge", label: "Knowledge base", icon: BookOpen },
  { to: "/admin/prompts", label: "Agent prompts", icon: ScrollText },
  { to: "/admin/intelligence", label: "Intelligence", icon: BrainCircuit },
  { to: "/admin/company", label: "Settings", icon: Settings },
] as const;

function AdminLayout() {
  const { session, ready } = useAdminSession();
  const { companies, active, setActiveId, reloadCompanies } = useCompany();
  const [adminAccess, setAdminAccess] = useState<AdminAccessInfo | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(false);

  useEffect(() => {
    if (!session?.token) {
      setAdminAccess(null);
      return;
    }
    let ignore = false;
    setCheckingAuth(true);
    void fetchAdminMe()
      .then(async (info) => {
        if (ignore) return;
        setAdminAccess(info);
        await reloadCompanies();
        if (!info.is_superadmin && info.allowed_companies.length > 0) {
          setActiveId(info.allowed_companies[0]!);
        }
      })
      .catch(() => {
        if (!ignore) {
          // Invalid, expired, or non-admin token — clear isolated admin session
          clearAdminSession();
          setAdminAccess(null);
        }
      })
      .finally(() => {
        if (!ignore) setCheckingAuth(false);
      });
    return () => {
      ignore = true;
    };
  }, [session?.token, session?.admin.id, session?.admin.company_id]);

  if (!ready || checkingAuth) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper text-sm text-muted-foreground">
        Verifying admin session…
      </div>
    );
  }

  if (!session) {
    return (
      <div className="flex min-h-screen flex-col bg-paper">
        <header className="flex items-center justify-between border-b bg-card px-6 py-4">
          <Link to="/" className="font-display text-xl font-semibold">Relay<span className="text-accent">.</span> Admin</Link>
          <Link to="/" className="text-sm text-muted-foreground hover:text-foreground">← Back to home</Link>
        </header>
        <div className="flex-1">
          <AdminAuthCard />
        </div>
      </div>
    );
  }

  if (adminAccess && !adminAccess.is_admin) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper p-6">
        <div className="w-full max-w-md rounded-2xl border bg-card p-6 text-center shadow-soft">
          <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-full bg-destructive/10 text-destructive">
            <ShieldAlert className="h-5 w-5" />
          </div>
          <h2 className="text-xl font-semibold">Admin access required</h2>
          <p className="mt-2 text-sm text-muted-foreground">
            Signed in as <span className="font-mono text-foreground">{session.admin.email}</span>, which does not have administrator permissions for this workspace.
          </p>
          <div className="mt-5 flex justify-center gap-2">
            <Button variant="outline" asChild><Link to="/">Go home</Link></Button>
            <Button onClick={() => adminLogout()}>Sign out</Button>
          </div>
        </div>
      </div>
    );
  }

  if (!adminAccess) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper text-sm text-muted-foreground">
        Loading admin workspace…
      </div>
    );
  }

  const awaitingCompanyScopeSync =
    !adminAccess.is_superadmin &&
    adminAccess.allowed_companies.length > 0 &&
    !adminAccess.allowed_companies.includes(active.id);

  if (awaitingCompanyScopeSync) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-paper text-sm text-muted-foreground">
        Loading {adminAccess.allowed_companies[0]} workspace…
      </div>
    );
  }

  const visibleCompanies = !adminAccess.is_superadmin
    ? companies.filter((c) => adminAccess.allowed_companies.includes(c.id))
    : companies;

  const visibleNav = adminAccess.is_superadmin
    ? nav
    : nav.filter((n) => n.to !== "/admin/companies");

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 flex h-screen w-60 shrink-0 flex-col bg-sidebar p-4 text-sidebar-foreground">
        <Link to="/" className="px-2 font-display text-xl font-semibold">Relay<span className="text-sidebar-primary">.</span></Link>
        <div className="mt-6">
          <div className="mb-2 flex items-center justify-between px-2">
            <p className="eyebrow !text-sidebar-foreground/50">Workspace</p>
            {adminAccess.is_superadmin && (
              <Link to="/admin/companies" className="text-[11px] text-sidebar-primary hover:underline">
                Portal →
              </Link>
            )}
          </div>
          {adminAccess.is_superadmin ? (
            <Select value={active.id} onValueChange={setActiveId}>
              <SelectTrigger className="border-sidebar-border bg-sidebar-accent text-sidebar-accent-foreground"><SelectValue /></SelectTrigger>
              <SelectContent>
                {visibleCompanies.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}
              </SelectContent>
            </Select>
          ) : (
            <div className="rounded-lg border border-sidebar-border bg-sidebar-accent px-3 py-2 text-sidebar-accent-foreground">
              <div className="flex items-center gap-2">
                <Building2 className="h-3.5 w-3.5 shrink-0 text-sidebar-primary" />
                <span className="truncate text-sm font-medium">{active.name}</span>
              </div>
              <p className="mt-0.5 truncate font-mono text-[11px] opacity-65">ID: {active.id}</p>
            </div>
          )}
        </div>
        <nav className="mt-6 flex flex-1 flex-col gap-1">
          {visibleNav.map((n) => (
            <Link key={n.to} to={n.to} activeOptions={{ exact: "exact" in n }}
              className="flex items-center gap-3 rounded-lg px-3 py-2 text-sm opacity-75 transition hover:bg-sidebar-accent hover:opacity-100 data-[status=active]:bg-sidebar-accent data-[status=active]:opacity-100 data-[status=active]:text-sidebar-primary">
              <n.icon className="h-4 w-4" /> {n.label}
            </Link>
          ))}
        </nav>
        <div className="mb-2 truncate px-3 text-[11px] opacity-60" title={adminAccess.email ?? undefined}>
          {adminAccess.email}
        </div>
        <Link to="/support" search={{ company: active.id }} className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm opacity-70 hover:opacity-100">
          <ExternalLink className="h-4 w-4" /> Open customer chat
        </Link>
        <button
          type="button"
          onClick={() => adminLogout()}
          className="mt-1 flex items-center gap-2 rounded-lg px-3 py-2 text-left text-sm opacity-70 hover:opacity-100"
        >
          <LogOut className="h-4 w-4" /> Sign out
        </button>
      </aside>
      <main className="min-w-0 flex-1 p-8 lg:p-10"><Outlet /></main>
    </div>
  );
}
