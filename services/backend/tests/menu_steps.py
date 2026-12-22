"""Read the screen journeys as they were written before the screens were redesigned.

The redesign (document 114) changed how a journey opens a page and the words on the
screens, and nothing else: `open_screen(page, "Jobs")` replaced
`activate(page, <the "Jobs" button>)`, and the wording below replaced the old wording.
Turning both back lets the frozen journeys keep their original hashes, so any other
change to a step still fails.
"""

# ruff: noqa: E501
import ast

NEW_EMPTY_HOME = "No searches yet. Start one to find your first authors."
# (old, new) phrases inside the texts that the journeys look for.
WORDING = (
    ("Recorded job elapsed time", "How long it took"),
    ("Queue-to-terminal elapsed seconds", "Seconds from start to end"),
    ("Article outcomes", "Articles read"),
    (" article outcomes", " articles read"),
    ("Create and validate plan", "Check this search"),
    ("Launch extraction", "Start search"),
    ("Open draft job", "Open this draft"),
    ("Server source plan", "Search check"),
    ("Keyword + source", "Topic"),
    ("Search-results or article URL", "Link to an article or a results page"),
    ("Request retained observation reuse", "Use results we already have"),
    ("Reuse freshness cutoff UTC", "Only results read after (UTC)"),
    ("Fresh since (UTC)", "Only results read after (UTC)"),
    ("Recent authorized jobs", "Latest searches"),
    ("Back to recent jobs", "Back to all searches"),
    ("Cancel job", "Stop search"),
    ("cancel job", "stop search"),
    ("Retry failed work as continuation", "Try the failed articles again"),
    ("Contacts for this job", "Contacts from this search"),
    ("Review queue for this job", "Contacts to check from this search"),
    ("Review queue for this article", "Contacts to check for this article"),
    ("Validate saved draft plan", "Check this saved search"),
    ("Launch this saved draft", "Start this saved search"),
    ("Export this selection", "Download these contacts"),
    ("View accepted results for this selection", "See confirmed contacts for these choices"),
    ("Retained source", "Found in"),
    ("Search loaded scope", "Search contacts"),
    ("Association state", "Contact status"),
    (
        "Job UUID (blank selects authorized matching jobs)",
        "Search ID (leave empty for all searches)",
    ),
    ("Job UUID (optional)", "Search ID (optional)"),
    ("Article item UUID (optional; requires job)", "Article ID (optional, needs a search ID)"),
    ("Paper DOI (optional; across authorized jobs)", "Article DOI (optional)"),
    ("Current-authorized observed contacts", "Authors and addresses"),
    ("Evidence and review", "Check the proof"),
    ("Close evidence", "Close proof"),
    ("Refresh association and evidence", "Reload this contact"),
    ("Save review", "Save decision"),
    ("Actual retained citation", "What the article says"),
    ("No contacts match these server filters.", "No contacts match these choices."),
    ("Preview eligible export counts", "Count contacts for this file"),
    ("Current export preview", "What the file will hold"),
    ("Create asynchronous export", "Create file"),
    ("Include separate article-outcome dataset", "Also list every article that was read"),
    (
        "Explicitly include unresolved observations, labeled as unaccepted",
        "Also include unconfirmed addresses, marked as not confirmed",
    ),
    ("Next article outcome page", "Next page of articles"),
    ("Previous article outcome page", "Previous page of articles"),
    ("Inspect article observation", "See reading details"),
    ("Close article observation", "Close reading details"),
    ("Refresh article observation", "Reload reading details"),
    ("Current-authorized article outcomes", "Articles in this search"),
    ("Actual article outcomes and failures", "Work steps"),
    ("Article-outcome candidate presence", "Articles to show"),
    (
        "Server plan checked. Review it before launching.",
        "Search checked. Look at the result, then start it.",
    ),
    (
        "Allow authored local PDF fixtures (no downloads)",
        "Read the built-in sample PDFs (nothing is downloaded)",
    ),
    ("Applying server search…", "Searching…"),
    ("Retained partial results stay available", "The contacts found so far stay available"),
    (
        "Private export queued. Wait for actual worker completion.",
        "We are making your file. It appears below; press Refresh if it is not ready yet.",
    ),
    ("Existing source evidence remains", "The text from the article is kept"),
    ("Allow synthetic tooltip-only browser work", "Open sample pages that need a browser"),
    ("Enumeration unknown", "We do not know yet how many there are"),
    ("This predicate does not filter Contacts.", "(this does not change the contacts)"),
    ("Review action", "Your decision"),
    ("Current eligible preview", "What the file will hold"),
    (
        "No jobs yet. Create a bounded extraction plan.",
        "No searches yet. Start one to find your first authors.",
    ),
    ("^Job [0-9a-f-]", "^Search [0-9a-f-]"),
    ("^Open job ", "^Open search "),
    ("separate article outcomes", "articles in the separate list"),
    ("^SourceSelect an existing source", "^SourceChoose a source"),
    ("Paper DOI: 10.9999", "Article DOI: 10.9999"),
    ("discovered article units terminal", "found articles are done"),
    ("Loading current article outcomes…", "Loading the articles…"),
    ("Inherited from job", "Yes, from search"),
    ("No retained observation batch", "Nothing kept"),
    ("Article observation details", "Reading details"),
    ("Current article outcomes are unavailable", "We could not load the articles"),
    ("includes waiting and pauses", "Waiting and pauses are included"),
    ("not worker CPU time", "not what you are billed for"),
    ("Item: ", "Article ID: "),
    ("Normalized:", "Compared as:"),
    ("No exports in this organization.", "No files yet."),
    ("Synthetic policy profile", "What the sample source may read"),
    ("Request synthetic source review", "Ask for approval of the sample source"),
    ("Approve synthetic policy", "Approve the sample source"),
    ("approve synthetic policy", "approve the sample source"),
    ("all existing exports in this organization", "files made so far in this organization"),
    ("No physical purge was requested", "Nothing is erased from the server"),
    ("Physical purge", "erased from the server"),
    ("Suppression reason", "Reason for blocking"),
    ("Verified deletion receipt:", "Deletion recorded. Receipt:"),
    ("is fenced", "is blocked"),
    ("Job deletion", "Delete search"),
    (
        "A deletion request was submitted. Its outcome is unverified",
        "The request was sent, but we do not know yet whether it worked",
    ),
    ("Workspace label", "Label shown on every page"),
    ("Literal accent color", "Label colour (such as #c2410c)"),
    ("Review contact suppression", "Block this address"),
    ("Review job deletion", "Delete this search"),
    ("Current synthetic policy", "Rules for the sample source"),
    ("Fixture-probe quota has not been initialized.", "No connection tests yet."),
    ("Save synthetic configuration", "Save limits and look"),
    ("save synthetic configuration", "save limits and look"),
    (
        "Current owner authority is required to change configuration.",
        "Only an owner can change these settings.",
    ),
    ("Source management unavailable for this role.", "Your role cannot change sources."),
    (
        "Approval needed. No current source policy.",
        "Not approved yet. Someone must ask for approval first.",
    ),
    ("Observed usage metadata", "Work done so far"),
    ("Authorized audit metadata", "Who did what"),
    ("Current organization members", "People in this organization"),
    ("Synthetic allowances and branding", "Limits and look"),
    ("Deletion reason", "Reason for deleting"),
    ("Suppress observed contact", "Do not contact this person"),
    ("suppress observed contact", "do not contact this person"),
    ("Stage job deletion", "Delete search for good"),
    ("stage job deletion", "delete search for good"),
    ("source: synthetic-publisher", "Source: synthetic-publisher"),
    ("Accepted contacts", "Confirmed contacts."),
    ("Article observation quality", "How well the article was read"),
    ("article observation quality", "how well the article was read"),
    ("Retained parser outcome:", "Result of reading:"),
    ("does not resolve affiliation uncertainty", "does not change this"),
    (
        "Parser-specific reasons are not recorded for this route",
        "For this kind of article we do not note problems",
    ),
    ("reasons are not recorded for this route", "article we do not note problems"),
    (
        "Missing affiliations remain unobserved",
        "A missing university or institute means we did not find it",
    ),
    ("Loading current article quality", "Loading how well the article was read…"),
    ("Current article quality is unavailable", "We could not load how well the article was read."),
    ("Retained article metadata", "About the article"),
    ("Content digest:", "Fingerprint of the article:"),
    ("no inferred calendar date", "We do not guess a missing day or month."),
    (
        "Individual metadata citations were not recorded",
        "We did not save where each detail came from.",
    ),
    ("Inspect all retained metadata values and citations", "See where each detail comes from"),
    ("Recorded date type:", "Kind of date:"),
    ("Publication-date text", "Publication date"),
    ("Recorded review history", "Earlier decisions"),
    ("earliest 100 records", "first 100 decisions"),
    ("Recorded action: accept", "Decision: accept"),
    ("Expected association revision:", "made on version"),
    ("Reference IDs for temporary context", "IDs to compare this article with another"),
    ("Observation batch ID: ", "Article ID: "),
    ("evidence ID: ", "text ID: "),
    ("Temporary source context", "Compare with another article"),
    ("not attached or saved", "It is not saved"),
    ("Other observation batch ID", "ID of the other article"),
    ("Other observation evidence ID", "ID of the text in it"),
    ("View temporary context", "Show the text"),
    ("Source digest:", "Fingerprint of the article: "),
    ("does not establish the same person", "does not prove that it is the same person"),
    ("route pdf", "read as pdf"),
    ("Reused observation", "We read it earlier"),
    ("completed partial", "partly completed"),
    ("=== 'Exports')", "=== 'Downloads')"),
    ("querySelectorAll('h4')].some(", "querySelectorAll('h5')].some("),
    ("=== 'Job ' + scope.job", "=== 'Search ' + scope.job"),
)
# Short words are turned back only when they are the whole text.
WHOLE_WORDING = {
    "Search ": "Job ",
    "Open search ": "Open job ",
    "Article link": "URL",
    "Topic": "Keyword",
    "Clear": "Clear context",
}
_LONGEST_FIRST = sorted(WORDING, key=lambda pair: -len(pair[1]))


def old_wording(value: str) -> str:
    if value in WHOLE_WORDING:
        return WHOLE_WORDING[value]
    for old, new in _LONGEST_FIRST:
        value = value.replace(new, old)
    return value


class _BeforeRedesign(ast.NodeTransformer):
    def visit_Constant(self, node: ast.Constant) -> ast.Constant:
        if not isinstance(node.value, str) or old_wording(node.value) == node.value:
            return node
        return ast.copy_location(ast.Constant(old_wording(node.value)), node)

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        if ast.unparse(node) == "status_words(state)":
            before = ast.parse("state.replace('_', ' ')", mode="eval").body
            for child in ast.walk(before):
                ast.copy_location(child, node)
            return before
        if not (isinstance(node.func, ast.Name) and node.func.id == "open_screen"):
            return node
        page, screen = node.args
        assert not node.keywords and isinstance(screen, ast.Constant)
        template = "activate(page, page.get_by_role('button', name=NAME, exact=True))"
        call = ast.parse(template.replace("NAME", repr(screen.value)), mode="eval").body
        assert ast.unparse(page) == "page"
        for child in ast.walk(call):
            ast.copy_location(child, node)
        return call


def before_redesign[Node: ast.AST](tree: Node) -> Node:
    changed = _BeforeRedesign().visit(tree)
    assert isinstance(changed, type(tree))
    return changed
