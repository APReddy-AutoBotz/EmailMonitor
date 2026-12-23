/** Plain words for the status names and activity names that the server sends. */
const statuses: Record<string, string> = {
  // Searches and their articles
  awaiting_approval: 'waiting for approval', queued: 'waiting to start', pausing: 'stopping for now', cancelling: 'being cancelled',
  completed_partial: 'partly completed', pending: 'waiting', retry_wait: 'trying again soon', succeeded: 'read and saved',
  policy_blocked: 'not allowed by the source rules', access_blocked: 'the website did not let us in', unsupported: 'we cannot read this kind',
  // Contacts and files
  unmatched: 'no author found', suppressed: 'do not contact', eligible: 'yes', revoked: 'withdrawn',
  // Sources and publisher websites
  pending_review: 'waiting for a check', requested: 'waiting for approval',
  // Sample articles
  contacts_observed: 'found', full_text_unavailable: 'not read', excluded_by_filter: 'left out', active_recent: 'published recently', dormant: 'nothing recent',
}
export const statusLabel = (value: string): string => Object.hasOwn(statuses, value) ? statuses[value] : value.replaceAll('_', ' ')

const activities: Record<string, string> = {
  'job.queued': 'Search started', 'job.item_terminal': 'Article finished', 'job.discovery_progress': 'Looking for articles', 'job.finished': 'Search finished',
  'job.paused': 'Search paused', 'job.cancelled': 'Search cancelled', 'job.quota_exhausted': 'Search stopped at the monthly limit', 'job.retry_continuation_created': 'Failed articles tried again',
  'discovery.planned': 'Search planned', 'discovery.page_committed': 'Page of results saved', 'discovery.delivery.received': 'Results received',
  'extraction.observation_committed': 'Article read and saved', 'extraction.retained_reused': 'Article read earlier used again',
  'association.reviewed': 'Contact decided', 'association.context_target_viewed': 'Contact compared with another article', 'association.context_evidence_viewed': 'Text from another article looked at',
  'export.requested': 'Download file requested', 'export.ready': 'Download file ready', 'export.revoked': 'Download file withdrawn', 'export.expired': 'Download file expired',
  'privacy.suppressed': 'Person marked do not contact', 'privacy.withdrawn': 'Contact details withdrawn', 'suppression.added': 'Address marked do not contact',
  'lifecycle.fenced': 'Deletion started', 'lifecycle.purged': 'Deletion finished', 'retention.updated': 'Time to keep data changed',
  'membership.created': 'Person added', 'membership.updated': 'Person’s role changed', 'owner.transferred': 'Owner changed',
  'organization.profile_updated': 'Organization details changed', 'organization.configuration_updated': 'Limits and look changed',
  'support.context_approved': 'Support access approved', 'support.context_used': 'Support access used', 'support.context_revoked': 'Support access ended',
  'publisher_host.requested': 'Publisher website asked for', 'publisher_host.approved': 'Publisher website approved', 'publisher_host.revoked': 'Publisher website approval withdrawn',
  'journal.created': 'Journal added', 'journal.archived': 'Journal archived',
  'saved_search.created': 'Search saved', 'saved_search.scheduled': 'Repeat of a saved search changed', 'saved_search.archived': 'Saved search archived', 'saved_search.run': 'Saved search run',
  'schedule.changed': 'Schedule changed', 'schedule.ran': 'Scheduled work run',
  'template.created': 'Email text created', 'template.versioned': 'Email text changed', 'template.archived': 'Email text archived',
  'mailbox.created': 'Mailbox added', 'mailbox.checked': 'Mailbox tested', 'mailbox.disabled': 'Mailbox switched off', 'mailbox.secret_stored': 'Mailbox password saved',
  'mailbox.oauth_started': 'Mailbox sign-in started', 'mailbox.oauth_returned': 'Mailbox sign-in returned', 'mailbox.oauth_connected': 'Mailbox connected', 'oauth_client.changed': 'Mailbox sign-in settings changed',
  'member_name.changed': 'Name of a person changed',
  'recontact_rule.changed': 'Days before writing again changed',
  'sending_profile.changed': 'Sender details changed', 'seed_address.added': 'Test address added', 'seed_address.removed': 'Test address removed',
  'campaign.created': 'Mailing created', 'campaign.approved': 'Mailing approved', 'campaign.sent': 'Email sent', 'campaign.send_failed': 'Email could not be sent', 'campaign.skipped_unavailable': 'Email not sent, contact no longer available',
  'inbox.checked': 'Replies fetched', 'inbox.unsubscribe_applied': 'Person unsubscribed', 'attention.opened': 'Reply waiting for a person',
  'reply.decided': 'Reply sorted', 'reply.acknowledged': 'Thank-you email sent', 'reply.acknowledgement_failed': 'Thank-you email could not be sent', 'reply.acknowledgement_skipped': 'Thank-you email not sent', 'reply.sender_suppressed': 'Sender marked do not contact',
  'acknowledgement_rule.changed': 'Thank-you rule changed', 'decision_settings.changed': 'Reply sorting settings changed', 'digest.settings_changed': 'Daily summary settings changed', 'digest.sent': 'Daily summary sent',
}
/** An activity without a plain name still shows what the server recorded. */
export const activityLabel = (action: string): string => Object.hasOwn(activities, action) ? activities[action] : action.replaceAll('.', ': ').replaceAll('_', ' ')
