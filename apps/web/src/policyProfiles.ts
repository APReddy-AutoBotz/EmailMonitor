import type { Policy } from './models'

export const syntheticPolicyProfiles = Object.freeze([
  Object.freeze({ id: 'html', label: 'Sample web pages' }),
  Object.freeze({ id: 'xml', label: 'Sample XML articles' }),
  Object.freeze({ id: 'html_browser', label: 'Sample web pages, also those that need a browser' }),
  Object.freeze({ id: 'pdf', label: 'Sample PDF files (no downloads)' }),
] as const)
export type SyntheticPolicyProfile = typeof syntheticPolicyProfiles[number]['id']
export const defaultSyntheticPolicyProfile: SyntheticPolicyProfile = 'html'

export function parseSyntheticPolicyProfile(value: unknown): SyntheticPolicyProfile {
  if (value === 'html' || value === 'xml' || value === 'html_browser' || value === 'pdf') return value
  throw new Error('Unknown synthetic policy profile')
}

// Closed proposals only: never merge a selected profile with current server permissions.
export function syntheticPolicy(profile: SyntheticPolicyProfile = defaultSyntheticPolicyProfile, now = Date.now()) {
  const selected = parseSyntheticPolicyProfile(profile)
  return Object.freeze({
    execution_mode: 'fixture', purpose: 'academic_contact_research',
    allowed_hosts: Object.freeze(['synthetic.publisher.example']),
    allowed_operations: Object.freeze(['search', selected === 'pdf' ? 'parse_fixture_pdf' : selected === 'xml' ? 'fetch_xml' : 'fetch_html', 'extract_contacts', 'retain_excerpt', 'export_contacts', ...(selected === 'html_browser' ? ['browser'] : [])]),
    permission_reference: 'synthetic-fixtures-only', credential_reference: null,
    allowed_regions: Object.freeze(['test-only']), robots_handling: 'fixture_no_network',
    limits: Object.freeze({ max_concurrent_requests: 1, min_request_interval_seconds: 5, max_articles_per_job: 500 }),
    retention: Object.freeze({ raw_hours: selected === 'xml' || selected === 'pdf' ? 0 : 24, excerpt_days: 30, contact_days: 90 }),
    export_contacts_allowed: true, valid_until: new Date(now + 86400000).toISOString(),
  })
}

export function pendingPolicyConfirmation(current: Policy): string {
  return `This approves the rules in version ${current.version}, revision ${current.row_version}. It is for sample data only and gives no right to read a real publisher. XML articles and pages that need a browser also need a server that is set up for them. Allowed steps: ${current.allowed_operations.join(', ')}. How long data is kept: ${JSON.stringify(current.retention)}. The approval ends at ${current.valid_until}.`
}
