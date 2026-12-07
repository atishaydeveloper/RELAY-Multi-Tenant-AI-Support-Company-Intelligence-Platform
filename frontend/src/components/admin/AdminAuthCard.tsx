import { useState } from "react";
import { Building2, KeyRound, ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { adminLogin, adminRegister } from "@/lib/admin-api";
import { useCompany } from "@/lib/company-context";
import { DemoPreviewBanner } from "@/components/DemoPreviewBanner";

interface AdminAuthCardProps {
  onAuthenticated?: (companyId: string) => void;
}

export function AdminAuthCard({ onAuthenticated }: AdminAuthCardProps) {
  const { reloadCompanies, setActiveId } = useCompany();
  const [mode, setMode] = useState<"in" | "register">("in");
  const [registerKind, setRegisterKind] = useState<"new_company" | "existing_company">("new_company");

  const [companyId, setCompanyId] = useState("");
  const [companyName, setCompanyName] = useState("");
  const [domain, setDomain] = useState("");
  const [supportEmail, setSupportEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [inviteCode, setInviteCode] = useState("");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleCompanyNameChange = (value: string) => {
    setCompanyName(value);
    if (!companyId) {
      const slug = value
        .toLowerCase()
        .trim()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "");
      if (slug) {
        setCompanyId(slug);
        if (!domain) setDomain(`${slug}.com`);
        if (!supportEmail) setSupportEmail(`support@${slug}.com`);
      }
    }
  };

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const normalizedCompanyId = companyId.trim().toLowerCase();

    try {
      if (mode === "in") {
        const session = await adminLogin(normalizedCompanyId, email.trim(), password);
        await reloadCompanies();
        if (session.admin.company_id && session.admin.company_id !== "*") {
          setActiveId(session.admin.company_id);
        }
        onAuthenticated?.(session.admin.company_id);
      } else {
        const res = await adminRegister({
          companyId: normalizedCompanyId,
          email: email.trim(),
          password,
          fullName: fullName.trim() || undefined,
          companyName: registerKind === "new_company" ? companyName.trim() : undefined,
          domain: registerKind === "new_company" ? domain.trim() || undefined : undefined,
          supportEmail: registerKind === "new_company" ? supportEmail.trim() || undefined : undefined,
          inviteCode: registerKind === "existing_company" ? inviteCode.trim() : undefined,
        });
        await reloadCompanies();
        setActiveId(res.admin.company_id);
        onAuthenticated?.(res.admin.company_id);
      }
    } catch (err: any) {
      setError(err?.message || "Authentication failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex h-full items-center justify-center bg-paper p-6">
      <form onSubmit={submit} className="w-full max-w-md space-y-4 rounded-2xl border bg-card p-6 shadow-soft">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary/10 text-primary">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-xl font-semibold">
              {mode === "in" ? "Admin Console Sign In" : "Create Company Admin Account"}
            </h2>
            <p className="mt-1 text-xs text-muted-foreground">
              {mode === "in"
                ? "Sign in with the Company ID and admin credentials registered for your workspace. Customer accounts cannot access this portal."
                : "Register a brand-new company in Relay, or join an existing company using an admin invite code."}
            </p>
          </div>
        </div>
        <DemoPreviewBanner surface="admin" />

        {mode === "register" && (
          <div className="grid grid-cols-2 gap-2 rounded-xl bg-muted/60 p-1 text-xs">
            <button
              type="button"
              onClick={() => { setRegisterKind("new_company"); setError(null); }}
              className={`flex items-center justify-center gap-1.5 rounded-lg px-2.5 py-2 font-medium transition ${
                registerKind === "new_company"
                  ? "bg-card text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <Building2 className="h-3.5 w-3.5" />
              New Company
            </button>
            <button
              type="button"
              onClick={() => { setRegisterKind("existing_company"); setError(null); }}
              className={`flex items-center justify-center gap-1.5 rounded-lg px-2.5 py-2 font-medium transition ${
                registerKind === "existing_company"
                  ? "bg-card text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <KeyRound className="h-3.5 w-3.5" />
              Existing (Invite)
            </button>
          </div>
        )}

        {mode === "register" && registerKind === "new_company" && (
          <div className="space-y-3 rounded-xl border bg-muted/30 p-3.5">
            <div className="space-y-1">
              <Label htmlFor="admin-company-name">Company Name *</Label>
              <Input
                id="admin-company-name"
                required
                placeholder="e.g. Acme Outdoors"
                value={companyName}
                onChange={(e) => handleCompanyNameChange(e.target.value)}
              />
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <div className="space-y-1">
                <Label htmlFor="admin-domain">Website Domain</Label>
                <Input
                  id="admin-domain"
                  placeholder="acme.com"
                  value={domain}
                  onChange={(e) => setDomain(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label htmlFor="admin-support-email">Escalation Email</Label>
                <Input
                  id="admin-support-email"
                  type="email"
                  placeholder="support@acme.com"
                  value={supportEmail}
                  onChange={(e) => setSupportEmail(e.target.value)}
                />
              </div>
            </div>
          </div>
        )}

        <div className="space-y-1">
          <Label htmlFor="admin-company-id">Company ID *</Label>
          <Input
            id="admin-company-id"
            required
            placeholder={mode === "in" ? "e.g. acme (or crackers)" : "e.g. acme"}
            value={companyId}
            onChange={(e) => setCompanyId(e.target.value)}
            className="font-mono"
            autoComplete="organization"
          />
          <p className="text-[11px] text-muted-foreground">
            {mode === "in"
              ? "Your session is strictly isolated to this company ID."
              : "Lowercase identifier used to sign into your company admin workspace."}
          </p>
        </div>

        {mode === "register" && registerKind === "existing_company" && (
          <div className="space-y-1">
            <Label htmlFor="admin-invite-code">Admin Invite Code *</Label>
            <Input
              id="admin-invite-code"
              required
              placeholder="RLY-XXXX-XXXX-XXXX"
              value={inviteCode}
              onChange={(e) => setInviteCode(e.target.value)}
              className="font-mono"
            />
          </div>
        )}

        {mode === "register" && (
          <div className="space-y-1">
            <Label htmlFor="admin-full-name">Your Name</Label>
            <Input
              id="admin-full-name"
              placeholder="Alex Rivera"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              autoComplete="name"
            />
          </div>
        )}

        <div className="space-y-1">
          <Label htmlFor="admin-email">Admin Email *</Label>
          <Input
            id="admin-email"
            type="email"
            required
            placeholder="admin@company.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            autoComplete="email"
          />
        </div>

        <div className="space-y-1">
          <Label htmlFor="admin-password">Password *</Label>
          <Input
            id="admin-password"
            type="password"
            required
            minLength={8}
            placeholder={mode === "in" ? "Enter your admin password" : "Minimum 8 characters"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete={mode === "in" ? "current-password" : "new-password"}
          />
        </div>

        {error && (
          <p role="alert" className="rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            {error}
          </p>
        )}

        <Button type="submit" className="w-full" disabled={busy}>
          {busy
            ? "Verifying…"
            : mode === "in"
              ? "Sign in to Admin Console"
              : registerKind === "new_company"
                ? "Create Company & Admin Account"
                : "Create Invited Admin Account"}
        </Button>

        <button
          type="button"
          onClick={() => {
            setMode(mode === "in" ? "register" : "in");
            setError(null);
          }}
          className="w-full text-center text-xs text-primary hover:underline"
        >
          {mode === "in"
            ? "Setting up a company in Relay? Create an admin account"
            : "Already have a company admin account? Sign in"}
        </button>
      </form>
    </div>
  );
}
