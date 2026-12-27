// Only dev.ps1 web opts into the single-user browser build. Native Lite and
// regular web builds keep their existing authentication flow.
export const portable = import.meta.env?.VITE_WEKNORA_PORTABLE === '1'

export function isPortableAccountSection(section: string) {
  return portable && ['userprofile', 'tenant', 'members'].includes(section)
}
