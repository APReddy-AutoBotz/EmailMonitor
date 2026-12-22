import { sessionRequest } from './client'

export type RuntimeProfile = {
  profile: 'authored-html-service-reference' | 'controlled-xml-service-reference'
  production_ready: false
  xml_available: boolean
  pdf_available: false
  dynamic_browser_available: false
  live_sources_available: false
}

// An informational installed profile is never source-policy or tenant authority.
// Unknown or inconsistent profiles must not turn into advertised capabilities.
export function validatedRuntimeProfile(value: unknown): RuntimeProfile | undefined {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return undefined
  const data = value as Record<string, unknown>
  if (!['authored-html-service-reference', 'controlled-xml-service-reference'].includes(String(data.profile))
    || data.xml_available !== (data.profile === 'controlled-xml-service-reference')
    || ['production_ready', 'pdf_available', 'dynamic_browser_available', 'live_sources_available'].some(key => data[key] !== false)) return undefined
  return { profile: data.profile as RuntimeProfile['profile'], xml_available: data.xml_available as boolean,
    production_ready: false, pdf_available: false, dynamic_browser_available: false, live_sources_available: false }
}

export async function optionalRuntimeProfile(signal: AbortSignal): Promise<RuntimeProfile | undefined> {
  try { return validatedRuntimeProfile(await sessionRequest<unknown>('/runtime-profile', signal)) }
  catch { return undefined } // Default fixture applications intentionally do not expose this endpoint.
}

export function RuntimeProfileNotice({ profile, preflight = false }: { profile?: RuntimeProfile; preflight?: boolean }) {
  if (!profile) return preflight ? <p role="note">We could not confirm what this version can read. You can still plan a search with the sample pages; the source is checked before anything starts.</p> : null
  return <section className="notice" aria-label={preflight ? 'Before you start' : 'What this version can read'}>
    <h4>{preflight ? 'Before you start' : 'What this version can read'}</h4>
    <p>{profile.xml_available
      ? 'Built-in sample pages, and sample XML articles once someone approves the sample XML source. That approval is separate: being able to read them does not mean you may.'
      : 'Built-in sample pages only. It cannot read XML articles, and approving an XML source does not change that.'}</p>
    <p>It cannot read live PDFs, pages that need a browser, or live websites. It is not ready for real work yet.</p>
    {preflight && <p>Nothing starts until the source is approved and the plan is checked. What you may review or download stays the same.</p>}
  </section>
}
