import type { ApiScope } from './client'
import { uid, useResource, type Resource } from './ui'

type Field = 'title' | 'journal' | 'publication_date' | 'doi'
export type ArticleMetadata = {
  view_version: 'article-metadata-v1'; organization_id: string; batch_id: string
  source_url: string; content_digest: string; parser_version: string
  observation_route: 'html' | 'browser_dom' | 'pdf' | 'article_xml' | 'jats_xml'
  preferred_metadata: Record<Field, string | null>
  facts: { field: Field; value: string; date_type: 'published' | 'unspecified'; evidence: { locator: string; excerpt: string; kind?: string; page?: number; region_precision?: string } }[]
  date_precisions?: { fact_index: number; precision: 'year' | 'month' | 'day' | 'unrecognized' }[]
  fact_availability: 'recorded' | 'not_recorded'; multiple_value_fields: Field[]
  date_interpretation: 'retained_text_and_recorded_type_only'
}
type ArticleMetadataPrecision = { view_version: 'article-metadata-precision-v1'; metadata: ArticleMetadata; date_precisions: NonNullable<ArticleMetadata['date_precisions']> }
const fields: Field[] = ['title', 'journal', 'publication_date', 'doi']
const labels: Record<Field, string> = { title: 'Title', journal: 'Journal', publication_date: 'Publication date', doi: 'DOI' }
const object = (value: unknown): Record<string, unknown> | undefined => value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : undefined
function validMetadata(value: unknown): value is ArticleMetadata {
  const data = object(value), preferred = object(data?.preferred_metadata)
  if (!data || !preferred || !fields.every(field => preferred[field] === null || typeof preferred[field] === 'string')
    || typeof data.source_url !== 'string' || typeof data.content_digest !== 'string' || typeof data.parser_version !== 'string'
    || typeof data.observation_route !== 'string' || !['html', 'browser_dom', 'pdf', 'article_xml', 'jats_xml'].includes(data.observation_route)
    || typeof data.fact_availability !== 'string' || !['recorded', 'not_recorded'].includes(data.fact_availability)
    || !Array.isArray(data.multiple_value_fields) || !data.multiple_value_fields.every(field => fields.includes(field))
    || !Array.isArray(data.facts) || data.facts.length > 100) return false
  return data.facts.every(value => {
    const fact = object(value), evidence = object(fact?.evidence)
    return !!fact && !!evidence && fields.includes(fact.field as Field) && typeof fact.value === 'string'
      && (fact.date_type === 'published' || fact.date_type === 'unspecified')
      && typeof evidence.locator === 'string' && typeof evidence.excerpt === 'string'
      && (evidence.page === undefined || evidence.page === null || (Number.isSafeInteger(evidence.page) && Number(evidence.page) > 0))
      && (evidence.region_precision === undefined || evidence.region_precision === null || typeof evidence.region_precision === 'string')
  })
}
function datePrecision(items: ArticleMetadata['date_precisions'], index: number): string {
  if (!Array.isArray(items)) return 'unavailable'
  const matched = items.filter(item => item && item.fact_index === index)
  if (matched.length !== 1 || !['year', 'month', 'day', 'unrecognized'].includes(matched[0].precision)) return 'unavailable'
  return matched[0].precision
}

export function ArticleMetadataPanel({ resource, organization, batch }: { resource: Resource<ArticleMetadata>; organization: string; batch: string }) {
  const data = resource.data
  const unavailable = resource.loading || resource.error || resource.stale || !validMetadata(data) || data.organization_id !== organization || data.batch_id !== batch || data.view_version !== 'article-metadata-v1' || data.date_interpretation !== 'retained_text_and_recorded_type_only'
  return <section aria-label="About the article">
    <h4>About the article</h4>
    {unavailable ? <p role="status">{resource.loading ? 'Loading the article details…' : 'We could not load the article details. Reload this contact.'}</p> : <>
      <dl>{fields.map(field => <div key={field}><dt>{labels[field]}</dt><dd>{data.preferred_metadata[field] ?? (data.fact_availability === 'not_recorded' ? 'Not saved' : 'Not found')}{data.multiple_value_fields.includes(field) && <span> · More than one found, see below.</span>}</dd></div>)}</dl>
      <p>The date is shown as the article writes it. We do not guess a missing day or month. The kind of date is how we read it, not something the article confirms.</p>
      <p>Source: {data.source_url} · read as {data.observation_route.replaceAll('_', ' ')} · reader {data.parser_version}</p>
      {data.fact_availability === 'not_recorded' ? <p>We did not save where each detail came from.</p> : data.facts.length === 0 ? <p>No details are kept for this article.</p> : <details><summary>See where each detail comes from</summary>
        <ol>{data.facts.map((fact, index) => <li key={index}><strong>{labels[fact.field]}:</strong> {fact.value}{fact.field === 'publication_date' && <><p>Kind of date: {fact.date_type === 'published' ? 'published' : 'not said'}</p><p>How exact the date is: {datePrecision(data.date_precisions, index)}.</p></>}
          <blockquote>{fact.evidence.excerpt || 'The text is no longer kept'}</blockquote><p>{fact.evidence.locator}{typeof fact.evidence.page === 'number' && ` · PDF page ${fact.evidence.page}`}{fact.evidence.region_precision && ` · ${fact.evidence.region_precision.replaceAll('_', ' ')}`}</p></li>)}</ol>
      </details>}
      <p>Fingerprint of the article: {data.content_digest}. Your decision about the contact does not change these details.</p>
    </>}
  </section>
}
export function CurrentArticleMetadata({ scope, batch }: { scope: ApiScope; batch: string }) {
  const resource = useResource<ArticleMetadataPrecision>(scope, '/association-batches/' + uid(batch) + '/article-metadata/precision')
  const data = resource.data?.view_version === 'article-metadata-precision-v1' ? { ...resource.data.metadata, date_precisions: resource.data.date_precisions } : undefined
  return <ArticleMetadataPanel resource={scope.closed ? { loading: false } : { ...resource, data }} organization={scope.organization} batch={batch} />
}
