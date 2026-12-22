"""XML keyboard steps inside the installed HTTPS login and asset-verified guest."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from playwright.async_api import expect

if TYPE_CHECKING:
    from operator_ui_acceptance import (
        activate,
        focus,
        open_screen,
        select_index,
        type_text,
    )
else:
    from operator_ui_helpers import (
        activate,
        focus,
        open_screen,
        select_index,
        type_text,
    )


def evidence_destination(pdf: bool) -> str:
    """The fixed PDF fixture is accepted already; XML awaits explicit review."""
    return "Contacts" if pdf else "Review queue"


async def xml_journey(
    page: Any,
    channel: Any,
    setup: dict[str, Any],
    checkpoint: Callable[[str], None],
    login: Callable[[], Awaitable[None]],
    download_seen: asyncio.Event,
    export_checkpoint: Callable[[str, str | None], None],
    evidence_checkpoint: Callable[[str], None],
) -> str:
    pdf = setup.get("journey") == "installed-authored-pdf"
    direct = setup.get("direct_article_url")
    if type(direct) is not bool:
        raise ValueError("Fixed installed XML input required")
    if pdf and direct is not True:
        raise ValueError("Authored PDF requires the fixed direct input")
    addresses = (
        ("alex.chen@example.org",)
        if pdf
        else ("Second@example.org",)
        if direct
        else ("Second@example.org", "beta@example.org")
    )
    checkpoint("source_review")
    await open_screen(page, "Sources")
    profile = page.get_by_role("combobox", name="What the sample source may read", exact=True)
    await expect(profile).to_have_value("html")
    await select_index(page, profile, 3 if pdf else 1)
    await expect(profile).to_have_value("pdf" if pdf else "xml")
    await activate(
        page,
        page.get_by_role("button", name="Ask for approval of the sample source", exact=True),
    )
    await page.get_by_role("button", name="Approve the sample source", exact=True).wait_for()
    # Approval refers to the persisted proposal, not this now-changed selection.
    await select_index(page, profile, 0)
    await activate(page, page.get_by_role("button", name="Approve the sample source", exact=True))
    dialog = page.get_by_role("dialog")
    await expect(dialog).to_contain_text("parse_fixture_pdf" if pdf else "fetch_xml")
    await expect(dialog).to_contain_text('"raw_hours":0,"excerpt_days":30,"contact_days":90')
    await activate(
        page,
        page.get_by_role("button", name="Confirm approve the sample source", exact=True),
    )
    await dialog.wait_for(state="hidden")
    checkpoint("url_plan" if direct else "keyword_plan")
    await open_screen(page, "New extraction")
    if direct:
        await activate(page, page.get_by_role("button", name="Article link", exact=True))
        await type_text(
            page,
            page.get_by_label("Link to an article or a results page", exact=True),
            "https://synthetic.publisher.example/article-a.pdf"
            if pdf
            else "https://synthetic.publisher.example/provider-doi.xml",
        )
    else:
        await type_text(
            page,
            page.get_by_label("Topic", exact=True),
            "Controlled provider journey",
        )
    if pdf:
        toggle = page.get_by_role(
            "checkbox", name="Read the built-in sample PDFs (nothing is downloaded)", exact=True
        )
        await expect(toggle).not_to_be_checked()
        await focus(page, toggle)
        await page.keyboard.press("Space")
        await expect(toggle).to_be_checked()
    await activate(page, page.get_by_role("button", name="Check this search", exact=True))
    await page.get_by_role("region", name="Search check").wait_for()
    await activate(page, page.get_by_role("button", name="Start search", exact=True))
    job = (
        await page.get_by_role("heading", name=re.compile(r"^Search [0-9a-f-]{36}$")).inner_text()
    ).removeprefix("Search ")
    checkpoint("url_worker" if direct else "keyword_worker")
    await channel.request({"kind": "control", "action": "publish"})
    await page.goto(setup["api"], wait_until="domcontentloaded")
    await page.get_by_role("link", name="Sign in with configured identity", exact=True).wait_for()
    await login()
    await open_screen(page, "Jobs")
    await activate(page, page.get_by_role("button", name="Open search " + job, exact=True))
    # XML includes real protected admissions spaced five seconds apart and isolated parsing.
    async with asyncio.timeout(75):
        await page.get_by_text("completed", exact=True).wait_for(state="visible", timeout=75000)
    await channel.request({"kind": "control", "action": "wait_jobs"})
    checkpoint("evidence_review")
    evidence_checkpoint("contacts")
    await open_screen(page, evidence_destination(pdf))
    for address in addresses:
        row = page.get_by_role("row").filter(has_text=address)
        await expect(row).to_have_count(1)
        evidence_checkpoint("open")
        await activate(page, row.get_by_role("button", name="Check the proof", exact=True))
        evidence_checkpoint("citation")
        await page.get_by_role("heading", name="What the article says", exact=True).wait_for()
        quality = page.get_by_role("region", name="Article observation quality", exact=True)
        await expect(quality).to_contain_text("Retained parser outcome:")
        await expect(quality).to_contain_text("does not resolve affiliation uncertainty")
        await expect(quality).not_to_contain_text("reasons are not recorded for this route")
        metadata = page.get_by_role("region", name="Retained article metadata", exact=True)
        await expect(metadata).to_contain_text("Content digest:")
        if pdf:
            await expect(metadata).to_contain_text("route pdf")
            await expect(metadata).to_contain_text("no inferred calendar date")
        else:
            await expect(metadata).to_contain_text(
                "Individual metadata citations were not recorded"
            )
        if pdf:
            await expect(page.get_by_role("dialog")).to_contain_text("PDF page 2")
            await expect(page.get_by_role("dialog")).to_contain_text("full_cropbox_not_glyph_bbox")
            await expect(page.get_by_role("dialog")).to_contain_text("pdf_text")
        evidence_checkpoint("reason")
        await type_text(
            page,
            page.get_by_label("Reason", exact=True),
            "Installed authored PDF evidence review"
            if pdf
            else "Installed controlled XML evidence review",
        )
        evidence_checkpoint("save")
        await activate(page, page.get_by_role("button", name="Save decision", exact=True))
        evidence_checkpoint("closed")
        await page.get_by_role("dialog").wait_for(state="hidden")
    evidence_checkpoint("returned")
    await open_screen(page, "Contacts")
    for address in addresses:
        await expect(page.get_by_role("row").filter(has_text=address)).to_have_count(1)
    if direct:
        await expect(page.get_by_role("row").filter(has_text="beta@example.org")).to_have_count(0)
    checkpoint("export_preview")
    export_checkpoint("navigate", None)
    await open_screen(page, "Exports")
    for index, format_name in enumerate(("xlsx", "csv")):
        export_checkpoint("format", format_name)
        await select_index(page, page.get_by_label(re.compile(r"^Format")), index)
        export_checkpoint("preview_activate", format_name)
        await activate(
            page,
            page.get_by_role("button", name="Count contacts for this file", exact=True),
        )
        export_checkpoint("preview_wait", format_name)
        await page.get_by_role("region", name="What the file will hold").wait_for()
        export_checkpoint("create", format_name)
        await activate(
            page,
            page.get_by_role("button", name="Create file", exact=True),
        )
        row = page.get_by_role("row").filter(has_text=" · " + format_name)
        export_checkpoint("row_wait", format_name)
        await row.wait_for()
        export_checkpoint("ready_wait", format_name)
        async with asyncio.timeout(30):
            while not await row.get_by_role("button", name="Download", exact=True).is_enabled():
                await asyncio.sleep(0.4)
                export_checkpoint("refresh", format_name)
                await activate(
                    page,
                    page.get_by_role("button", name="Refresh current view", exact=True),
                )
                export_checkpoint("ready_wait", format_name)
        download_seen.clear()
        export_checkpoint("download_activate", format_name)
        await activate(page, row.get_by_role("button", name="Download", exact=True))
        export_checkpoint("download_wait", format_name)
        await asyncio.wait_for(download_seen.wait(), timeout=5)
    export_checkpoint("verify", None)
    await channel.request({"kind": "control", "action": "wait_exports"})
    if not isinstance(job, str):
        raise RuntimeError("Installed XML job identity missing")
    return job
