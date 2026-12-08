const configuredApiUrl = import.meta.env.VITE_API_BASE_URL?.trim() ?? "";

// Default to empty string so browser requests use relative paths (e.g. /api/classify)
// through the Vite dev proxy rather than calling http://127.0.0.1:8000 directly.
export const API_BASE_URL = configuredApiUrl.replace(/\/+$/, "");
