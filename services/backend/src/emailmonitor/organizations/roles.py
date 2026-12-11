from enum import StrEnum


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    DATA_STEWARD = "data_steward"
    OPERATOR = "operator"
    # Document 109: approves campaigns, runs the manager digest and reads usage.
    MANAGER = "manager"
    REVIEWER = "reviewer"
    VIEWER = "viewer"
    # Document 107 (S1): a tenant's own scheduler service principal. Provisioned by the
    # deployment only; never assignable to a person through the membership routes.
    SCHEDULER = "scheduler"


HUMAN_ROLES = frozenset(role for role in Role if role is not Role.SCHEDULER)


class Capability(StrEnum):
    EXPORT_RESULTS = "results.export"
    READ_ORGANIZATION = "organization.read"
    REVIEW_ASSOCIATIONS = "association.review"
    MANAGE_MEMBERS = "membership.manage"
    TRANSFER_OWNER = "owner.transfer"
    ACQUIRE_SOURCE = "source.acquire"
    MANAGE_SOURCE_POLICY = "source.policy.manage"
    MANAGE_LIFECYCLE = "organization.lifecycle"
    APPROVE_PUBLISHER_HOST = "publisher_host.approve"
    MANAGE_TEMPLATES = "template.manage"
    MANAGE_MAILBOXES = "mailbox.manage"
    RUN_CAMPAIGNS = "campaign.run"
    APPROVE_CAMPAIGNS = "campaign.approve"
    MANAGE_SEED_ADDRESSES = "seed_address.manage"
    CHECK_INBOX = "inbox.check"
    MANAGE_DECISIONS = "decision.manage"
    MANAGE_DIGEST = "digest.manage"
    READ_BILLING = "billing.read"
    MANAGE_SCHEDULES = "schedule.manage"
    SEND_DIGEST = "digest.send"
    RUN_SAVED_SEARCH = "saved_search.run"


ROLE_CAPABILITIES: dict[Role, frozenset[Capability]] = {
    role: frozenset({Capability.READ_ORGANIZATION}) for role in Role
}
ROLE_CAPABILITIES[Role.ADMIN] |= {Capability.MANAGE_MEMBERS}
ROLE_CAPABILITIES[Role.OWNER] |= {
    Capability.MANAGE_MEMBERS,
    Capability.TRANSFER_OWNER,
    Capability.MANAGE_LIFECYCLE,
    Capability.MANAGE_SOURCE_POLICY,
}

ROLE_CAPABILITIES[Role.DATA_STEWARD] |= {Capability.MANAGE_SOURCE_POLICY}

# WP-2.4: an owner or admin approves or revokes a publisher host for their tenant.
for permitted_role in (Role.OWNER, Role.ADMIN):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.APPROVE_PUBLISHER_HOST}

# WP-4.1: owner and admin connect journals' mailboxes and store their secrets.
for permitted_role in (Role.OWNER, Role.ADMIN):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.MANAGE_MAILBOXES}

# WP-4.3: owner, admin and operator prepare and dispatch campaigns; owner, admin and
# manager (document 109) approve them; only the owner keeps the seed list.
for permitted_role in (Role.OWNER, Role.ADMIN, Role.OPERATOR):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.RUN_CAMPAIGNS}
for permitted_role in (Role.OWNER, Role.ADMIN, Role.MANAGER):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.APPROVE_CAMPAIGNS}
ROLE_CAPABILITIES[Role.OWNER] |= {Capability.MANAGE_SEED_ADDRESSES}

# WP-5.1: owner, admin and operator read new mail into the store ("check now").
for permitted_role in (Role.OWNER, Role.ADMIN, Role.OPERATOR):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.CHECK_INBOX}

# WP-5.2: owner and admin choose the decision provider and acknowledge its notice.
for permitted_role in (Role.OWNER, Role.ADMIN):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.MANAGE_DECISIONS}

# WP-6.2: owner, admin and manager set up, preview and send the reply digest.
for permitted_role in (Role.OWNER, Role.ADMIN, Role.MANAGER):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.MANAGE_DIGEST}

# WP-7.2: owner, admin and manager read the monthly usage statement (hosted pricing basis).
for permitted_role in (Role.OWNER, Role.ADMIN, Role.MANAGER):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.READ_BILLING}

# WP-4.2: owner, admin and operator write message templates; every member reads them.
for permitted_role in (Role.OWNER, Role.ADMIN, Role.OPERATOR):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.MANAGE_TEMPLATES}

for permitted_role in (Role.OWNER, Role.ADMIN, Role.DATA_STEWARD, Role.OPERATOR):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.ACQUIRE_SOURCE}

for permitted_role in (Role.OWNER, Role.ADMIN, Role.DATA_STEWARD, Role.REVIEWER):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.REVIEW_ASSOCIATIONS}

LIFECYCLE_TRANSITIONS: dict[str, frozenset[str]] = {
    "provisioning": frozenset({"active", "offboarding"}),
    "active": frozenset({"suspended", "offboarding"}),
    "suspended": frozenset({"active", "offboarding"}),
    "offboarding": frozenset({"deleted"}),
    "deleted": frozenset(),
}

for permitted_role in (Role.OWNER, Role.ADMIN, Role.DATA_STEWARD):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.EXPORT_RESULTS}

# Document 107: owner and admin turn schedules on and off. The scheduler role holds
# exactly the inbox capability (check, decide, acknowledge) and sending the manager
# digest an owner or admin switched on (WP-6.2), and creating a saved search's draft job
# when its schedule is due (WP-3.2), and nothing else: it cannot read through
# the routes, manage anything, approve or send campaigns (S2), or export.
for permitted_role in (Role.OWNER, Role.ADMIN):
    ROLE_CAPABILITIES[permitted_role] |= {Capability.MANAGE_SCHEDULES}
ROLE_CAPABILITIES[Role.SCHEDULER] = frozenset(
    {Capability.CHECK_INBOX, Capability.SEND_DIGEST, Capability.RUN_SAVED_SEARCH}
)
