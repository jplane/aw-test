interface Window {
  __APP_CONFIG__?: Partial<Record<
    'VITE_API_URL' | 'VITE_AUTH_MODE' | 'VITE_ENTRA_TENANT_ID' | 'VITE_ENTRA_SPA_CLIENT_ID' | 'VITE_ENTRA_API_SCOPE',
    string
  >>;
}
