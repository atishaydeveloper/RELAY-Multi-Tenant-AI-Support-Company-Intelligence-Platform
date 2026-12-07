export function isDemoPreview(): boolean {
  const raw = import.meta.env?.VITE_DEMO_MODE;
  return typeof raw === "string" && raw.trim().toLowerCase() === "true";
}
