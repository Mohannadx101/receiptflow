export interface AppConfig {
  apiUrl: string;
  region: string;
  userPoolClientId: string;
}

let cached: AppConfig | null = null;

/** config.json is written at deploy time from the CloudFormation outputs. */
export async function loadConfig(): Promise<AppConfig> {
  if (cached) return cached;
  const res = await fetch("/config.json", { cache: "no-store" });
  if (!res.ok) throw new Error("config.json is missing. Run scripts/deploy_frontend.sh (or scripts/dev_config.sh).");
  cached = (await res.json()) as AppConfig;
  return cached;
}

export function config(): AppConfig {
  if (!cached) throw new Error("config not loaded");
  return cached;
}
