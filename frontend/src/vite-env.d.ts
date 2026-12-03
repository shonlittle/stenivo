/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_STENIVO_TOKEN?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
