import { ArrowRight, Eye } from "lucide-react";
import { isDemoPreview } from "@/lib/demo-mode";

interface DemoPreviewBannerProps {
  surface?: "customer" | "admin";
}

export function DemoPreviewBanner({ surface = "customer" }: DemoPreviewBannerProps) {
  if (!isDemoPreview()) return null;

  const detail =
    surface === "admin"
      ? "Hosted UI preview mode. Admin sign-in, PDF uploads, and live RelateDB queries run when connected to the FastAPI backend locally."
      : "Hosted UI preview mode. Browse hosted brands on the left, or run the FastAPI + Supabase backend locally for live AI chat.";

  return (
    <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3.5 text-left text-xs leading-relaxed text-foreground">
      <div className="flex items-center gap-1.5 font-mono text-[11px] font-medium uppercase tracking-wider text-amber-800 dark:text-amber-300">
        <Eye className="h-3.5 w-3.5 shrink-0" /> Public UI Preview
      </div>
      <p className="mt-1.5 text-muted-foreground">{detail}</p>
      <a
        href="/#platform-tour"
        className="mt-2 inline-flex items-center gap-1 font-medium text-primary underline-offset-4 hover:underline"
      >
        Explore interactive screenshots on Home <ArrowRight className="h-3 w-3" />
      </a>
    </div>
  );
}
