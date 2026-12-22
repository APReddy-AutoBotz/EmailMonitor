import type { ObservationQuality } from './models'
import { useResource, uid, type Resource } from './ui'
import type { ApiScope } from './client'

const descriptions: Record<string, string> = {
  page_cap: 'The PDF page limit was reached. Later pages were not read.',
  encrypted: 'The PDF is encrypted; nothing could be read.',
  corrupt: 'The PDF is damaged and could not be read.',
  image_only_or_no_extractable_text: 'The PDF has no text we can read; it may be scanned pages. We did not try to read pictures.',
  unsupported_geometry: 'We cannot read this page layout.',
  unsupported_font_or_structure: 'We cannot read the fonts or structure of this PDF.',
  resource_limit: 'The PDF is too large or complex to read.',
  deadline: 'Reading the PDF took too long, so we stopped.',
  authors_truncated: 'The article has more authors than we keep. The authors after that limit, and their addresses, were not read.',

  unsupported_affiliation: 'We could not read some universities or institutes in this article, so some may be missing. We cannot say for which author.',
  unsupported_email: 'We could not read some of the email addresses.',
  unstructured_contact: 'Some contact text has no clear form, so we did not use it.',
  missing_full_text: 'We could not get the full article.',
  unsupported_structure: 'We cannot read the structure of this article.',
  missing_article_identity: 'We could not tell which article this is.',
  missing_authors: 'We found no author list that we can read.',
  unsupported_author: 'We could not read some of the authors.',
  ambiguous_reference: 'A link between an author and a note was not clear.',
}

export function ObservationQualityPanel({ resource, organization, batch }: { resource: Resource<ObservationQuality>; organization: string; batch: string }) {
  // Never present a previous quality response as current after refresh or failure.
  const data = resource.data
  const unavailable = resource.loading || resource.error || resource.stale || !data ||
    data.organization_id !== organization || data.batch_id !== batch ||
    data.view_version !== 'observation-quality-v1' || data.scope !== 'article' ||
    data.review_scope !== 'author_email_association'
  return <section aria-label="How well the article was read" className="notice">
    <h4>How well the article was read</h4>
    {unavailable ? <p role="status">{resource.loading ? 'Loading how well the article was read…' : 'We could not load how well the article was read. Do not assume that everything was read.'}</p> : <>
      <p>Result of reading: {data.observation_status.replaceAll('_', ' ')}. This is about the article, not about one author.</p>
      {data.reason_availability === 'recorded' ? <>
        {data.reasons.length > 0 ? <ul>{data.reasons.map((reason, index) => <li key={index}>{descriptions[reason] ?? 'There was a problem that this page cannot name.'}</li>)}</ul> : <p>No problems were noted. That does not prove that everything was found.</p>}
      </> : <p>For this kind of article we do not note problems.</p>}
    </>}
    <p>A missing university or institute means we did not find it, not that there is none. Your decision about the contact does not change this.</p>
  </section>
}

// The caller keys this hook-owning child by organization, batch and refresh revision.
// A refresh therefore cannot render the old success before useEffect clears it.
export function CurrentObservationQuality({ scope, batch }: { scope: ApiScope; batch: string }) {
  const resource = useResource<ObservationQuality>(scope, '/association-batches/' + uid(batch) + '/observation-quality')
  return <ObservationQualityPanel resource={scope.closed ? { loading: false } : resource} organization={scope.organization} batch={batch} />
}
