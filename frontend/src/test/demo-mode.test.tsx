import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DemoPreviewBanner } from "@/components/DemoPreviewBanner";
import { isDemoPreview } from "@/lib/demo-mode";

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
});

describe("Demo Preview Mode", () => {
  it("stays completely disabled by default for local development", () => {
    expect(isDemoPreview()).toBe(false);
    const { container } = render(<DemoPreviewBanner surface="admin" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("renders the lightweight public preview notice only when VITE_DEMO_MODE=true", () => {
    vi.stubEnv("VITE_DEMO_MODE", "true");
    expect(isDemoPreview()).toBe(true);

    render(<DemoPreviewBanner surface="customer" />);
    expect(screen.getByText(/Public UI Preview/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Explore interactive screenshots on Home/i })).toHaveAttribute(
      "href",
      "/#platform-tour",
    );
  });
});
