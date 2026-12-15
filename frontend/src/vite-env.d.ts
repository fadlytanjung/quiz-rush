/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Defaults to "/api/v1" — the dev proxy and the Cloud Run rewrite both keep it same-origin. */
  readonly VITE_API_BASE_URL?: string;
  readonly VITE_WS_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
