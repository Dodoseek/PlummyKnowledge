/// <reference types="vite/client" />

/** Injected at build time from the repository VERSION file (ADR-009). */
declare const __APP_VERSION__: string;

interface ImportMetaEnv {
  /**
   * Base URL of the PlummyKnowledge API. Public, build-time value — never put secrets in VITE_* variables:
   * they are embedded into the JavaScript bundle.
   */
  readonly VITE_API_BASE_URL?: string;
  /** `false` hides the author's link under the chat input. The repository link stays. */
  readonly VITE_SHOW_AUTHOR_LINK?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
