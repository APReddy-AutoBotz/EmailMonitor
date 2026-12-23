"""Keyboard-only actual built UI, same approved isolated browser, owned ASGI RPC."""

import asyncio
import base64
import errno
import hashlib
import json
import os
import re
import socket
import sys
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import parse_qs, urlsplit

from browser_acceptance import sandbox_status
from operator_capture import capture as capture_fixed_crop
from operator_ui_protocol import (
    ERRORS,
    EVIDENCE_PHASES,
    OUTCOME_PHASES,
    STAGES,
    UI_REQUEST_CAP,
    AuthoredOutcomeReplayReadiness,
    BrowserExceptionClass,
    BrowserFailureTrace,
    BrowserSourceFunction,
    ContactSuppressionPhase,
    EvidenceFocusTrace,
    FocusExhaustion,
    HandoffTrace,
    JobDeletionDialogState,
    JobDeletionPhase,
    JobDeletionReceiptState,
    KeyboardAttemptTrace,
    ObservationTrace,
    OutcomeReplayReadiness,
    ReplayRequest,
    asset_manifest,
    cgroup_memory,
    cgroup_pids,
    export_assertion_line,
    failure_reason,
    route_failure_reason,
    route_headers_reason,
    validate_journey,
)
from playwright.async_api import (
    Error,
    JSHandle,
    Locator,
    Page,
    Request,
    Route,
    async_playwright,
    expect,
)
from playwright.async_api import (
    TimeoutError as PlaywrightTimeoutError,
)

ORIGIN = "https://app.example.test"


def browser_exception_class(error: BaseException) -> BrowserExceptionClass:
    """Classify only known types; never serialize exception values or messages."""
    if isinstance(error, PlaywrightTimeoutError):
        return "playwright_timeout"
    if isinstance(error, Error):
        return "playwright_error"
    if isinstance(error, TimeoutError):
        return "python_timeout"
    if isinstance(error, AssertionError):
        return "assertion"
    if isinstance(error, ValueError):
        return "value_error"
    if isinstance(error, RuntimeError):
        return "python_runtime"
    return "other"


def browser_source(error: BaseException) -> tuple[BrowserSourceFunction, int | None]:
    """Return the deepest owned source coordinate, never a path or source text."""
    own_literal = Path(__file__)
    own_file = own_literal.resolve()
    owned_files = {
        "/app/operator_ui_acceptance.py",
        "/app/operator_ui_helpers.py",
        str(own_literal),
        str(own_file),
    }
    # The source checkout has a separate installed entrypoint. In the image it
    # is copied to the exact /app/operator_ui_acceptance.py path above.
    if own_file.name == "operator_ui_acceptance.py" and own_file.parent.name == "isolation":
        owned_files.add(str(own_literal.with_name("installed_operator_browser.py")))
        owned_files.add(str(own_file.with_name("installed_operator_browser.py")))
    functions = {
        "main",
        "focus",
        "activate",
        "select_index",
        "deletion_open_job",
        "deletion_open_confirmation",
        "deletion_receipt_checks",
        "request",
        "route_request",
    }
    source: BrowserSourceFunction = "other"
    line: int | None = None
    frame = error.__traceback__
    for _ in range(256):
        if frame is None:
            break
        code = frame.tb_frame.f_code
        if code.co_filename in owned_files and 1 <= frame.tb_lineno <= 10000:
            source = cast(
                BrowserSourceFunction, code.co_name if code.co_name in functions else "other"
            )
            line = frame.tb_lineno
        frame = frame.tb_next
    return source, line


def browser_flag(value: object | None, method: str) -> bool | None:
    """Read an already-owned synchronous state flag; never start another operation."""
    try:
        result = getattr(value, method)()
        return result if type(result) is bool else None
    except Exception:
        return None


class BrowserFailureCapture:
    def __init__(self, receiver: asyncio.Task[Any], channel: "Channel") -> None:
        self.receiver = receiver
        self.channel = channel
        self.browser: object | None = None
        self.page: object | None = None
        self.page_crashed = False
        self.original: Exception | None = None
        self.snapshot: BrowserFailureTrace | None = None

    def crashed(self, _page: object) -> None:
        self.page_crashed = True

    def record(self, error: Exception) -> None:
        source, line = browser_source(error)
        cause = error.__cause__
        if cause is None and not error.__suppress_context__:
            cause = error.__context__
        self.snapshot = BrowserFailureTrace(
            exception=browser_exception_class(error),
            cause=browser_exception_class(cause) if cause is not None else "none",
            source_function=source,
            source_line=line,
            browser_connected=browser_flag(self.browser, "is_connected"),
            page_closed=browser_flag(self.page, "is_closed"),
            receiver_done=self.receiver.done(),
            admitted=self.channel.admitted,
            request_limit_refused=self.channel.request_limit_refused,
            cleanup_replaced=False,
            page_crashed=self.page_crashed,
            **cgroup_memory(),
            pids_limit_hits=cgroup_pids().get("pids_limit_hits"),
        )
        self.original = error

    def result(self, error: Exception) -> BrowserFailureTrace | None:
        if self.snapshot is None or self.original is None:
            return None
        return self.snapshot.model_copy(update={"cleanup_replaced": error is not self.original})


@asynccontextmanager
async def capture_browser_failure(capture: BrowserFailureCapture) -> AsyncIterator[None]:
    """Capture before the owning Playwright context exits; never change its failure."""
    try:
        yield
    except Exception as error:
        try:
            capture.record(error)
        except Exception:
            pass
        raise


# Passive, value-free observations of one owned keyboard attempt. No focus calls,
# event cancellation, DOM writes, retries, timer changes or payload collection.
KEYBOARD_ATTEMPT_OBSERVER = """node => {
    let target = node;
    const region = node.closest('section[aria-label="Articles read"]');
    const heading = region?.querySelector('h4');
    const trace = {tabs: 0, truncated: false, events: []};
    const record = kind => {
        if (trace.events.length === 32) { trace.truncated = true; return; }
        trace.events.push({kind, tab: trace.tabs, target_connected: target.isConnected});
    };
    const key = event => {
        if (event.key === 'Tab') trace.tabs = Math.min(100, trace.tabs + 1);
    };
    const focus = event => { if (event.target === heading) record('heading_focus'); };
    let detached = false;
    const changed = () => {
        if (!target.isConnected && !detached) { record('target_detached'); detached = true; }
        const replacement = region?.querySelector(
            ':scope > div:last-child > .actions > button:last-child');
        if (replacement && replacement !== target) {
            target = replacement; detached = false; record('target_replaced');
        }
    };
    const observer = new MutationObserver(changed);
    observer.observe(region, {childList: true, subtree: true});
    document.addEventListener('keydown', key, true);
    document.addEventListener('focusin', focus, true);
    record('start');
    return {finish: () => {
        changed(); record('finish'); observer.disconnect();
        document.removeEventListener('keydown', key, true);
        document.removeEventListener('focusin', focus, true);
        return trace;
    }};
}"""


HANDOFF_OBSERVER = """(() => {
    const trace = {key_events: 0, click_events: 0, trusted_click: false,
        disabled_on_enter: null, focused_on_enter: null, last_enter_target: 'none',
        error_count: 0, error_kind: 'none'};
    window.__emHandoffTrace = trace;
    const target = node => node?.tagName === 'BUTTON'
        && node.textContent === 'See confirmed contacts for these choices';
    document.addEventListener('keydown', event => {
        if (event.key !== 'Enter') return;
        trace.last_enter_target = target(event.target) ? 'handoff' : 'other';
        if (target(event.target)) {
            trace.key_events = Math.min(2, trace.key_events + 1);
            trace.disabled_on_enter = event.target.disabled;
            trace.focused_on_enter = event.target === document.activeElement;
        }
    }, true);
    document.addEventListener('click', event => {
        if (target(event.target)) {
            trace.click_events = Math.min(2, trace.click_events + 1);
            trace.trusted_click = event.isTrusted;
        }
    }, true);
    const error = value => {
        trace.error_count = Math.min(2, trace.error_count + 1);
        trace.error_kind = value?.name === 'TypeError' ? 'type'
            : value?.name === 'ReferenceError' ? 'reference' : 'other';
    };
    window.addEventListener('error', event => error(event.error));
    window.addEventListener('unhandledrejection', event => error(event.reason));
})()"""


async def handoff_snapshot(page: Page) -> HandoffTrace | Literal["unavailable"]:
    try:
        value = await asyncio.wait_for(
            page.evaluate("""() => {
            const trace = window.__emHandoffTrace;
            const screen = document.querySelector('h3')?.textContent;
            const label = Array.from(document.querySelectorAll('label')).find(
                node => node.firstChild?.textContent === 'Contact status');
            const value = label?.querySelector('select')?.value;
            return {...trace, screen: screen === 'Contacts' ? 'contacts'
                : screen === 'Review queue' ? 'review' : 'other',
                association: value === undefined ? 'missing'
                : ['accepted','needs_review','unmatched','rejected'].includes(value)
                    ? value : 'other'};
        }"""),
            timeout=0.1,
        )
        return HandoffTrace.model_validate(value)
    except Exception:
        return "unavailable"


handoff_trace: HandoffTrace | Literal["unavailable"] | None = None


async def assert_accepted_handoff(page: Page) -> None:
    global handoff_trace
    handoff_trace = None
    try:
        # The wrapping label also contains the select's option text.
        await expect(page.get_by_label(re.compile(r"^Contact status"))).to_have_value("accepted")
    except AssertionError:
        # Capture while Playwright is still live; never replace the original failure.
        handoff_trace = await handoff_snapshot(page)
        raise


focus_exhaustion: FocusExhaustion | Literal["unavailable"] | None = None
HEADERS = {
    "content-type",
    "cookie",
    "origin",
    "x-csrf-token",
    "x-emailmonitor-ui",
    "idempotency-key",
    "last-event-id",
    "accept",
}


RPC_DEADLINE = 10.0
# The whole container has 512 MiB. The journey keeps one page and one driver alive for
# minutes, so each phase first collects unused page memory (a leak would remain) and the
# driver's own heap is capped. Neither changes a container limit or a browser argument.
# The container also has a limit of 128 tasks, and a browser with several renderers comes
# close to it. A refused thread can end the browser, so the driver keeps one helper thread
# in each pool instead of four (5 tasks instead of 11).
DRIVER_NODE_OPTIONS = "--max-old-space-size=96 --max-semi-space-size=2 --v8-pool-size=1"
DRIVER_THREAD_POOL = "1"
# While a replay is held, the page loads the outcomes (up to two relayed requests)
# and is tabbed by keyboard. If this expires, the replay is never delivered and the
# page can never re-render. Stay below the web client's own 30 s stream abort.
REPLAY_HOLD_DEADLINE = 25.0


# One owned thread reads every host frame. asyncio.to_thread may start another thread for
# any read, because a pool worker counts as idle only shortly after its result is
# delivered. At the container's task limit that start is refused, the reader ends and no
# later reply reaches the page.
HOST_READER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="host-reader")


async def read_host_line() -> bytes:
    return await asyncio.get_running_loop().run_in_executor(
        HOST_READER, sys.stdin.buffer.readline, 65537
    )


class Channel:
    def __init__(self) -> None:
        self.identifier = 0
        self.pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.retired: set[int] = set()
        self.writer = asyncio.Lock()
        self.capacity = asyncio.Semaphore(8)
        self.waiting = 0
        self.admitted = 0
        self.request_limit_refused = False
        self.reader_stopped = False

    async def read(self) -> None:
        try:
            await self.read_replies()
        except Exception:
            # Without a reader no reply can arrive: say so instead of timing out.
            self.reader_stopped = True
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError("UI reply reader stopped"))
            raise

    async def read_replies(self) -> None:
        while True:
            raw = await read_host_line()
            if not raw.endswith(b"\n") or len(raw) > 65536:
                raise RuntimeError("Bounded UI reply missing")
            message = json.loads(raw)
            identifier = message.get("identifier")
            if type(identifier) is not int or message.get("kind") != "reply":
                raise RuntimeError("Unexpected UI reply grammar")
            future = self.pending.pop(identifier, None)
            if future is None:
                if identifier in self.retired:
                    continue
                raise RuntimeError("Unknown UI reply identifier")
            if not future.done():
                future.set_result(message)

    async def request(self, message: dict[str, object]) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + RPC_DEADLINE
        queued = self.admitted >= 8
        if self.identifier >= UI_REQUEST_CAP:
            self.request_limit_refused = True
            raise RuntimeError("UI diagnostic request cap exceeded")
        if self.admitted >= 16:
            raise RuntimeError("UI diagnostic admission cap exceeded")
        self.admitted += 1
        if queued:
            self.waiting += 1
        acquired = False
        identifier = None
        try:
            try:
                await asyncio.wait_for(self.capacity.acquire(), timeout=RPC_DEADLINE)
            except TimeoutError as error:
                try:
                    error._em_relay_wait = "capacity"  # type: ignore[attr-defined]
                except Exception:
                    pass
                raise
            acquired = True
            if queued:
                self.waiting -= 1
                queued = False
            if self.identifier >= UI_REQUEST_CAP:
                self.request_limit_refused = True
                raise RuntimeError("UI diagnostic request cap exceeded")
            if self.reader_stopped:
                raise RuntimeError("UI reply reader stopped")
            self.identifier += 1
            identifier = self.identifier
            future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            message["identifier"] = identifier
            raw = json.dumps(message)
            if len(raw.encode()) > 32768:
                raise RuntimeError("UI diagnostic request too large")
            self.pending[identifier] = future
            async with self.writer:
                print(raw, flush=True)
            try:
                return await asyncio.wait_for(
                    future, timeout=max(0, deadline - asyncio.get_running_loop().time())
                )
            except TimeoutError as error:
                try:
                    error._em_relay_wait = "reply"  # type: ignore[attr-defined]
                except Exception:
                    pass
                raise
        finally:
            if identifier is not None:
                self.pending.pop(identifier, None)
                self.retired.add(identifier)
            if queued:
                self.waiting -= 1
            self.admitted -= 1
            if acquired:
                self.capacity.release()


async def api_headers(incoming: Request, failure: Callable[[str, str], None]) -> dict[str, str]:
    """Keep actual sensitive-header retrieval; report only fixed failure metadata."""
    try:
        return {
            key: value for key, value in (await incoming.all_headers()).items() if key in HEADERS
        }
    except (Error, RuntimeError) as error:
        failure(
            "Error" if isinstance(error, Error) else "RuntimeError",
            route_headers_reason(incoming.failure, error),
        )
        raise


# Every successful `act` in the web app ends with `refresh()`, which bumps the
# revision of every `useResource`. While the organization detail is refetched
# the workspace heading is replaced by "Loading current organization data…",
# so the page is still re-rendering when the region a step waits for appears.
# A capture taken then is refused (session, geometry, mutation or focus check).
# Wait, bounded, for the workspace to settle; the capture checks are unchanged
# and still decide. Only a Boolean leaves the page; nothing is focused or moved.
CAPTURE_SETTLE_QUIET_MS = 500
CAPTURE_SETTLE_TIMEOUT_MS = 10000
CAPTURE_SETTLE_HOST_MARGIN_S = 5
CAPTURE_SETTLED = """async ([quietMs, timeoutMs]) => {
  const now = () => performance.now();
  const deadline = now() + timeoutMs;
  let last = now();
  const observer = new MutationObserver(() => { last = now(); });
  observer.observe(document.documentElement, {
    subtree:true, childList:true, characterData:true, attributes:true
  });
  try {
    while (now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 50));
      const main = document.querySelector('main#main.workspace');
      const loading = Array.from(document.querySelectorAll('[role="status"]')).some(
        e => e.textContent.startsWith('Loading current organization data')
      );
      const ready = !!main && main.getAttribute('aria-busy') !== 'true' && !loading &&
        document.querySelectorAll('.workspace-heading h2').length === 1;
      if (ready && now() - last >= quietMs) return true;
    }
    return false;
  } finally { observer.disconnect(); }
}"""


async def settle_for_capture(page: Page) -> bool:
    """Bounded wait for a quiet, loaded workspace; never decides capture validity."""
    try:
        async with asyncio.timeout(CAPTURE_SETTLE_TIMEOUT_MS / 1000 + CAPTURE_SETTLE_HOST_MARGIN_S):
            settled = await page.evaluate(
                CAPTURE_SETTLED, [CAPTURE_SETTLE_QUIET_MS, CAPTURE_SETTLE_TIMEOUT_MS]
            )
    except TimeoutError:
        return False
    return settled is True


async def capture_business(page: Page, name: str) -> None:
    # An unsettled page is not an error here: the fixed capture checks refuse it.
    await settle_for_capture(page)
    await capture_fixed_crop(page, name)


async def focus(page: Page, target: Locator) -> None:
    """Find controls using real Tab navigation; never mutate DOM form values."""
    global focus_exhaustion
    focus_exhaustion = None
    await target.wait_for(state="visible", timeout=10000)
    await expect(target).to_be_enabled(timeout=10000)
    for _ in range(100):
        if await target.evaluate("node => node === document.activeElement"):
            return
        await page.keyboard.press("Tab")
    # Observe only after failure; even a target reached on Tab 100 still fails.
    # Never emit DOM text, values, identifiers, URLs or arbitrary error messages.
    try:
        focus_exhaustion = FocusExhaustion.model_validate(
            await asyncio.wait_for(
                target.evaluate("""node => {
                const active = document.activeElement;
                const heading = document.querySelector('section[aria-label="Articles read"] h4');
                const controls = ['BUTTON', 'TEXTAREA', 'SELECT', 'INPUT'];
                const kind = element => controls.includes(element?.tagName)
                    ? element.tagName.toLowerCase() : 'other';
                const targetDialog = node.closest('dialog[open]');
                return {
                    target_focused: node === active,
                    document_focused: document.hasFocus(),
                    modal_open: document.querySelector('dialog[open]') !== null,
                    active_kind: active === null ? 'none' : active === node ? 'target'
                        : active === document.body ? 'body'
                        : active === heading ? 'outcomes_heading' : 'other',
                    target_kind: kind(node), active_control: kind(active),
                    target_disabled: node.matches(':disabled'),
                    target_in_dialog: targetDialog !== null,
                    active_in_target_dialog: targetDialog !== null && targetDialog.contains(active),
                    target_inert: node.closest('[inert]') !== null,
                    target_tab_stop: node.tabIndex >= 0
                };
            }"""),
                timeout=0.1,
            )
        )
    except Exception:
        focus_exhaustion = "unavailable"
    raise RuntimeError("Control not reachable by keyboard")


async def activate(page: Page, target: Locator) -> None:
    await focus(page, target)
    await page.keyboard.press("Enter")


SCREENS: dict[str, tuple[str, str]] = {
    "New extraction": ("Find authors", "New search"),
    "Jobs": ("Find authors", "Searches"),
    "Contacts": ("Contacts", "All contacts"),
    "Review queue": ("Contacts", "To check"),
    "Exports": ("Contacts", "Downloads"),
    "Settings": ("Settings", "Organization and mailboxes"),
    "Sources": ("Settings", "Where we can search"),
    "Usage": ("Settings", "Usage"),
    "Audit": ("Settings", "Activity log"),
}

FIRST_SCREENS = frozenset({"New extraction", "Contacts", "Settings"})


def status_words(state: str) -> str:
    """The words that the page shows for an article state; see apps/web/src/words.ts."""
    return {
        "policy_blocked": "not allowed by the source rules",
        "access_blocked": "the website did not let us in",
        "unsupported": "we cannot read this kind",
        "succeeded": "read and saved",
    }.get(state, state.replace("_", " "))


async def open_screen(page: Page, screen: str) -> None:
    """Open a screen with the keyboard, the way a person does: menu entry, then tab."""
    entry, title = SCREENS[screen]
    tabs = page.get_by_role("navigation", name=entry + " pages", exact=True)
    if not await tabs.count():
        menu = page.get_by_role("navigation", name="Workspace", exact=True)
        await activate(page, menu.get_by_role("button", name=entry, exact=True))
        if screen in FIRST_SCREENS:  # The menu entry already opened this page.
            return
    await activate(page, tabs.get_by_role("button", name=title, exact=True))


async def deletion_open_job(
    page: Page, target: Locator, mark: Callable[[JobDeletionPhase], None]
) -> None:
    """Retain the ordinary activation while identifying its failing operation."""
    mark("open_job_focus")
    await focus(page, target)
    mark("open_job_key")
    await page.keyboard.press("Enter")


async def deletion_open_confirmation(
    page: Page,
    target: Locator,
    job: str,
    commit: bool,
    mark: Callable[[JobDeletionPhase], None],
    observe: Callable[[JobDeletionDialogState], None],
) -> Locator:
    """The same single keyboard activation and three original assertions."""
    phases: tuple[
        JobDeletionPhase, JobDeletionPhase, JobDeletionPhase, JobDeletionPhase, JobDeletionPhase
    ]
    phases = (
        (
            "confirm_open_focus",
            "confirm_open_key",
            "confirm_dialog_job",
            "confirm_dialog_exports",
            "confirm_dialog_purge",
        )
        if commit
        else (
            "cancel_open_focus",
            "cancel_open_key",
            "cancel_dialog_job",
            "cancel_dialog_exports",
            "cancel_dialog_purge",
        )
    )
    mark(phases[0])
    await focus(page, target)
    mark(phases[1])
    await page.keyboard.press("Enter")
    confirmation = page.get_by_role("dialog")
    mark(phases[2])
    try:
        await expect(confirmation).to_contain_text(job)
    except Exception:
        try:
            observe(await deletion_dialog_snapshot(page))
        except Exception:
            pass  # Observation cannot replace the original assertion failure.
        raise
    mark(phases[3])
    await expect(confirmation).to_contain_text("files made so far in this organization")
    mark(phases[4])
    await expect(confirmation).to_contain_text("erased from the server")
    if os.environ.get("EM_OPERATOR_CAPTURE") == "1" and not commit:
        await capture_business(page, "deletion")
    return confirmation


async def deletion_dialog_snapshot(page: Page) -> JobDeletionDialogState:
    """Observe dialog geometry only after a failure; never return DOM contents."""
    try:
        result = await asyncio.wait_for(
            page.evaluate("""() => {
                const dialog = document.querySelector('dialog[open]');
                if (!dialog) return document.querySelector('dialog') ? 'closed' : 'absent';
                const box = dialog.getBoundingClientRect();
                return box.width > 0 && box.height > 0 ? 'open_box' : 'open_no_box';
            }"""),
            timeout=0.1,
        )
        if result in {"absent", "closed", "open_box", "open_no_box"}:
            return cast(JobDeletionDialogState, result)
    except Exception:
        pass
    return "unavailable"


async def deletion_receipt_snapshot(page: Page) -> JobDeletionReceiptState:
    """Classify only existing fixed UI states after a receipt assertion fails."""
    try:
        result = await asyncio.wait_for(
            page.evaluate("""() => {
                const region = document.querySelector('section[aria-label="Delete search"]');
                if (!region) return 'region_absent';
                const text = region.textContent || '';
                if (text.includes('Deletion recorded. Receipt:'))
                    return text.includes(' is blocked.') ? 'verified_fenced' : 'verified_other';
                if (text.includes('The request was sent, but we do not know yet whether it worked'))
                    return 'submitted_unverified';
                if (region.querySelector('select')) return 'awaiting_submission';
                return 'other';
            }"""),
            timeout=0.1,
        )
        if result in {
            "region_absent",
            "verified_fenced",
            "verified_other",
            "submitted_unverified",
            "awaiting_submission",
            "other",
        }:
            return cast(JobDeletionReceiptState, result)
    except Exception:
        pass
    return "unavailable"


async def deletion_receipt_checks(
    page: Page,
    deletion: Locator,
    mark: Callable[[JobDeletionPhase], None],
    observe: Callable[[JobDeletionReceiptState], None],
) -> None:
    """Keep the original assertions and observe only after their failure."""
    try:
        mark("receipt_verified")
        await expect(deletion).to_contain_text("Deletion recorded. Receipt:")
        mark("receipt_fenced")
        await expect(deletion).to_contain_text("is blocked")
        mark("receipt_no_purge")
        await expect(deletion).to_contain_text("Nothing is erased from the server")
    except Exception:
        try:
            observe(await deletion_receipt_snapshot(page))
        except Exception:
            pass  # Observation cannot replace the original assertion failure.
        raise


async def traced_activate(page: Page, target: Locator) -> None:
    """Observe the same activate call; diagnostics cannot change its outcome."""
    global focus_exhaustion
    handle: JSHandle | None = None
    try:
        handle = await asyncio.wait_for(target.evaluate_handle(KEYBOARD_ATTEMPT_OBSERVER), 0.1)
    except Exception:
        pass
    try:
        await activate(page, target)
    finally:
        trace: KeyboardAttemptTrace | Literal["unavailable"] = "unavailable"
        if handle is not None:
            try:
                trace = KeyboardAttemptTrace.model_validate(
                    await asyncio.wait_for(handle.evaluate("state => state.finish()"), 0.1)
                )
            except Exception:
                pass
            finally:
                try:
                    await asyncio.wait_for(handle.dispose(), 0.1)
                except Exception:
                    pass
        if isinstance(focus_exhaustion, FocusExhaustion):
            focus_exhaustion = focus_exhaustion.model_copy(update={"attempt_trace": trace})


async def outcome_loading(page: Page, state: OutcomeReplayReadiness) -> bool:
    """Read only the exact request-owned loading render, before its reply is offered."""
    return bool(
        await page.evaluate(
            """scope => {
        const region = document.querySelector('section[aria-label="Articles read"]');
        const organization = document.querySelector('select[aria-label="Active organization"]');
        const job = [...document.querySelectorAll('h5')].some(
            node => node.textContent === 'Search ' + scope.job);
        return organization?.value === scope.organization && job && !!region &&
            !region.querySelector('table') &&
            [...region.querySelectorAll('[role="status"]')].some(node =>
                node.textContent === 'Loading the articles…');
    }""",
            {"organization": state.organization, "job": state.job},
        )
    )


async def require_outcome_render(
    page: Page, state: OutcomeReplayReadiness, proof: ReplayRequest, opener: JSHandle
) -> None:
    if state.ready() is not proof or state.replay is None or state.replay.render_before is None:
        raise RuntimeError("Current terminal replay/render correlation missing")
    previous = cast(JSHandle, state.replay.render_before)
    if not await previous.evaluate("node => !!node && !node.isConnected"):
        raise RuntimeError("Terminal replay has not replaced its preceding outcome render")
    valid = await opener.evaluate(
        """(node, scope) => {
        const region = node.closest('section[aria-label="Articles read"]');
        const row = node.closest('tr');
        const organization = document.querySelector('select[aria-label="Active organization"]');
        const job = [...document.querySelectorAll('h5')].some(
            value => value.textContent === 'Search ' + scope.job);
        return node.isConnected && !!region && organization?.value === scope.organization && job &&
            row?.querySelector('td')?.textContent.includes('Article ID: ' + scope.item) &&
            node.textContent === 'See reading details';
    }""",
        {"organization": state.organization, "job": state.job, "item": proof.item},
    )
    if not valid or state.ready() is not proof:
        raise RuntimeError("Current terminal replay/render correlation missing")


async def wait_outcome_replay(
    page: Page, state: OutcomeReplayReadiness, changed: asyncio.Event, *, timeout: float = 10
) -> tuple[ReplayRequest, JSHandle]:
    async with asyncio.timeout(timeout):
        while True:
            changed.clear()
            if state.failed:
                raise RuntimeError("Current terminal replay/render correlation refused")
            proof = state.ready()
            if proof is not None:
                break
            await changed.wait()
        # These remain actual DOM checks; a cursor or HTTP reply alone cannot pass.
        await page.get_by_text("no contact", exact=True).first.wait_for()
        region = page.get_by_role("region", name="Articles read", exact=True)
        opener = (
            region.get_by_role("row")
            .filter(has_text="Article ID: " + str(proof.item))
            .get_by_role("button", name="See reading details", exact=True)
        )
        handle = await opener.element_handle()
        if handle is None:
            raise RuntimeError("Current terminal replay/render correlation missing")
        try:
            await require_outcome_render(page, state, proof, handle)
        except BaseException:
            await handle.dispose()
            raise
        return proof, handle


async def prove_delayed_outcome_replay(
    page: Page,
    organization: str,
    job: str,
    observe: Callable[
        [OutcomeReplayReadiness | None, asyncio.Event | None, asyncio.Event | None], None
    ],
    changed: asyncio.Event,
    checkpoint: Callable[[str], None],
) -> None:
    """Separate deterministic proof; forward the exact held terminal replay unchanged."""
    await activate(page, page.get_by_role("button", name="Back to all searches", exact=True))
    state = OutcomeReplayReadiness(organization, job)
    release, offered = asyncio.Event(), asyncio.Event()
    observe(state, release, offered)
    old: JSHandle | None = None
    current: JSHandle | None = None
    try:
        checkpoint("outcomes_replay_delayed")
        await activate(page, page.get_by_role("button", name="Open search " + job, exact=True))
        await asyncio.wait_for(offered.wait(), timeout=5)
        region = page.get_by_role("region", name="Articles read", exact=True)
        opener = region.get_by_role("button", name="See reading details", exact=True)
        await opener.wait_for()
        old = await opener.element_handle()
        assert old is not None and state.ready() is None
        dialog = page.get_by_role("dialog", name="Reading details", exact=True)
        await activate(page, opener)
        await expect(dialog).to_be_visible()
        assert state.ready() is None
        release.set()
        checkpoint("outcomes_replay_invalidated")
        await expect(dialog).not_to_be_visible()
        assert await old.evaluate("node => !node.isConnected")
        checkpoint("outcomes_replay_rendered")
        proof, current = await wait_outcome_replay(page, state, changed)
        await focus(page, opener)
        await require_outcome_render(page, state, proof, current)
        await page.keyboard.press("Enter")
        await expect(dialog).to_contain_text("Result of reading: no contact")
        await require_outcome_render(page, state, proof, current)
        await expect(
            dialog.get_by_role("button", name="Close reading details", exact=True)
        ).to_be_focused()
        await page.keyboard.press("Escape")
        await expect(dialog).not_to_be_visible()
        await expect(opener).to_be_focused()
    finally:
        release.set()
        observe(None, None, None)
        for handle in (old, current):
            if handle is not None:
                await handle.dispose()


async def start_evidence_focus_trace(page: Page) -> JSHandle | None:
    """Passive fixed-category observation; never changes focus or captures content."""
    try:
        return await asyncio.wait_for(
            page.evaluate_handle("""() => {
            const dialog = document.querySelector('dialog[aria-labelledby="evidence-title"]');
            const trace = {states: [], truncated: false, close_seen: false};
            const current = () => document.querySelector(
                '[aria-label="Scrollable contact results"] tbody button');
            const sample = event => {
                const active = document.activeElement, opener = current();
                const state = {event, dialog_connected: dialog?.isConnected === true,
                    dialog_open: dialog?.open === true, close_seen: trace.close_seen,
                    opener_connected: opener?.isConnected === true,
                    contacts_present: document.querySelector(
                        '[aria-label="Scrollable contact results"]') !== null,
                    active_kind: active === opener && opener ? 'opener'
                        : dialog?.contains(active) ? 'dialog'
                        : active?.matches('p[tabindex="-1"]') ? 'fallback'
                        : active === document.body ? 'body' : 'other'};
                if (trace.states.length < 8) trace.states.push(state);
                else { trace.truncated = true; trace.states[7] = state; }
            };
            const close = () => { trace.close_seen = true; sample('close'); };
            const focus = () => sample('focus');
            const observer = new MutationObserver(() => sample('mutation'));
            dialog?.addEventListener('close', close);
            document.addEventListener('focusin', focus);
            observer.observe(document.body, {childList: true, subtree: true,
                attributes: true, attributeFilter: ['open']});
            let timer;
            trace.stop = () => { clearTimeout(timer); observer.disconnect();
                dialog?.removeEventListener('close', close);
                document.removeEventListener('focusin', focus); };
            trace.finish = () => { sample('assertion'); trace.stop();
                return {states: trace.states, truncated: trace.truncated}; };
            timer = setTimeout(trace.stop, 10000);
            sample('start'); return trace;
        }"""),
            timeout=0.1,
        )
    except Exception:
        return None


async def wait_evidence_closed(page: Page) -> None:
    """Native hidden precedes React close handling; require the exact dialog's removal."""
    # CSS deliberately includes the hidden element. A default role locator excludes it.
    # Inherit the unchanged page timeout; do not add a retry or move focus here.
    await page.locator('dialog[aria-labelledby="evidence-title"]').wait_for(state="detached")


async def check_evidence_focus(
    page: Page,
    trace: JSHandle | None,
) -> tuple[bool, EvidenceFocusTrace | Literal["unavailable"]]:
    """Preserve the original immediate current-opener assertion, with passive evidence."""
    try:
        value = await page.get_by_role("button", name="Check the proof", exact=True).first.evaluate(
            """(node, trace) => ({
            restored: node === document.activeElement,
            trace: trace ? trace.finish() : null
        })""",
            trace,
        )
        restored = value["restored"]
        if type(restored) is not bool:
            raise RuntimeError("Invalid focus assertion result")
        try:
            snapshot: EvidenceFocusTrace | Literal["unavailable"] = (
                EvidenceFocusTrace.model_validate(value["trace"])
            )
        except Exception:
            snapshot = "unavailable"
        return restored, snapshot
    finally:
        if trace is not None:
            try:
                await asyncio.wait_for(trace.dispose(), timeout=0.1)
            except Exception:
                pass


async def start_observation_trace(opener: Locator) -> JSHandle | None:
    """Bounded passive DOM observation; never retain or emit article text/identifiers."""
    try:
        return await asyncio.wait_for(
            opener.evaluate_handle("""node => {
            const region = node.closest('section');
            const trace = {states: [], truncated: false};
            const sample = () => {
                const dialog = document.querySelector(
                    'dialog[aria-labelledby="article-observation-title"]');
                const panel = dialog?.querySelector(
                    'section[aria-label="How well the article was read"]');
                const text = panel?.textContent ?? '';
                const state = {
                    opener_connected: node.isConnected,
                    region_connected: region?.isConnected === true,
                    dialog_present: dialog !== null, dialog_open: dialog?.open === true,
                    quality: !panel ? 'missing'
                        : text.includes('Result of reading: no contact') ? 'expected'
                        : text.includes('Loading how well the article was read…') ? 'loading'
                        : text.includes('We could not load how well the article was read.')
                            ? 'unavailable' : 'other'
                };
                if (JSON.stringify(trace.states.at(-1)) !== JSON.stringify(state)) {
                    if (trace.states.length < 8) trace.states.push(state);
                    else { trace.truncated = true; trace.observer.disconnect(); }
                }
            };
            trace.sample = sample;
            trace.observer = new MutationObserver(sample);
            trace.observer.observe(document.body, {
                subtree: true, childList: true, characterData: true,
                attributes: true, attributeFilter: ['open']});
            trace.timer = setTimeout(() => {
                trace.truncated = true; trace.observer.disconnect();
            }, 10000);
            sample();
            return trace;
        }"""),
            timeout=0.1,
        )
    except Exception:
        return None


async def finish_observation_trace(
    trace: JSHandle | None,
) -> ObservationTrace | Literal["unavailable"]:
    if trace is None:
        return "unavailable"
    try:
        value = await asyncio.wait_for(
            trace.evaluate("""trace => {
            clearTimeout(trace.timer); trace.observer.disconnect(); trace.sample();
            return {states: trace.states, truncated: trace.truncated};
        }"""),
            timeout=0.1,
        )
        return ObservationTrace.model_validate(value)
    except Exception:
        return "unavailable"
    finally:
        try:
            await asyncio.wait_for(trace.dispose(), timeout=0.1)
        except Exception:
            pass


async def type_text(page: Page, target: Locator, text: str) -> None:
    await focus(page, target)
    await page.keyboard.press("Control+A")
    await page.keyboard.press("Backspace")
    await page.keyboard.type(text)


async def select_index(page: Page, target: Locator, index: int) -> None:
    await focus(page, target)
    await page.keyboard.press("Home")
    for _ in range(index):
        await page.keyboard.press("ArrowDown")
    await page.keyboard.press("Enter")


def suppression_reason(page: Page) -> Locator:
    # A wrapping select label includes its option text in Playwright's label matcher.
    return page.get_by_label(re.compile(r"^Reason for blocking"))


def suppression_address_cells(table: Locator, address: str) -> Locator:
    # Keep the exact retained-address boundary; the cell also shows normalization.
    return table.locator("tbody tr td:nth-child(3)").filter(
        has_text=re.compile(r"^" + re.escape(address) + r"\s*Compared as:")
    )


async def authored_outcome_paging(
    page: Page,
    organization: str,
    checkpoint: Callable[[str], None],
    observe: Callable[
        [OutcomeReplayReadiness | None, asyncio.Event | None, asyncio.Event | None], None
    ],
    changed: asyncio.Event,
) -> None:
    """Separate authored browser contract; these 127 rows are not SQL/worker evidence."""
    job_heading = page.get_by_role("heading", name=re.compile(r"^Search [0-9a-f-]{36}$"))
    job = (await job_heading.inner_text()).removeprefix("Search ")
    batch = "00000000-0000-4000-8000-000000000127"
    pattern = "**/article-outcomes?*"
    quality_pattern = f"**/association-batches/{batch}/observation-quality"
    methods: list[str] = []
    api_methods: list[str] = []

    def observe_request(request: Request) -> None:
        if urlsplit(request.url).path.startswith("/api/v1/"):
            api_methods.append(request.method)

    requested_pages: list[int] = []
    denied = False
    hold = False
    held_offset: int | None = None
    requested = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    readiness: AuthoredOutcomeReplayReadiness | None = None
    quality_denied = False
    quality_hold = False
    quality_requested = asyncio.Event()
    quality_release = asyncio.Event()
    quality_finished = asyncio.Event()
    states = [
        "no_contact",
        "policy_blocked",
        "access_blocked",
        "unsupported",
        "failed",
        "succeeded",
    ]

    async def fulfill(route: Route, payload: object, status: int = 200) -> bool:
        try:
            await route.fulfill(
                status=status, content_type="application/json", body=json.dumps(payload)
            )
        except Error:
            if route.request.failure != "net::ERR_ABORTED":
                raise
            return False
        return True

    async def outcomes(route: Route) -> None:
        nonlocal held_offset
        methods.append(route.request.method)
        assert route.request.method == "GET"
        query = parse_qs(urlsplit(route.request.url).query)
        if query.get("job_id") != [job]:
            await route.fallback()
            return
        observed = readiness
        ticket = observed.begin(route.request.url, route.request.method) if observed else None
        if observed is not None and ticket is not None and ticket.eligible:
            ticket.loading = await outcome_loading(page, observed)
        assert query.get("limit") == ["25"]
        offset = int(query.get("cursor", ["0"])[0])
        assert offset in {0, 25, 50, 75, 100, 125}
        requested_pages.append(offset)
        presence = query.get("article_outcome_presence", ["all"])[0]
        assert presence in {
            "all",
            "observed_candidate",
            "completed_without_candidate",
            "unresolved",
        }
        indices = (
            list(range(127))
            if presence == "all"
            else (
                [0]
                if presence == "completed_without_candidate"
                else (
                    list(range(5, 127, 6))
                    if presence == "observed_candidate"
                    else [index for index in range(1, 127) if index % 6 != 5]
                )
            )
        )
        if query.get("item_id"):
            indices = [
                index
                for index in indices
                if query["item_id"] == [f"00000000-0000-4000-8000-{index + 1:012d}"]
            ]
        items = [
            {
                "organization_id": organization,
                "job_id": job,
                "item_id": f"00000000-0000-4000-8000-{index + 1:012d}",
                "source_url": f"https://synthetic.publisher.example/authored-outcome-{index:03d}.html",
                "state": states[index % len(states)],
                "reason": [
                    "no_contact",
                    "source_policy_changed",
                    "source_policy_changed",
                    "browser_not_completed",
                    "worker_failure",
                    "observed",
                ][index % len(states)],
                "batch_id": batch if index == 0 else None,
                "completed_at": "2026-10-22T00:00:00Z",
                "inherited_job_id": "00000000-0000-4000-8000-000000000099" if index == 5 else None,
                "observation_status": "no_contact" if index == 0 else None,
                "technical_status": "not_checked",
                "outreach_eligibility": "not_assessed",
            }
            for index in indices[offset : offset + 25]
        ]
        payload = {
            "items": items,
            "next_cursor": str(offset + 25) if offset + 25 < len(indices) else None,
        }
        if hold and offset == 25:
            held_offset = offset
            requested.set()
            await asyncio.wait_for(release.wait(), timeout=8)
            await fulfill(route, payload)
            finished.set()
        elif denied:
            await fulfill(route, {"detail": "Current scope unavailable"}, 404)
        else:
            if observed is not None:
                observed.offer(ticket, 200, json.dumps(payload).encode())
            delivered = await fulfill(route, payload)
            if observed is not None:
                observed.finish(ticket, delivered)
                changed.set()

    async def quality(route: Route) -> None:
        methods.append(route.request.method)
        assert route.request.method == "GET"
        payload = {
            "view_version": "observation-quality-v1",
            "organization_id": organization,
            "batch_id": batch,
            "scope": "article",
            "parser_version": "synthetic-html-v1",
            "observation_route": "html",
            "observation_status": "no_contact",
            "reason_availability": "not_recorded",
            "reasons": [],
            "review_scope": "author_email_association",
        }
        if quality_hold:
            quality_requested.set()
            await asyncio.wait_for(quality_release.wait(), timeout=8)
            await fulfill(route, payload)
            quality_finished.set()
        elif quality_denied:
            await fulfill(route, {"detail": "Current scope unavailable"}, 404)
        else:
            await fulfill(route, payload)

    page.on("request", observe_request)
    await page.route(pattern, outcomes)
    await page.route(quality_pattern, quality)
    try:
        checkpoint("outcomes_authored_load")
        readiness = AuthoredOutcomeReplayReadiness(organization, job)
        observe(readiness, None, None)
        await activate(page, page.get_by_role("button", name="Refresh current view", exact=True))
        region = page.get_by_role("region", name="Articles read", exact=True)
        table = region.get_by_role("table", name="Articles in this search", exact=True)
        # Refresh remounts the job and restarts its event stream. The first
        # visible page may still be replaced by the terminal replay.
        async with asyncio.timeout(5):
            _, rendered = await wait_outcome_replay(page, readiness, changed, timeout=5)
            await expect(table).to_be_visible()
        await rendered.dispose()
        observe(None, None, None)
        readiness = None
        seen = []
        heading = region.get_by_role("heading", name="Articles read", exact=True)
        for number in range(6):
            checkpoint("outcomes_next_rows")
            count = 25 if number < 5 else 2
            await expect(region).to_contain_text(f"Page {number + 1}: {count} articles read")
            rows = table.locator("tbody tr")
            await expect(rows).to_have_count(count)
            seen.extend(
                await rows.locator("td:first-child").evaluate_all(
                    "nodes => nodes.map(node => node.firstChild.textContent)"
                )
            )
            if number < 5:
                await traced_activate(
                    page,
                    region.get_by_role("button", name="Next page of articles", exact=True),
                )
                checkpoint("outcomes_next_focus")
                await expect(heading).to_be_focused()
                await expect(table).to_be_visible()
                checkpoint("outcomes_next_tab")
                await page.keyboard.press("Tab")
                assert await region.evaluate("node => node.contains(document.activeElement)")
        checkpoint("outcomes_complete_page_set")
        assert len(seen) == len(set(seen)) == 127
        assert seen == [
            f"https://synthetic.publisher.example/authored-outcome-{index:03d}.html"
            for index in range(127)
        ]
        await expect(
            region.get_by_role("button", name="Next page of articles", exact=True)
        ).to_be_disabled()
        for number in range(5, 0, -1):
            checkpoint("outcomes_previous_rows")
            await activate(
                page,
                region.get_by_role("button", name="Previous page of articles", exact=True),
            )
            await expect(region).to_contain_text(f"Page {number}: 25 articles read")
            checkpoint("outcomes_previous_focus")
            await expect(heading).to_be_focused()
            checkpoint("outcomes_previous_tab")
            await page.keyboard.press("Tab")
            assert await region.evaluate("node => node.contains(document.activeElement)")
        checkpoint("outcomes_counts_and_states")
        await page.request_gc()
        await expect(page.get_by_text("1 of 1 found articles are done", exact=True)).to_be_visible()
        for state in states:
            await expect(table).to_contain_text(status_words(state))
        await expect(region).to_contain_text("Yes, from search")
        await expect(region).to_contain_text("Nothing kept")
        await expect(
            region.get_by_role("button", name="Previous page of articles", exact=True)
        ).to_be_disabled()
        checkpoint("outcomes_authored_modal")
        opener = region.get_by_role("button", name="See reading details", exact=True)
        await activate(page, opener)
        dialog = page.get_by_role("dialog", name="Reading details", exact=True)
        close = dialog.get_by_role("button", name="Close reading details", exact=True)
        await expect(close).to_be_focused()
        await expect(dialog).to_contain_text("Result of reading: no contact")
        checkpoint("outcomes_modal_tab")
        # Check document controls without requiring focus to wrap inside the DOM:
        # native sequential navigation may move focus to browser chrome at an edge.
        assert await dialog.evaluate("node => node.matches(':modal')")
        await expect(close).to_be_focused()
        await page.keyboard.press("Tab")
        await expect(
            dialog.get_by_role("button", name="Reload reading details", exact=True)
        ).to_be_focused()
        await page.keyboard.press("Shift+Tab")
        await expect(close).to_be_focused()
        assert await dialog.evaluate("node => node.matches(':modal')")
        checkpoint("outcomes_quality_pending")
        quality_hold = True
        await activate(
            page,
            dialog.get_by_role("button", name="Reload reading details", exact=True),
        )
        await asyncio.wait_for(quality_requested.wait(), timeout=5)
        await expect(dialog).to_contain_text("Loading how well the article was read…")
        await expect(dialog).not_to_contain_text("Result of reading:")
        checkpoint("outcomes_quality_escape")
        await page.keyboard.press("Escape")
        await expect(dialog).not_to_be_visible()
        await expect(opener).to_be_focused()
        quality_hold = False
        quality_release.set()
        await asyncio.wait_for(quality_finished.wait(), timeout=5)
        await expect(dialog).not_to_be_visible()
        await activate(page, opener)
        await expect(dialog).to_contain_text("Result of reading: no contact")
        checkpoint("outcomes_quality_denied")
        quality_denied = True
        await activate(
            page,
            dialog.get_by_role("button", name="Reload reading details", exact=True),
        )
        await expect(dialog).to_contain_text("We could not load how well the article was read.")
        await expect(dialog).not_to_contain_text("Result of reading:")
        await activate(page, close)
        await expect(opener).to_be_focused()
        quality_denied = False
        await activate(page, opener)
        await expect(dialog).to_contain_text("Result of reading: no contact")
        checkpoint("outcomes_stream_invalidation")
        # The native modal makes outside controls inert. A one-shot authored
        # stream failure exercises the real SSE invalidation path while it is open.
        stream_failed = asyncio.Event()
        events_pattern = f"**/jobs/{job}/events"

        async def fail_next_stream(route: Route) -> None:
            assert route.request.method == "GET"
            await route.abort("failed")
            stream_failed.set()

        await page.route(events_pattern, fail_next_stream, times=1)
        try:
            await asyncio.wait_for(stream_failed.wait(), timeout=5)
            await expect(dialog).not_to_be_visible()
            await expect(heading).to_be_focused()
            await expect(page.locator("dialog[open]")).to_have_count(0)
        finally:
            await page.unroute(events_pattern, fail_next_stream)
        checkpoint("outcomes_page_denied")
        await page.request_gc()
        denied = True
        await activate(page, page.get_by_role("button", name="Refresh current view", exact=True))
        await expect(region).to_contain_text("We could not load the articles")
        await expect(table).not_to_be_visible()
        denied = False
        readiness = AuthoredOutcomeReplayReadiness(organization, job)
        observe(readiness, None, None)
        await activate(page, page.get_by_role("button", name="Refresh current view", exact=True))
        # Replace the prior five-second table-visibility precondition. The first
        # table can render before the refresh's terminal replay remounts it.
        async with asyncio.timeout(5):
            _, rendered = await wait_outcome_replay(page, readiness, changed, timeout=5)
            await expect(table).to_be_visible()
        await rendered.dispose()
        observe(None, None, None)
        readiness = None
        checkpoint("outcomes_presence_keyboard")
        presence_select = region.get_by_role("combobox", name="Articles to show", exact=True)
        await traced_activate(
            page,
            region.get_by_role("button", name="Next page of articles", exact=True),
        )
        await expect(region).to_contain_text("Page 2: 25 articles read")
        await select_index(page, presence_select, 2)
        await expect(region).to_contain_text("Page 1: 1 articles read")
        await expect(region).to_contain_text("authored-outcome-000.html")
        await expect(
            region.get_by_role("button", name="Previous page of articles", exact=True)
        ).to_be_disabled()
        await expect(
            region.get_by_role("button", name="Next page of articles", exact=True)
        ).to_be_disabled()
        await select_index(page, presence_select, 1)
        await expect(region).to_contain_text("Page 1: 21 articles read")
        await expect(region).not_to_contain_text("authored-outcome-000.html")
        await select_index(page, presence_select, 3)
        await expect(region).to_contain_text("Page 1: 25 articles read")
        await expect(region).not_to_contain_text("authored-outcome-005.html")
        await select_index(page, presence_select, 0)
        await expect(region).to_contain_text("Page 1: 25 articles read")
        checkpoint("outcomes_late_filter")
        await page.request_gc()
        hold = True
        requested.clear()
        release.clear()
        finished.clear()
        await activate(
            page,
            region.get_by_role("button", name="Next page of articles", exact=True),
        )
        await asyncio.wait_for(requested.wait(), timeout=5)
        await select_index(page, presence_select, 2)
        await expect(region).to_contain_text("Page 1: 1 articles read")
        hold = False
        release.set()
        await asyncio.wait_for(finished.wait(), timeout=5)
        await expect(region).not_to_contain_text("authored-outcome-025.html")
        await expect(page.locator("dialog[open]")).to_have_count(0)
        await select_index(page, presence_select, 0)
        await expect(region).to_contain_text("Page 1: 25 articles read")
        requested.clear()
        release.clear()
        finished.clear()
        checkpoint("outcomes_late_job")
        await page.request_gc()
        # Abandon a held second page, change jobs, then release it. Old rows must not
        # overwrite the newly selected job or its page cursor.
        hold = True
        await activate(
            page,
            region.get_by_role("button", name="Next page of articles", exact=True),
        )
        await asyncio.wait_for(requested.wait(), timeout=5)
        assert held_offset == 25
        await activate(page, page.get_by_role("button", name="Back to all searches", exact=True))
        other_job = (
            page.get_by_role("button", name=re.compile(r"^Open search "))
            .filter(has_not_text=job[:8])
            .first
        )
        await activate(page, other_job)
        hold = False
        release.set()
        await asyncio.wait_for(finished.wait(), timeout=5)
        await expect(region).not_to_contain_text("authored-outcome-")
        await activate(page, page.get_by_role("button", name="Back to all searches", exact=True))
        readiness = AuthoredOutcomeReplayReadiness(organization, job)
        observe(readiness, None, None)
        await activate(page, page.get_by_role("button", name="Open search " + job, exact=True))
        # The replay replaces the first rows and moves the focus to the heading, so a key
        # pressed on one of these row buttons before it would be lost.
        async with asyncio.timeout(5):
            _, rendered = await wait_outcome_replay(page, readiness, changed, timeout=5)
            await expect(region).to_contain_text("Page 1: 25 articles read")
        await rendered.dispose()
        observe(None, None, None)
        readiness = None
        checkpoint("outcomes_exact_article_navigation")
        await page.request_gc()
        await activate(
            page,
            region.get_by_role("button", name="Contacts for this article", exact=True).first,
        )
        await expect(page.get_by_label("Search ID (optional)", exact=True)).to_have_value(job)
        await expect(
            page.get_by_label("Article ID (optional, needs a search ID)", exact=True)
        ).to_have_value("00000000-0000-4000-8000-000000000001")
        await expect(page.get_by_label(re.compile(r"^Contact status"))).to_have_value("accepted")
        readiness = AuthoredOutcomeReplayReadiness(organization, job)
        observe(readiness, None, None)
        await open_screen(page, "Jobs")
        async with asyncio.timeout(5):
            _, rendered = await wait_outcome_replay(page, readiness, changed, timeout=5)
            await expect(region).to_contain_text("Page 1: 25 articles read")
        await rendered.dispose()
        observe(None, None, None)
        readiness = None
        await activate(
            page,
            region.get_by_role(
                "button", name="Contacts to check for this article", exact=True
            ).first,
        )
        await expect(
            page.get_by_label("Article ID (optional, needs a search ID)", exact=True)
        ).to_have_value("00000000-0000-4000-8000-000000000001")
        await expect(page.get_by_label(re.compile(r"^Contact status"))).to_have_value(
            "needs_review"
        )
        await type_text(page, page.get_by_label("Search ID (optional)", exact=True), "")
        await expect(
            page.get_by_label("Article ID (optional, needs a search ID)", exact=True)
        ).to_have_value("")
        await expect(
            page.get_by_label("Article ID (optional, needs a search ID)", exact=True)
        ).to_be_disabled()
        await open_screen(page, "Jobs")
        checkpoint("outcomes_scoped_contacts")
        await page.request_gc()
        await activate(
            page, page.get_by_role("button", name="Contacts from this search", exact=True)
        )
        await expect(page.get_by_label("Search ID (optional)", exact=True)).to_have_value(job)
        await expect(page.get_by_label(re.compile(r"^Contact status"))).to_have_value("accepted")
        await expect(page.get_by_label("Search contacts", exact=True)).to_have_value("")
        # Return filters to the existing actual contact journey's all-job scope.
        await type_text(page, page.get_by_label("Search ID (optional)", exact=True), "")
        await open_screen(page, "Jobs")
        checkpoint("outcomes_scoped_review")
        await page.request_gc()
        await activate(
            page,
            page.get_by_role("button", name="Contacts to check from this search", exact=True),
        )
        await expect(page.get_by_label("Search ID (optional)", exact=True)).to_have_value(job)
        await expect(page.get_by_label(re.compile(r"^Contact status"))).to_have_value(
            "needs_review"
        )
        readiness = AuthoredOutcomeReplayReadiness(organization, job)
        observe(readiness, None, None)
        await open_screen(page, "Jobs")
        # Returning from Review creates a new job workspace/stream. The earlier
        # presence-phase proof cannot authorize this mount's keyboard traversal.
        async with asyncio.timeout(5):
            _, rendered = await wait_outcome_replay(page, readiness, changed, timeout=5)
            await expect(region).to_contain_text("Page 1: 25 articles read")
            await expect(
                region.get_by_role("button", name="Next page of articles", exact=True)
            ).to_be_enabled()
        await rendered.dispose()
        observe(None, None, None)
        readiness = None
        checkpoint("outcomes_late_organization")
        await page.request_gc()
        held_offset = None
        requested.clear()
        release.clear()
        finished.clear()
        hold = True
        await traced_activate(
            page,
            region.get_by_role("button", name="Next page of articles", exact=True),
        )
        await asyncio.wait_for(requested.wait(), timeout=5)
        assert held_offset == 25
        organization_select = page.get_by_role("combobox", name="Active organization", exact=True)
        values = await organization_select.locator("option").evaluate_all(
            "nodes => nodes.map(node => node.value)"
        )
        checkpoint("outcomes_organization_switch_away")
        await select_index(page, organization_select, 1 - values.index(organization))
        hold = False
        release.set()
        await asyncio.wait_for(finished.wait(), timeout=5)
        await expect(page.locator("body")).not_to_contain_text("authored-outcome-")
        await expect(page.locator("dialog[open]")).to_have_count(0)
        checkpoint("outcomes_organization_switch_back")
        await page.request_gc()
        await select_index(page, organization_select, values.index(organization))
        checkpoint("outcomes_organization_reopen_job")
        await activate(page, page.get_by_role("button", name="Open search " + job, exact=True))
        await expect(region).to_contain_text("Page 1: 25 articles read")
        checkpoint("outcomes_read_only")
        assert api_methods and set(api_methods) == {"GET"}
        assert methods and set(methods) == {"GET"}
        assert set(requested_pages) == {0, 25, 50, 75, 100, 125}
    finally:
        observe(None, None, None)
        release.set()
        quality_release.set()
        page.remove_listener("request", observe_request)
        await page.unroute(pattern, outcomes)
        await page.unroute(quality_pattern, quality)
    await activate(page, page.get_by_role("button", name="Refresh current view", exact=True))


async def authored_contact_request_ownership(page: Page, checkpoint: Callable[[str], None]) -> None:
    """Actual Contacts hook with authored replies; hosted execution remains required."""
    checkpoint("outcomes_request_generation")
    pattern = "**/contacts?*"
    empty = page.get_by_text("No contacts match these choices.", exact=True)
    error = page.get_by_text(
        "Resource unavailable. Permissions or retention may have changed.", exact=False
    )
    loading = page.locator("#main > p").filter(
        has_text=re.compile("^Loading current organization data…$")
    )
    search = page.get_by_label("Search contacts", exact=True)
    target = page.get_by_role("combobox", name="Author role", exact=True)
    await expect(search).to_have_value("")
    await expect(target).to_have_value("all")

    async def run_case(seed_error: bool, disabled_interval: bool) -> None:
        phase = "seed"
        seeded = asyncio.Event()
        returned = asyncio.Event()
        changed = asyncio.Event()
        release_returned = asyncio.Event()
        release_changed = asyncio.Event()
        finished_returned = asyncio.Event()
        finished_changed = asyncio.Event()
        changed_requests = 0

        async def fulfill(route: Route, failure: bool) -> None:
            try:
                await route.fulfill(
                    status=404 if failure else 200,
                    content_type="application/json",
                    body=json.dumps(
                        {"detail": "Unavailable"} if failure else {"items": [], "next_cursor": None}
                    ),
                )
            except Error:
                if route.request.failure != "net::ERR_ABORTED":
                    raise

        async def contacts(route: Route) -> None:
            nonlocal changed_requests
            assert route.request.method == "GET"
            query = parse_qs(urlsplit(route.request.url).query, keep_blank_values=True)
            is_original = query.get("author_target") == ["all"] and query.get("query") == [""]
            if phase == "seed":
                assert is_original
                await fulfill(route, seed_error)
                seeded.set()
            elif is_original:
                returned.set()
                await asyncio.wait_for(release_returned.wait(), timeout=8)
                await fulfill(route, not seed_error)
                finished_returned.set()
            else:
                changed_requests += 1
                changed.set()
                await asyncio.wait_for(release_changed.wait(), timeout=8)
                await fulfill(route, seed_error)
                finished_changed.set()

        await page.route(pattern, contacts)
        try:
            await activate(
                page, page.get_by_role("button", name="Refresh current view", exact=True)
            )
            await asyncio.wait_for(seeded.wait(), timeout=5)
            await expect(error if seed_error else empty).to_be_visible()
            phase = "held"
            if disabled_interval:
                # Search temporarily disables this same hook with path=null.
                # Return before debounce settles B, so reopening is null -> A.
                await focus(page, search)
                await page.keyboard.type("x")
                await expect(page.get_by_text("Searching…", exact=True)).to_be_visible()
                await page.keyboard.press("Backspace")
            else:
                await select_index(page, target, 1)
                await asyncio.wait_for(changed.wait(), timeout=5)
                await select_index(page, target, 0)
            await asyncio.wait_for(returned.wait(), timeout=5)
            if disabled_interval:
                assert changed_requests == 0
            else:
                assert changed_requests == 1
            # Request identity, not equality with the old path, owns display.
            await expect(loading).to_be_visible()
            await expect(empty).not_to_be_visible()
            await expect(error).not_to_be_visible()
            await expect(page.locator("dialog[open]")).to_have_count(0)
            release_returned.set()
            await asyncio.wait_for(finished_returned.wait(), timeout=5)
            await expect(empty if seed_error else error).to_be_visible()
            if not disabled_interval:
                release_changed.set()
                await asyncio.wait_for(finished_changed.wait(), timeout=5)
                await expect(empty if seed_error else error).to_be_visible()
                await expect(error if seed_error else empty).not_to_be_visible()
        finally:
            release_returned.set()
            release_changed.set()
            await page.unroute(pattern, contacts)

    # Both settled success and settled error must lose ownership on either route.
    for seed_error in (False, True):
        for disabled_interval in (False, True):
            await run_case(seed_error, disabled_interval)
    await activate(page, page.get_by_role("button", name="Refresh current view", exact=True))


async def settle_lifecycle_requests(channel: Channel) -> None:
    """Await owned replies, including admitted requests waiting for capacity."""

    async def drained() -> None:
        while channel.pending or channel.admitted:
            await asyncio.sleep(0.05)

    await asyncio.wait_for(drained(), timeout=10)


async def check_lifecycle_unlink_export(page: Page, checkpoint: Callable[[str], None]) -> None:
    """Preserve the assertion; on failure observe only a fixed page-state category."""
    checkpoint("lifecycle_unlink_export_assertion")
    try:
        await expect(page.get_by_role("button", name="Download", exact=True).first).to_be_disabled()
    except Exception:
        # This is a bounded after-failure snapshot, not an extra readiness wait.
        # Any diagnostic error is ignored and the original assertion is re-raised.
        # Loading/alert presence is page-wide and does not attribute the source.
        try:
            snapshot = await asyncio.wait_for(
                page.evaluate(
                    """() => {
                      const main = document.querySelector('main');
                      if (!main || !Array.from(main.querySelectorAll('h3')).some(
                          node => node.textContent.trim() === 'Downloads')) return 'not_exports';
                      const download = Array.from(main.querySelectorAll('button')).find(
                          node => node.textContent.trim() === 'Download');
                      if (download) return download.disabled ? 'disabled' : 'enabled';
                      if (Array.from(main.querySelectorAll('[role=status]')).some(
                          node => node.textContent.trim() === 'Loading current organization data…'))
                          return 'loading_present';
                      if (main.querySelector('[role=alert]')) return 'alert_present';
                      if (Array.from(main.querySelectorAll('p.empty')).some(
                          node => node.textContent.trim() === 'No files yet.'))
                          return 'empty';
                      return 'missing';
                    }"""
                ),
                timeout=0.25,
            )
            allowed = {
                "loading_present",
                "alert_present",
                "empty",
                "enabled",
                "disabled",
                "missing",
                "not_exports",
            }
            category = snapshot if snapshot in allowed else "unavailable"
        except Exception:
            category = "unavailable"
        try:
            checkpoint("lifecycle_unlink_export_" + category)
        except Exception:
            pass
        raise


async def lifecycle_journey(
    page: Page, channel: Channel, setup: dict[str, Any], checkpoint: Callable[[str], None]
) -> None:
    """Existing fixture controls only; every mutation goes through the real UI/API."""

    async def open_job(identifier: str) -> None:
        await open_screen(page, "Jobs")
        back = page.get_by_role("button", name="Back to all searches", exact=True)
        if await back.count():
            await activate(page, back)
        await activate(
            page, page.get_by_role("button", name="Open search " + identifier, exact=True)
        )
        await expect(
            page.get_by_role("heading", name="Search " + identifier, exact=True)
        ).to_be_visible()

    cancel_job, retry_job = str(setup["cancel_job"]), str(setup["retry_job"])
    checkpoint("lifecycle_cancel")
    await open_job(cancel_job)
    checkpoint("lifecycle_pause")
    await activate(page, page.get_by_role("button", name="Pause", exact=True))
    checkpoint("lifecycle_resume")
    await activate(page, page.get_by_role("button", name="Resume", exact=True))
    # Cancel is also available while paused. Observe the resumed render first,
    # otherwise the dialog can retain the revision from before Resume commits.
    await expect(page.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    checkpoint("lifecycle_confirm_cancel")
    await activate(page, page.get_by_role("button", name="Stop search", exact=True))
    dialog = page.get_by_role("dialog", name="Stop search", exact=True)
    await expect(dialog).to_contain_text("The contacts found so far stay available")
    await activate(page, dialog.get_by_role("button", name="Confirm stop search", exact=True))
    await expect(dialog).not_to_be_visible()
    await expect(page.get_by_text("cancelled", exact=True).first).to_be_visible()
    timing = page.get_by_role("region", name="How long it took", exact=True)
    await expect(timing).to_contain_text("Seconds from start to end")
    await expect(timing).to_contain_text("Waiting and pauses are included")
    await expect(timing).to_contain_text("not what you are billed for")
    checkpoint("lifecycle_cancel_retry")
    await activate(
        page, page.get_by_role("button", name="Try the failed articles again", exact=True)
    )
    await expect(
        page.get_by_text(
            "Resource unavailable. Permissions or retention may have changed.", exact=True
        )
    ).to_be_visible()
    await expect(
        page.get_by_role("heading", name="Search " + cancel_job, exact=True)
    ).to_be_visible()
    checkpoint("lifecycle_retained_review")
    await activate(page, page.get_by_role("button", name="Contacts from this search", exact=True))
    table = page.get_by_role("table", name="Authors and addresses", exact=True)
    await expect(table.locator("tbody tr")).to_have_count(1)
    await activate(page, page.get_by_role("button", name="Check the proof", exact=True).first)
    await expect(
        page.get_by_role("heading", name="What the article says", exact=True)
    ).to_be_visible()
    await type_text(
        page, page.get_by_label("Reason", exact=True), "Synthetic cancelled-job retained evidence"
    )
    await activate(page, page.get_by_role("button", name="Save decision", exact=True))
    await expect(page.get_by_role("dialog")).not_to_be_visible()
    checkpoint("lifecycle_export")
    await activate(page, page.get_by_role("button", name="Download these contacts", exact=True))
    checkpoint("lifecycle_export_preview")
    await expect(
        page.get_by_label("Search ID (leave empty for all searches)", exact=True)
    ).to_have_value(cancel_job)
    await activate(
        page, page.get_by_role("button", name="Count contacts for this file", exact=True)
    )
    await expect(page.get_by_role("region", name="What the file will hold")).to_contain_text(
        "1 contacts;"
    )
    checkpoint("lifecycle_export_create")
    await activate(page, page.get_by_role("button", name="Create file", exact=True))
    await expect(
        page.get_by_text(
            "We are making your file. It appears below; press Refresh if it is not ready yet.",
            exact=True,
        )
    ).to_be_visible()
    checkpoint("lifecycle_export_wait")
    await channel.request({"kind": "control", "action": "wait_exports"})
    await activate(page, page.get_by_role("button", name="Refresh current view", exact=True))
    checkpoint("lifecycle_export_ready")
    await expect(page.get_by_role("button", name="Download", exact=True)).to_be_enabled()
    await channel.request({"kind": "control", "action": "verify_retained"})

    checkpoint("lifecycle_retry")
    await open_job(retry_job)
    await channel.request({"kind": "control", "action": "hold_lifecycle_reply"})
    await activate(
        page, page.get_by_role("button", name="Try the failed articles again", exact=True)
    )
    await channel.request({"kind": "control", "action": "wait_held"})
    checkpoint("lifecycle_switch")
    organization = page.get_by_role("combobox", name="Active organization", exact=True)
    values = await organization.locator("option").evaluate_all(
        "nodes => nodes.map(node => node.value)"
    )
    await select_index(page, organization, values.index(setup["other_organization"]))
    await channel.request({"kind": "control", "action": "release_lifecycle_reply"})
    await expect(page.get_by_role("heading", name="Synthetic tenant 1", exact=True)).to_be_visible()
    await expect(page.get_by_role("button", name="Pause", exact=True)).to_have_count(0)
    await expect(
        page.get_by_role("heading", name=re.compile(r"^Search [0-9a-f-]{36}$"))
    ).to_have_count(0)
    await select_index(page, organization, values.index(setup["initial_organization"]))
    await open_job(retry_job)
    await activate(
        page, page.get_by_role("button", name="Try the failed articles again", exact=True)
    )
    await expect(page.get_by_role("heading", name="Search " + retry_job, exact=True)).to_have_count(
        0
    )
    await expect(page.get_by_role("button", name="Pause", exact=True)).to_be_visible()
    await channel.request({"kind": "control", "action": "publish"})
    await channel.request({"kind": "control", "action": "wait_jobs"})
    await activate(page, page.get_by_role("button", name="Refresh current view", exact=True))
    await expect(page.get_by_text("completed", exact=True).first).to_be_visible()
    await open_job(retry_job)
    await expect(page.get_by_text("partly completed", exact=True).first).to_be_visible()

    # The cancelled job's retained association and already-created export are
    # deliberately used here to verify unlink without removing source evidence.
    checkpoint("lifecycle_retained_review")
    await open_job(cancel_job)
    await activate(page, page.get_by_role("button", name="Contacts from this search", exact=True))
    await activate(page, page.get_by_role("button", name="Check the proof", exact=True).first)
    await expect(
        page.get_by_role("heading", name="What the article says", exact=True)
    ).to_be_visible()
    await select_index(page, page.get_by_label("Your decision", exact=True), 3)
    await expect(page.get_by_text("The text from the article is kept", exact=False)).to_be_visible()
    await type_text(page, page.get_by_label("Reason", exact=True), "Synthetic unlink review")
    await activate(page, page.get_by_role("button", name="Save decision", exact=True))
    await expect(page.get_by_role("dialog")).not_to_be_visible()
    await expect(page.get_by_text("No contacts match these choices.", exact=True)).to_be_visible()
    await open_job(cancel_job)
    await activate(
        page, page.get_by_role("button", name="Contacts to check from this search", exact=True)
    )
    await expect(
        page.get_by_role("table", name="Authors and addresses", exact=True).locator("tbody tr")
    ).to_have_count(1)
    await expect(page.get_by_text("needs review", exact=True).first).to_be_visible()
    await activate(page, page.get_by_role("button", name="Check the proof", exact=True).first)
    await expect(
        page.get_by_role("heading", name="What the article says", exact=True)
    ).to_be_visible()
    await activate(page, page.get_by_role("button", name="Close proof", exact=True))
    checkpoint("lifecycle_unlink_export_navigation")
    await open_screen(page, "Exports")
    await check_lifecycle_unlink_export(page, checkpoint)


async def main() -> None:
    if os.environ.get("EM_ISOLATION_DIAGNOSTIC") != "synthetic-operator-ui" or os.geteuid() == 0:
        raise RuntimeError("Explicit nonroot UI diagnostic required")
    for name, value in {
        "HOME": "/tmp/browser-home",
        "XDG_CONFIG_HOME": "/tmp/browser-config",
        "CHROME_CONFIG_HOME": "/tmp/browser-config",
        "XDG_CACHE_HOME": "/tmp/browser-cache",
    }.items():
        if os.environ.get(name) != value:
            raise RuntimeError("Bounded browser paths required")
        Path(value).mkdir(mode=0o700, exist_ok=True)
    if any(os.environ.get(key) for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")):
        raise RuntimeError("Proxy-free diagnostic required")
    interfaces = sorted(path.name for path in Path("/sys/class/net").iterdir())
    status = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
        if ":" in line
    )
    if (
        interfaces != ["lo"]
        or int(status["CapEff"].strip(), 16)
        or status["NoNewPrivs"].strip() != "1"
        or status["Seccomp"].strip() != "2"
    ):
        raise RuntimeError("Original OS isolation controls required")
    network = []
    for family, target in [
        (socket.AF_INET, ("192.0.2.1", 443)),
        (socket.AF_INET6, ("2001:db8::1", 443)),
    ]:
        with socket.socket(family, socket.SOCK_STREAM) as stream:
            stream.settimeout(0.2)
            code = stream.connect_ex(target)
            if code != errno.ENETUNREACH:
                raise RuntimeError("Actual OS network denial missing")
            network.append(code)
    raw = await read_host_line()
    if not raw.endswith(b"\n") or len(raw) > 65536:
        raise RuntimeError("Bounded synthetic bootstrap required")
    setup = json.loads(raw)
    if setup.get("kind") != "bootstrap" or setup.get("origin") != ORIGIN:
        raise RuntimeError("Fixed synthetic UI origin required")
    validate_journey(setup)
    capture_enabled = os.environ.get("EM_OPERATOR_CAPTURE") == "1"
    if capture_enabled and setup.get("journey") not in (None, "controlled_privacy"):
        raise RuntimeError("Capture is restricted to the two operator sessions")
    root = Path("/app/operator-web")
    manifest = asset_manifest(root)
    if manifest != setup.get("assets") or "index.html" not in manifest:
        raise RuntimeError("Immutable built asset manifest mismatch")
    os.environ["NODE_OPTIONS"] = DRIVER_NODE_OPTIONS
    os.environ["UV_THREADPOOL_SIZE"] = DRIVER_THREAD_POOL
    channel = Channel()
    receiver = asyncio.create_task(channel.read())
    browser_failure_capture = BrowserFailureCapture(receiver, channel)
    accepted = 0
    api_statuses: list[int] = []
    download_seen = asyncio.Event()
    replay_readiness: OutcomeReplayReadiness | None = None
    replay_hold: asyncio.Event | None = None
    replay_offered: asyncio.Event | None = None
    replay_changed = asyncio.Event()

    def observe_replay(
        state: OutcomeReplayReadiness | None,
        hold: asyncio.Event | None = None,
        offered: asyncio.Event | None = None,
    ) -> None:
        nonlocal replay_readiness, replay_hold, replay_offered
        replay_readiness, replay_hold, replay_offered = state, hold, offered
        replay_changed.clear()

    stage = "browser_launch"
    outcome_phase: str | None = None
    evidence_phase: str | None = None
    deletion_phase: JobDeletionPhase | None = None
    deletion_dialog_state: JobDeletionDialogState | None = None
    deletion_receipt_state: JobDeletionReceiptState | None = None
    suppression_phase: ContactSuppressionPhase | None = None
    observation_trace: ObservationTrace | Literal["unavailable"] | None = None
    evidence_focus_trace: EvidenceFocusTrace | Literal["unavailable"] | None = None
    evidence_focus_observations: dict[str, object] = {}

    def checkpoint(value: str) -> None:
        nonlocal stage, outcome_phase, evidence_phase, deletion_phase, suppression_phase
        if value not in STAGES:
            raise RuntimeError("Fixed UI stage required")
        stage = value
        outcome_phase = None
        evidence_phase = None
        deletion_phase = None
        suppression_phase = None
        print(json.dumps({"kind": "stage", "stage": value}), flush=True)

    def mark_deletion(value: JobDeletionPhase) -> None:
        nonlocal deletion_phase
        deletion_phase = value

    def observe_deletion_dialog(value: JobDeletionDialogState) -> None:
        nonlocal deletion_dialog_state
        deletion_dialog_state = value

    def observe_deletion_receipt(value: JobDeletionReceiptState) -> None:
        nonlocal deletion_receipt_state
        deletion_receipt_state = value

    def outcome_checkpoint(value: str) -> None:
        nonlocal outcome_phase
        if stage != "url_worker" or value not in OUTCOME_PHASES:
            raise RuntimeError("Fixed outcome diagnostic phase required")
        # Preserve emitted stage identity and its existing 32-frame cap.
        outcome_phase = value

    def evidence_checkpoint(value: str) -> None:
        nonlocal evidence_phase
        if stage != "evidence_review" or value not in EVIDENCE_PHASES:
            raise RuntimeError("Fixed evidence diagnostic phase required")
        evidence_phase = value

    try:
        checkpoint("browser_launch")
        async with (
            async_playwright() as playwright,
            capture_browser_failure(browser_failure_capture),
        ):
            browser = await playwright.chromium.launch(
                channel="chromium",
                headless=True,
                chromium_sandbox=True,
                args=["--enable-automation"],
            )
            browser_failure_capture.browser = browser
            if browser.version != "153.0.8010.12":
                raise RuntimeError("Pinned Chromium required")
            context = await browser.new_context(service_workers="block", accept_downloads=False)
            await context.add_cookies(setup["cookies"])
            page = await context.new_page()
            browser_failure_capture.page = page
            page.on("crash", browser_failure_capture.crashed)
            await page.add_init_script(HANDOFF_OBSERVER)
            page.set_default_timeout(10000)
            checkpoint("sandbox")
            await page.goto("chrome://sandbox", wait_until="domcontentloaded")
            sandbox = sandbox_status(
                await page.locator("#sandbox-status").inner_text(),
                await page.locator("#evaluation").inner_text(),
            )
            command = await (await context.new_cdp_session(page)).send(
                "Browser.getBrowserCommandLine"
            )
            if "--no-sandbox" in command["arguments"]:
                raise RuntimeError("Chromium sandbox must remain enabled")

            def header_failure(error: str, reason: str) -> None:
                print(
                    json.dumps(
                        {
                            "kind": "failure",
                            "stage": stage,
                            "error": error,
                            "reason": reason,
                            "api_statuses": api_statuses,
                        }
                    ),
                    flush=True,
                )

            async def route_request(route: Route) -> None:
                nonlocal accepted
                incoming = route.request
                parsed = urlsplit(incoming.url)
                if (
                    parsed.scheme != "https"
                    or parsed.netloc != "app.example.test"
                    or parsed.fragment
                    or incoming.resource_type == "websocket"
                ):
                    await route.abort("blockedbyclient")
                    return
                if parsed.path.startswith("/api/v1/"):
                    observed, hold, offered = replay_readiness, replay_hold, replay_offered
                    ticket = observed.begin(incoming.url, incoming.method) if observed else None
                    replay_changed.set()
                    headers = await api_headers(incoming, header_failure)
                    if observed is not None:
                        observed.headers(ticket, headers)
                    if (
                        observed is not None
                        and ticket is not None
                        and ticket.kind == "outcomes"
                        and ticket.eligible
                    ):
                        ticket.loading = await outcome_loading(page, observed)
                    reply = await channel.request(
                        {
                            "kind": "request",
                            "url": incoming.url,
                            "method": incoming.method,
                            "headers": headers,
                            "body": incoming.post_data or "",
                        }
                    )
                    if reply.get("transport_abort") is True:
                        if observed is not None:
                            observed.finish(ticket, False)
                            replay_changed.set()
                        await route.abort("failed")
                        return
                    body = base64.b64decode(reply["body"], validate=True)
                    if (
                        len(body) > 32768
                        or type(reply["status"]) is not int
                        or not 100 <= reply["status"] <= 599
                    ):
                        raise RuntimeError("Bounded actual API reply required")
                    api_statuses.append(reply["status"])
                    if observed is not None:
                        if incoming.failure == "net::ERR_ABORTED":
                            # The page already dropped the view that asked, for example
                            # on "Refresh current view". Its reply proves nothing about
                            # the view that replaced it, so it can neither pass nor fail.
                            observed.abandon(ticket)
                        observed.offer(ticket, reply["status"], body)
                        if ticket is not None and ticket is observed.replay:
                            # Capture the request-owned page generation BEFORE this exact
                            # replay is delivered. Filling its initial response cannot
                            # satisfy the later remount proof.
                            ticket.render_before = await page.evaluate_handle(
                                """scope => {
                                const region = document.querySelector(
                                    'section[aria-label="Articles read"]');
                                const selected = document.querySelector(
                                    'select[aria-label="Active organization"]');
                                const job = [...document.querySelectorAll('h5')].some(
                                    node => node.textContent === 'Search ' + scope.job);
                                return selected?.value === scope.organization && job && region
                                    ? region.querySelector(':scope > div:last-child') : null;
                            }""",
                                {"organization": observed.organization, "job": observed.job},
                            )
                        replay_changed.set()
                        if ticket is observed.replay and hold is not None and offered is not None:
                            offered.set()
                            await asyncio.wait_for(hold.wait(), timeout=REPLAY_HOLD_DEADLINE)
                    try:
                        await route.fulfill(
                            status=reply["status"], headers=reply["headers"], body=body
                        )
                        if observed is not None:
                            observed.finish(ticket, True)
                            replay_changed.set()
                    except Error:
                        if observed is not None:
                            observed.finish(ticket, False)
                            replay_changed.set()
                        if incoming.failure != "net::ERR_ABORTED":
                            # Fail immediately with a fixed category rather than
                            # filling stderr with repeated async callback stacks.
                            print(
                                json.dumps(
                                    {
                                        "kind": "failure",
                                        "stage": stage,
                                        "error": "Error",
                                        "reason": route_failure_reason(incoming.failure),
                                        "api_statuses": api_statuses,
                                    }
                                ),
                                flush=True,
                            )
                            raise
                    return
                path = "index.html" if parsed.path == "/" else parsed.path.lstrip("/")
                if incoming.method != "GET" or path not in manifest or parsed.query:
                    await route.abort("blockedbyclient")
                    return
                body = (root / path).read_bytes()
                if len(body) > 1048576 or hashlib.sha256(body).hexdigest() != manifest[path]:
                    raise RuntimeError("Actual reviewed asset integrity required")
                mime = (
                    "text/html"
                    if path.endswith(".html")
                    else "text/javascript"
                    if path.endswith(".js")
                    else "text/css"
                    if path.endswith(".css")
                    else "image/svg+xml"
                )
                accepted += 1
                await route.fulfill(status=200, content_type=mime, body=body)

            await context.route("**/*", route_request)
            await context.route_web_socket(
                "**/*",
                lambda route: route.close(code=1008, reason="UI diagnostic excludes websockets"),
            )

            async def observe_download(download: Any) -> None:
                if not download.suggested_filename.startswith("emailmonitor-"):
                    raise RuntimeError("Bounded export filename required")
                await download.cancel()
                download_seen.set()

            page.on("download", observe_download)
            checkpoint("assets_session")
            await page.goto(ORIGIN, wait_until="domcontentloaded")
            await page.get_by_role("combobox", name="Active organization", exact=True).wait_for()
            await select_index(
                page,
                page.get_by_role("combobox", name="Active organization", exact=True),
                (
                    await page.get_by_role("combobox", name="Active organization", exact=True)
                    .locator("option")
                    .evaluate_all("nodes => nodes.map(node => node.value)")
                ).index(setup["initial_organization"]),
            )
            await page.get_by_role("heading", name="Synthetic tenant 0", exact=True).wait_for()

            async def settled_requests() -> None:
                while channel.pending or channel.admitted:
                    await asyncio.sleep(0.05)

            async def privacy_journey(actual_job: str) -> None:
                nonlocal suppression_phase, deletion_phase
                checkpoint("contact_suppression")
                suppression_phase = "select_organization"
                organization = page.get_by_role("combobox", name="Active organization", exact=True)
                values = await organization.locator("option").evaluate_all(
                    "nodes => nodes.map(node => node.value)"
                )
                await select_index(page, organization, values.index(setup["initial_organization"]))
                suppression_phase = "open_contacts"
                await open_screen(page, "Contacts")
                table = page.get_by_role("table", name="Authors and addresses")
                await expect(table).to_be_visible()
                suppression_phase = "read_contact"
                selected_address = (
                    await table.locator("tbody tr").first.locator("td").nth(2).inner_text()
                ).splitlines()[0]
                for commit in (False, True):
                    suppression_phase = (
                        "open_evidence_confirm" if commit else "open_evidence_cancel"
                    )
                    await activate(
                        page,
                        page.get_by_role("button", name="Check the proof", exact=True).first,
                    )
                    action = page.get_by_role("button", name="Block this address", exact=True)
                    suppression_phase = (
                        "choose_reason_confirm" if commit else "choose_reason_cancel"
                    )
                    await expect(action).to_be_disabled()
                    await select_index(page, suppression_reason(page), 1)
                    suppression_phase = (
                        "open_confirmation_confirm" if commit else "open_confirmation_cancel"
                    )
                    await activate(page, action)
                    confirmation = page.get_by_role("dialog")
                    await expect(confirmation).to_contain_text("throughout this organization")
                    await expect(confirmation).to_contain_text(selected_address)
                    if capture_enabled and not commit:
                        await capture_business(page, "suppression")
                    suppression_phase = "confirm_suppression" if commit else "cancel_confirmation"
                    await activate(
                        page,
                        page.get_by_role(
                            "button",
                            name="Confirm do not contact this person"
                            if commit
                            else "Keep unchanged",
                            exact=True,
                        ),
                    )
                    await expect(confirmation).not_to_be_visible()
                    if not commit:
                        await expect(
                            suppression_address_cells(table, selected_address).first
                        ).to_be_visible()
                suppression_phase = "verify_result"
                await expect(
                    page.get_by_text(
                        "Action completed. Current permissions are rechecked by the server.",
                        exact=True,
                    )
                ).to_be_visible()
                await expect(
                    table.or_(page.get_by_text("No contacts match these choices.", exact=True))
                ).to_be_visible()
                await expect(suppression_address_cells(table, selected_address)).to_have_count(0)
                checkpoint("job_deletion")
                deletion_phase = "navigate_jobs"
                await open_screen(page, "Jobs")
                deletion_phase = "open_job"
                await deletion_open_job(
                    page,
                    page.get_by_role("button", name="Open search " + actual_job, exact=True),
                    mark_deletion,
                )
                deletion = page.get_by_role("region", name="Delete search", exact=True)
                for commit in (False, True):
                    action = deletion.get_by_role("button", name="Delete this search", exact=True)
                    if not commit:
                        deletion_phase = "choose_reason"
                        await expect(action).to_be_disabled()
                        await select_index(
                            page, page.get_by_label(re.compile(r"^Reason for deleting")), 2
                        )
                    confirmation = await deletion_open_confirmation(
                        page, action, actual_job, commit, mark_deletion, observe_deletion_dialog
                    )
                    deletion_phase = "confirm_focus" if commit else "cancel_confirmation"
                    deletion_target = confirmation.get_by_role(
                        "button",
                        name="Confirm delete search for good" if commit else "Keep unchanged",
                        exact=True,
                    )
                    await focus(page, deletion_target)
                    if commit:
                        deletion_phase = "confirm_keypress"
                    await page.keyboard.press("Enter")
                    if commit:
                        deletion_phase = "confirm_close"
                    await expect(confirmation).not_to_be_visible()
                    if not commit:
                        await expect(
                            page.get_by_role("heading", name="Search " + actual_job, exact=True)
                        ).to_be_visible()
                deletion_phase = "receipt"
                await deletion_receipt_checks(
                    page, deletion, mark_deletion, observe_deletion_receipt
                )
                deletion_phase = "settled_requests"
                await asyncio.wait_for(settled_requests(), timeout=10)

            if setup.get("journey") == "controlled_privacy":
                organization = page.get_by_role("combobox", name="Active organization", exact=True)
                values = await organization.locator("option").evaluate_all(
                    "nodes => nodes.map(node => node.value)"
                )
                await select_index(page, organization, values.index(setup["other_organization"]))
                await page.get_by_role("heading", name="Synthetic tenant 1", exact=True).wait_for()
                actual_job = str(setup["target_job"])
                await privacy_journey(actual_job)
                if channel.request_limit_refused:
                    raise RuntimeError("UI diagnostic request cap exceeded")
                checkpoint("final_cleanup")
                print(
                    json.dumps(
                        {
                            "kind": "result",
                            "journey": "operator_privacy",
                            "diagnostic": "synthetic-operator-ui",
                            "keyboard": True,
                            "target_job": actual_job,
                            "request_count": channel.identifier,
                            "network_errno": network,
                            "interfaces": interfaces,
                            "contact_suppression": True,
                            "job_deletion": True,
                        }
                    ),
                    flush=True,
                )
                await context.close()
                await browser.close()
                return
            if setup.get("journey") == "controlled_lifecycle":
                checkpoint("pause_resume")
                await lifecycle_journey(page, channel, setup, checkpoint)
                # Leave the live job subscription through the ordinary keyboard UI.
                checkpoint("lifecycle_cleanup")
                await open_screen(page, "Jobs")
                await activate(
                    page, page.get_by_role("button", name="Back to all searches", exact=True)
                )
                await expect(
                    page.get_by_role("table", name="Latest searches", exact=True)
                ).to_be_visible()
                await settle_lifecycle_requests(channel)
                checkpoint("final_cleanup")
                print(
                    json.dumps(
                        {
                            "kind": "result",
                            "journey": "controlled_lifecycle",
                            "diagnostic": "synthetic-operator-ui",
                            "keyboard": True,
                            "confirmed_cancel": True,
                            "retained_review_export": True,
                            "continuation": True,
                            "late_mutation_scope": True,
                            "network_errno": network,
                            "interfaces": interfaces,
                        }
                    ),
                    flush=True,
                )
                return
            if setup.get("journey") in ("controlled_browser", "controlled_keyword_browser"):
                keyword_browser = setup["journey"] == "controlled_keyword_browser"
                browser_expected_addresses = (
                    (
                        "alex.chen@example.org",
                        "ravi.das@example.org",
                        "noor.ibrahim@example.org",
                        "elena.park@example.org",
                    )
                    if keyword_browser
                    else ("elena.park@example.org",)
                )
                checkpoint("source_review")
                await open_screen(page, "Sources")
                profile = page.get_by_role(
                    "combobox", name="What the sample source may read", exact=True
                )
                await expect(profile).to_have_value("html")
                await select_index(page, profile, 2)
                await expect(profile).to_have_value("html_browser")
                await activate(
                    page,
                    page.get_by_role(
                        "button", name="Ask for approval of the sample source", exact=True
                    ),
                )
                await page.get_by_role(
                    "button", name="Approve the sample source", exact=True
                ).wait_for()
                # Changing an unsubmitted proposal must not alter the pending record
                # that the separate approval dialog actually authorizes.
                await select_index(page, profile, 0)
                await expect(profile).to_have_value("html")
                await activate(
                    page,
                    page.get_by_role("button", name="Approve the sample source", exact=True),
                )
                dialog = page.get_by_role("dialog")
                await expect(dialog).to_contain_text("version 1, revision 1")
                await expect(dialog).to_contain_text("browser")
                await expect(dialog).to_contain_text(
                    '"raw_hours":24,"excerpt_days":30,"contact_days":90'
                )
                await activate(
                    page,
                    page.get_by_role(
                        "button", name="Confirm approve the sample source", exact=True
                    ),
                )
                await dialog.wait_for(state="hidden")
                checkpoint("url_plan")
                await open_screen(page, "New extraction")
                if keyword_browser:
                    await type_text(
                        page, page.get_by_label("Topic", exact=True), "Myocardial Infarction"
                    )
                else:
                    await activate(
                        page, page.get_by_role("button", name="Article link", exact=True)
                    )
                    await type_text(
                        page,
                        page.get_by_label("Link to an article or a results page", exact=True),
                        "https://synthetic.publisher.example/tooltip.html",
                    )
                browser_opt_in = page.get_by_role(
                    "checkbox",
                    name="Open sample pages that need a browser",
                    exact=True,
                )
                await expect(browser_opt_in).not_to_be_checked()
                # Native checkboxes toggle with Space; Enter submits this form.
                await focus(page, browser_opt_in)
                await page.keyboard.press("Space")
                await expect(browser_opt_in).to_be_checked()
                await activate(
                    page,
                    page.get_by_role("button", name="Check this search", exact=True),
                )
                await page.get_by_role("region", name="Search check").wait_for()
                await activate(
                    page,
                    page.get_by_role("button", name="Start search", exact=True),
                )
                await page.get_by_role(
                    "heading", name=re.compile(r"^Search [0-9a-f-]{36}$")
                ).wait_for()
                checkpoint("url_worker")
                await channel.request({"kind": "control", "action": "publish"})
                # Separate controlled browser wait: HTTP plus isolated DOM acquisitions
                # retain source spacing. Existing static/provider waits are unchanged.
                await page.get_by_text("completed", exact=True).first.wait_for(timeout=75000)
                checkpoint("evidence_review")
                # Explicit tooltip correspondence is already accepted; still save a human review.
                evidence_checkpoint("contacts")
                await open_screen(page, "Contacts")
                for address in browser_expected_addresses:
                    row = page.get_by_role("row").filter(has_text=address)
                    await expect(row).to_have_count(1)
                    evidence_checkpoint("open")
                    await activate(
                        page,
                        row.get_by_role("button", name="Check the proof", exact=True),
                    )
                    evidence_checkpoint("citation")
                    await page.get_by_role(
                        "heading", name="What the article says", exact=True
                    ).wait_for()
                    evidence_checkpoint("reason")
                    await type_text(
                        page,
                        page.get_by_label("Reason", exact=True),
                        (
                            "Inspected combined keyword citation for " + address
                            if keyword_browser
                            else "Inspected controlled tooltip citation through keyboard UI"
                        ),
                    )
                    evidence_checkpoint("save")
                    await activate(
                        page, page.get_by_role("button", name="Save decision", exact=True)
                    )
                    evidence_checkpoint("closed")
                    await page.get_by_role("dialog").wait_for(state="hidden")
                evidence_checkpoint("returned")
                await open_screen(page, "Contacts")
                for address in browser_expected_addresses:
                    await expect(page.get_by_role("row").filter(has_text=address)).to_have_count(1)
                checkpoint("export_preview")
                await open_screen(page, "Exports")
                for index in (0, 1):
                    await select_index(page, page.get_by_label(re.compile(r"^Format")), index)
                    await activate(
                        page,
                        page.get_by_role("button", name="Count contacts for this file", exact=True),
                    )
                    await page.get_by_role("region", name="What the file will hold").wait_for()
                    await activate(
                        page,
                        page.get_by_role("button", name="Create file", exact=True),
                    )
                    await (
                        page.get_by_role("row")
                        .filter(has_text=" · " + ("xlsx" if index == 0 else "csv"))
                        .wait_for()
                    )
                    await channel.request({"kind": "control", "action": "wait_exports"})
                    await activate(
                        page,
                        page.get_by_role("button", name="Refresh current view", exact=True),
                    )
                    download_seen.clear()
                    export_row = page.get_by_role("row").filter(
                        has_text=" · " + ("xlsx" if index == 0 else "csv")
                    )
                    await activate(
                        page,
                        export_row.get_by_role("button", name="Download", exact=True),
                    )
                    await asyncio.wait_for(download_seen.wait(), timeout=5)
                checkpoint("readonly_role")
                await select_index(
                    page,
                    page.get_by_role("combobox", name="Active organization", exact=True),
                    (
                        await page.get_by_role("combobox", name="Active organization", exact=True)
                        .locator("option")
                        .evaluate_all("nodes => nodes.map(node => node.value)")
                    ).index(setup["other_organization"]),
                )
                await page.get_by_role("heading", name="Synthetic tenant 1", exact=True).wait_for()
                await page.get_by_text(
                    "No searches yet. Start one to find your first authors.", exact=True
                ).wait_for()
                body = await page.locator("body").inner_text()
                if any(address in body for address in browser_expected_addresses):
                    raise RuntimeError("Browser contacts survived tenant switch")
                await open_screen(page, "Sources")
                await page.get_by_text("Your role cannot change sources.", exact=True).wait_for()
                await page.get_by_text(
                    "Not approved yet. Someone must ask for approval first.", exact=True
                ).wait_for()
                await expect(
                    page.get_by_role("combobox", name="What the sample source may read", exact=True)
                ).to_have_count(0)
                await expect(
                    page.get_by_role(
                        "button", name="Ask for approval of the sample source", exact=True
                    )
                ).to_have_count(0)
                await expect(
                    page.get_by_role("button", name="Approve the sample source", exact=True)
                ).to_have_count(0)
                await open_screen(page, "Exports")
                await page.get_by_text(
                    "Export capability is not available for this role.", exact=False
                ).wait_for()

                if context.service_workers or await page.evaluate(
                    "navigator.serviceWorker.getRegistrations().then(rows=>rows.length)"
                ):
                    raise RuntimeError("UI service workers must remain absent")

                async def browser_settled() -> None:
                    while channel.pending:
                        await asyncio.sleep(0.05)

                await asyncio.wait_for(browser_settled(), timeout=10)
                checkpoint("final_cleanup")
                print(
                    json.dumps(
                        {
                            "kind": "result",
                            "diagnostic": "synthetic-operator-ui",
                            "journey": setup["journey"],
                            "allow_browser": True,
                            "source_policy_review": True,
                            "keyboard": True,
                            "built_assets": accepted,
                            "sandbox": sandbox,
                            "network_errno": network,
                            "interfaces": interfaces,
                            "review": True,
                            "formats": ["xlsx", "csv"],
                            "tenant_switch": True,
                            "download_cancelled": True,
                        }
                    ),
                    flush=True,
                )
                await context.close()
                await browser.close()
                return
            if setup.get("journey") == "controlled_provider":
                direct_url = setup.get("direct_article_url", False)
                if type(direct_url) is not bool:
                    raise ValueError("Fixed controlled operator input required")
                expected_addresses = (
                    ("Second@example.org",)
                    if direct_url
                    else ("Second@example.org", "beta@example.org")
                )
                checkpoint("source_review")
                await open_screen(page, "Sources")
                profile = page.get_by_role(
                    "combobox", name="What the sample source may read", exact=True
                )
                await expect(profile).to_have_value("html")
                await select_index(page, profile, 1)
                await expect(profile).to_have_value("xml")
                await activate(
                    page,
                    page.get_by_role(
                        "button", name="Ask for approval of the sample source", exact=True
                    ),
                )
                await page.get_by_role(
                    "button", name="Approve the sample source", exact=True
                ).wait_for()
                # Changing an unsubmitted proposal must not alter the pending record
                # that the separate approval dialog actually authorizes.
                await select_index(page, profile, 0)
                await expect(profile).to_have_value("html")
                await activate(
                    page, page.get_by_role("button", name="Approve the sample source", exact=True)
                )
                dialog = page.get_by_role("dialog")
                await expect(dialog).to_contain_text("version 1, revision 1")
                await expect(dialog).to_contain_text("fetch_xml")
                await expect(dialog).to_contain_text(
                    '"raw_hours":0,"excerpt_days":30,"contact_days":90'
                )
                await activate(
                    page,
                    page.get_by_role(
                        "button", name="Confirm approve the sample source", exact=True
                    ),
                )
                await dialog.wait_for(state="hidden")
                checkpoint("url_plan" if direct_url else "keyword_plan")
                await open_screen(page, "New extraction")
                if direct_url:
                    await activate(
                        page, page.get_by_role("button", name="Article link", exact=True)
                    )
                    await type_text(
                        page,
                        page.get_by_label("Link to an article or a results page", exact=True),
                        "https://synthetic.publisher.example/provider-doi.xml",
                    )
                else:
                    await type_text(
                        page,
                        page.get_by_label("Topic", exact=True),
                        "Controlled provider journey",
                    )
                await activate(
                    page, page.get_by_role("button", name="Check this search", exact=True)
                )
                await page.get_by_role("region", name="Search check").wait_for()
                await activate(page, page.get_by_role("button", name="Start search", exact=True))
                await page.get_by_role(
                    "heading", name=re.compile(r"^Search [0-9a-f-]{36}$")
                ).wait_for()
                checkpoint("url_worker" if direct_url else "keyword_worker")
                await channel.request({"kind": "control", "action": "publish"})
                # Separate provider acceptance: three real acquisitions retain enforced
                # source spacing plus HTTPS/parser work. The static wait remains 8s.
                await page.get_by_text("completed", exact=True).first.wait_for(timeout=75000)
                checkpoint("evidence_review")
                await open_screen(page, "Review queue")
                for address in expected_addresses:
                    row = page.get_by_role("row").filter(has_text=address)
                    await expect(row).to_have_count(1)
                    await activate(
                        page, row.get_by_role("button", name="Check the proof", exact=True)
                    )
                    await page.get_by_role(
                        "heading", name="What the article says", exact=True
                    ).wait_for()
                    quality = page.get_by_role(
                        "region", name="How well the article was read", exact=True
                    )
                    await expect(quality).to_contain_text("Result of reading:")
                    await expect(quality).to_contain_text("does not change this")
                    await expect(quality).not_to_contain_text("article we do not note problems")
                    await type_text(
                        page,
                        page.get_by_label("Reason", exact=True),
                        "Inspected controlled XML citation through keyboard UI",
                    )
                    await activate(
                        page, page.get_by_role("button", name="Save decision", exact=True)
                    )
                    await page.get_by_role("dialog").wait_for(state="hidden")
                await open_screen(page, "Contacts")
                for address in expected_addresses:
                    await expect(page.get_by_role("row").filter(has_text=address)).to_have_count(1)
                if direct_url:
                    await expect(
                        page.get_by_role("row").filter(has_text="beta@example.org")
                    ).to_have_count(0)
                checkpoint("export_preview")
                await open_screen(page, "Exports")
                for index in (0, 1):
                    await select_index(page, page.get_by_label(re.compile(r"^Format")), index)
                    await activate(
                        page,
                        page.get_by_role("button", name="Count contacts for this file", exact=True),
                    )
                    await page.get_by_role("region", name="What the file will hold").wait_for()
                    await activate(
                        page,
                        page.get_by_role("button", name="Create file", exact=True),
                    )
                    await (
                        page.get_by_role("row")
                        .filter(has_text=" · " + ("xlsx" if index == 0 else "csv"))
                        .wait_for()
                    )
                    await channel.request({"kind": "control", "action": "wait_exports"})
                    await activate(
                        page, page.get_by_role("button", name="Refresh current view", exact=True)
                    )
                    download_seen.clear()
                    export_row = page.get_by_role("row").filter(
                        has_text=" · " + ("xlsx" if index == 0 else "csv")
                    )
                    await activate(
                        page, export_row.get_by_role("button", name="Download", exact=True)
                    )
                    await asyncio.wait_for(download_seen.wait(), timeout=5)
                checkpoint("readonly_role")
                await select_index(
                    page,
                    page.get_by_role("combobox", name="Active organization", exact=True),
                    (
                        await page.get_by_role("combobox", name="Active organization", exact=True)
                        .locator("option")
                        .evaluate_all("nodes => nodes.map(node => node.value)")
                    ).index(setup["other_organization"]),
                )
                await page.get_by_role("heading", name="Synthetic tenant 1", exact=True).wait_for()
                await page.get_by_text(
                    "No searches yet. Start one to find your first authors.", exact=True
                ).wait_for()
                body = await page.locator("body").inner_text()
                if any(address in body for address in ("Second@example.org", "beta@example.org")):
                    raise RuntimeError("Provider contacts survived tenant switch")
                await open_screen(page, "Sources")
                await page.get_by_text("Your role cannot change sources.", exact=True).wait_for()
                await page.get_by_text(
                    "Not approved yet. Someone must ask for approval first.", exact=True
                ).wait_for()
                await expect(
                    page.get_by_role("combobox", name="What the sample source may read", exact=True)
                ).to_have_count(0)
                await expect(
                    page.get_by_role(
                        "button", name="Ask for approval of the sample source", exact=True
                    )
                ).to_have_count(0)
                await expect(
                    page.get_by_role("button", name="Approve the sample source", exact=True)
                ).to_have_count(0)
                await open_screen(page, "Exports")
                await page.get_by_text(
                    "Export capability is not available for this role.", exact=False
                ).wait_for()

                if context.service_workers or await page.evaluate(
                    "navigator.serviceWorker.getRegistrations().then(rows=>rows.length)"
                ):
                    raise RuntimeError("UI service workers must remain absent")

                async def provider_settled() -> None:
                    while channel.pending:
                        await asyncio.sleep(0.05)

                await asyncio.wait_for(provider_settled(), timeout=10)
                checkpoint("final_cleanup")
                print(
                    json.dumps(
                        {
                            "kind": "result",
                            "diagnostic": "synthetic-operator-ui",
                            "journey": "controlled_provider",
                            "direct_article_url": direct_url,
                            "source_policy_review": True,
                            "keyboard": True,
                            "built_assets": accepted,
                            "sandbox": sandbox,
                            "network_errno": network,
                            "interfaces": interfaces,
                            "review": True,
                            "formats": ["xlsx", "csv"],
                            "tenant_switch": True,
                            "download_cancelled": True,
                        }
                    ),
                    flush=True,
                )
                await context.close()
                await browser.close()
                return
            checkpoint("source_review")
            # Every action below is activated or entered through keyboard events.
            await open_screen(page, "Sources")
            await expect(
                page.get_by_role("combobox", name="What the sample source may read", exact=True)
            ).to_have_value("html")
            await activate(
                page,
                page.get_by_role(
                    "button", name="Ask for approval of the sample source", exact=True
                ),
            )
            await page.get_by_role(
                "button", name="Approve the sample source", exact=True
            ).wait_for()
            await activate(
                page, page.get_by_role("button", name="Approve the sample source", exact=True)
            )
            await activate(
                page,
                page.get_by_role("button", name="Confirm approve the sample source", exact=True),
            )
            await page.get_by_text("Rules for the sample source", exact=True).wait_for()
            checkpoint("keyword_plan")
            await open_screen(page, "New extraction")
            source_select = page.get_by_label(re.compile(r"^SourceChoose a source"))
            await select_index(page, source_select, 0)
            await expect(
                page.get_by_role("button", name="Check this search", exact=True)
            ).to_be_disabled()
            await select_index(page, source_select, 1)
            await expect(source_select).to_have_value("synthetic-publisher")
            await type_text(page, page.get_by_label("Topic", exact=True), "Myocardial Infarction")
            await activate(page, page.get_by_role("button", name="Check this search", exact=True))
            await page.get_by_role("region", name="Search check").wait_for()
            if capture_enabled:
                await capture_business(page, "plan")
            await activate(page, page.get_by_role("button", name="Open this draft", exact=True))
            saved_draft = (
                await page.get_by_role(
                    "heading", name=re.compile(r"^Search [0-9a-f-]{36}$")
                ).inner_text()
            ).removeprefix("Search ")
            await activate(
                page, page.get_by_role("button", name="Back to all searches", exact=True)
            )
            await activate(
                page, page.get_by_role("button", name="Open search " + saved_draft, exact=True)
            )
            await activate(
                page, page.get_by_role("button", name="Check this saved search", exact=True)
            )
            await page.get_by_role("region", name="Validated saved draft", exact=True).wait_for()
            await activate(
                page, page.get_by_role("button", name="Start this saved search", exact=True)
            )
            await page.get_by_text("We do not know yet how many there are", exact=False).wait_for()
            keyword_job = (
                await page.get_by_role(
                    "heading", name=re.compile(r"^Search [0-9a-f-]{36}$")
                ).inner_text()
            ).removeprefix("Search ")
            assert keyword_job == saved_draft
            checkpoint("pause_resume")
            await activate(page, page.get_by_role("button", name="Pause", exact=True))
            await page.get_by_role("button", name="Resume", exact=True).wait_for()
            await activate(page, page.get_by_role("button", name="Resume", exact=True))
            await page.get_by_role("button", name="Pause", exact=True).wait_for()
            await activate(page, page.get_by_role("button", name="Stop search", exact=True))
            await page.get_by_role("dialog").wait_for()
            await page.keyboard.press("Escape")
            await page.get_by_role("dialog").wait_for(state="hidden")
            checkpoint("old_replay")
            await channel.request({"kind": "control", "action": "hold_events"})
            await channel.request({"kind": "control", "action": "wait_held"})
            await select_index(
                page,
                page.get_by_role("combobox", name="Active organization", exact=True),
                (
                    await page.get_by_role("combobox", name="Active organization", exact=True)
                    .locator("option")
                    .evaluate_all("nodes => nodes.map(node => node.value)")
                ).index(setup["other_organization"]),
            )
            await page.get_by_role("heading", name="Synthetic tenant 1", exact=True).wait_for()
            await page.get_by_text(
                "No searches yet. Start one to find your first authors.", exact=True
            ).wait_for()
            await channel.request({"kind": "control", "action": "release_contacts"})
            await select_index(
                page,
                page.get_by_role("combobox", name="Active organization", exact=True),
                (
                    await page.get_by_role("combobox", name="Active organization", exact=True)
                    .locator("option")
                    .evaluate_all("nodes => nodes.map(node => node.value)")
                ).index(setup["initial_organization"]),
            )
            await page.get_by_role("heading", name="Synthetic tenant 0", exact=True).wait_for()
            await open_screen(page, "Jobs")
            await activate(
                page, page.get_by_role("button", name="Open search " + keyword_job, exact=True)
            )
            checkpoint("keyword_worker")
            await channel.request({"kind": "control", "action": "publish"})
            await channel.request({"kind": "control", "action": "wait_jobs"})
            await activate(
                page, page.get_by_role("button", name="Refresh current view", exact=True)
            )
            await page.get_by_text("partly completed", exact=True).first.wait_for()
            await open_screen(page, "Contacts")
            await page.get_by_role("table", name="Authors and addresses").wait_for()
            checkpoint("contacts_retry")
            await page.request_gc()
            await channel.request({"kind": "control", "action": "fault_contacts"})
            await activate(
                page, page.get_by_role("button", name="Refresh current view", exact=True)
            )
            await page.get_by_text("Stale view.", exact=False).wait_for()
            await activate(
                page, page.get_by_role("button", name="Refresh current view", exact=True)
            )
            await page.get_by_text("Stale view.", exact=False).wait_for(state="hidden")
            checkpoint("evidence_review")
            await activate(
                page, page.get_by_role("button", name="Check the proof", exact=True).first
            )
            await page.get_by_role("heading", name="What the article says", exact=True).wait_for()
            quality = page.get_by_role("region", name="How well the article was read", exact=True)
            await quality.get_by_text(
                "For this kind of article we do not note problems.", exact=True
            ).wait_for()
            await expect(quality).to_contain_text(
                "A missing university or institute means we did not find it"
            )
            if capture_enabled:
                await capture_business(page, "evidence-quality")
            metadata = page.get_by_role("region", name="About the article", exact=True)
            await expect(metadata).to_contain_text("Example Research Journal")
            await expect(metadata).to_contain_text("Fingerprint of the article:")
            await expect(metadata).to_contain_text("We do not guess a missing day or month.")
            await activate(
                page,
                metadata.get_by_text("See where each detail comes from", exact=True),
            )
            await expect(metadata.get_by_role("list")).to_be_visible()
            await expect(metadata).to_contain_text("Kind of date:")
            history = page.get_by_role("region", name="Earlier decisions", exact=True)
            await expect(history).to_contain_text("first 100 decisions")
            await channel.request({"kind": "control", "action": "hold_quality"})
            await activate(
                page,
                page.get_by_role("button", name="Reload this contact", exact=True),
            )
            await channel.request({"kind": "control", "action": "wait_held"})
            await expect(quality).to_contain_text("Loading how well the article was read…")
            await expect(quality).not_to_contain_text("Result of reading:")
            await channel.request({"kind": "control", "action": "release_quality"})
            await expect(quality).to_contain_text("Result of reading:")
            await channel.request({"kind": "control", "action": "fault_quality"})
            await activate(
                page,
                page.get_by_role("button", name="Reload this contact", exact=True),
            )
            await expect(quality).to_contain_text(
                "We could not load how well the article was read."
            )
            await expect(quality).not_to_contain_text("Result of reading:")
            await activate(
                page,
                page.get_by_role("button", name="Reload this contact", exact=True),
            )
            await expect(quality).to_contain_text("Result of reading:")
            evidence_checkpoint("escape_close")
            focus_trace = await start_evidence_focus_trace(page)
            await page.keyboard.press("Escape")
            await wait_evidence_closed(page)
            restored, evidence_focus_trace = await check_evidence_focus(page, focus_trace)
            if not restored:
                raise RuntimeError("Evidence dialog did not restore keyboard focus")
            evidence_focus_observations["escape_close"] = (
                evidence_focus_trace.model_dump()
                if isinstance(evidence_focus_trace, EvidenceFocusTrace)
                else "unavailable"
            )
            await activate(
                page, page.get_by_role("button", name="Check the proof", exact=True).first
            )
            await activate(
                page,
                page.get_by_role("button", name="Reload this contact", exact=True),
            )
            await expect(quality).to_contain_text("Result of reading:")
            evidence_checkpoint("button_close")
            focus_trace = await start_evidence_focus_trace(page)
            await activate(page, page.get_by_role("button", name="Close proof", exact=True))
            await wait_evidence_closed(page)
            restored, evidence_focus_trace = await check_evidence_focus(page, focus_trace)
            if not restored:
                raise RuntimeError("Evidence dialog did not restore keyboard focus")
            evidence_focus_observations["button_close"] = (
                evidence_focus_trace.model_dump()
                if isinstance(evidence_focus_trace, EvidenceFocusTrace)
                else "unavailable"
            )
            evidence_focus_trace = None
            await activate(
                page, page.get_by_role("button", name="Check the proof", exact=True).first
            )
            await page.get_by_role("heading", name="What the article says", exact=True).wait_for()
            await type_text(
                page, page.get_by_label("Reason", exact=True), "Synthetic keyboard evidence review"
            )
            await activate(page, page.get_by_role("button", name="Save decision", exact=True))
            await page.get_by_role("dialog").wait_for(state="hidden")
            await activate(
                page, page.get_by_role("button", name="Check the proof", exact=True).first
            )
            history = page.get_by_role("region", name="Earlier decisions", exact=True)
            await expect(history).to_contain_text("Synthetic keyboard evidence review")
            await activate(page, history.locator("summary"))
            await expect(history.get_by_role("list")).to_be_visible()
            await expect(history).to_contain_text("Decision: accept")
            await expect(history).to_contain_text("made on version")
            await expect(history.locator("time").first).to_be_visible()
            await activate(page, page.get_by_role("button", name="Close proof", exact=True))
            await wait_evidence_closed(page)
            # Real retained DOI filtering, using only the authored article-a metadata.
            paper_input = page.get_by_label("Article DOI (optional)", exact=True)
            await type_text(page, paper_input, "10.9999/synthetic.article-a")
            paper_table = page.get_by_role("table", name="Authors and addresses")
            await expect(paper_table.locator("tbody tr")).to_have_count(1)
            await expect(paper_table).to_contain_text("alex.chen@example.org")
            await type_text(page, paper_input, "10.9999/absent-paper")
            await expect(
                page.get_by_text("No contacts match these choices.", exact=True)
            ).to_be_visible()
            await type_text(page, paper_input, "")
            await expect(paper_table.locator("tbody tr")).to_have_count(3)
            checkpoint("export_preview")
            await page.request_gc()
            # Explicit Review → accepted Contacts → Export; no cursor or preview travels.
            await open_screen(page, "Review queue")
            await type_text(page, paper_input, "10.9999/synthetic.article-a")
            retained_source = page.get_by_label(re.compile(r"^Found in"))
            await select_index(page, retained_source, 1)
            await expect(retained_source).to_have_value("synthetic-publisher")
            await activate(
                page,
                page.get_by_role(
                    "button", name="See confirmed contacts for these choices", exact=True
                ),
            )
            await assert_accepted_handoff(page)
            await expect(retained_source).to_have_value("synthetic-publisher")
            await expect(paper_table.locator("tbody tr")).to_have_count(1)
            await activate(
                page, page.get_by_role("button", name="Download these contacts", exact=True)
            )
            await expect(paper_input).to_have_value("10.9999/synthetic.article-a")
            await expect(retained_source).to_have_value("synthetic-publisher")
            await expect(page.get_by_role("region", name="Selection handoff")).to_contain_text(
                "Source: synthetic-publisher"
            )
            await expect(page.get_by_role("region", name="Selection handoff")).to_contain_text(
                "Confirmed contacts."
            )
            await expect(page.get_by_role("button", name="Create file", exact=True)).to_have_count(
                0
            )
            await expect(
                page.get_by_role(
                    "checkbox",
                    name="Also include unconfirmed addresses, marked as not confirmed",
                    exact=True,
                )
            ).not_to_be_checked()
            await activate(
                page,
                page.get_by_role("button", name="Count contacts for this file", exact=True),
            )
            paper_preview = page.get_by_role("region", name="What the file will hold")
            await expect(paper_preview).to_contain_text(
                "1 contacts; 1 articles in the separate list"
            )
            await expect(paper_preview).to_contain_text("Article DOI: 10.9999/synthetic.article-a")
            if capture_enabled:
                await capture_business(page, "export")
            await type_text(page, paper_input, "")
            await expect(paper_preview).not_to_be_visible()
            await activate(
                page, page.get_by_role("button", name="Count contacts for this file", exact=True)
            )
            await page.get_by_role("region", name="What the file will hold").wait_for()
            await focus(page, page.get_by_role("checkbox", name="affiliations", exact=True))
            await page.keyboard.press("Space")
            await page.get_by_role("region", name="What the file will hold").wait_for(
                state="hidden"
            )
            await activate(
                page, page.get_by_role("button", name="Count contacts for this file", exact=True)
            )
            await page.get_by_role("region", name="What the file will hold").wait_for()
            await activate(page, page.get_by_role("button", name="Create file", exact=True))
            checkpoint("export_worker")
            await channel.request({"kind": "control", "action": "wait_exports"})
            await activate(
                page, page.get_by_role("button", name="Refresh current view", exact=True)
            )
            await activate(page, page.get_by_role("button", name="Download", exact=True).first)
            await asyncio.wait_for(download_seen.wait(), timeout=5)
            checkpoint("metadata_screens")
            await page.request_gc()
            await open_screen(page, "Usage")
            await page.get_by_role("heading", name="Work done so far", exact=True).wait_for()
            await page.get_by_text("No connection tests yet.", exact=True).wait_for()
            await open_screen(page, "Audit")
            await page.get_by_role("table", name="Who did what").wait_for()
            await open_screen(page, "Settings")
            await page.get_by_role("table", name="People in this organization").wait_for()
            await page.get_by_role("heading", name="Limits and look", exact=True).wait_for()
            await type_text(
                page,
                page.get_by_label("Label shown on every page", exact=True),
                "Keyboard authored workspace",
            )
            await type_text(
                page, page.get_by_label("Label colour (such as #c2410c)", exact=True), "#123456"
            )
            await activate(
                page, page.get_by_role("button", name="Save limits and look", exact=True)
            )
            await activate(
                page,
                page.get_by_role("button", name="Confirm save limits and look", exact=True),
            )
            await page.get_by_role("dialog").wait_for(state="hidden")
            await page.get_by_text("Keyboard authored workspace", exact=True).wait_for()
            checkpoint("url_plan")
            await page.request_gc()
            replay_readiness = OutcomeReplayReadiness(setup["initial_organization"])
            observe_replay(replay_readiness)
            # A separate article URL takes the same real create/plan/worker path.
            await open_screen(page, "New extraction")
            await activate(page, page.get_by_role("button", name="Article link", exact=True))
            await type_text(
                page,
                page.get_by_label("Link to an article or a results page", exact=True),
                ORIGIN.replace("app.example.test", "synthetic.publisher.example")
                + "/no-contact.html",
            )
            await activate(page, page.get_by_role("button", name="Check this search", exact=True))
            await page.get_by_role("region", name="Search check").wait_for()
            await activate(page, page.get_by_role("button", name="Start search", exact=True))
            await channel.request({"kind": "control", "action": "wait_jobs"})
            # Refresh replaces the job view. Watch from a new state, so what the old
            # view already received can neither pass nor fail the refreshed one.
            replay_readiness = OutcomeReplayReadiness(
                setup["initial_organization"], replay_readiness.job
            )
            observe_replay(replay_readiness)
            await activate(
                page, page.get_by_role("button", name="Refresh current view", exact=True)
            )
            checkpoint("url_worker")
            outcome_checkpoint("outcomes_actual_replay")
            # Share the original ten-second visibility budget with replay/render readiness.
            proof, rendered_opener = await wait_outcome_replay(
                page, replay_readiness, replay_changed
            )
            outcome_checkpoint("outcomes_actual_modal")
            outcome_region = page.get_by_role("region", name="Articles read", exact=True)
            opener = outcome_region.get_by_role("button", name="See reading details", exact=True)
            trace = await start_observation_trace(opener)
            observation_dialog = page.get_by_role("dialog", name="Reading details", exact=True)
            quality_failed = False
            try:
                await focus(page, opener)
                await require_outcome_render(page, replay_readiness, proof, rendered_opener)
                await page.keyboard.press("Enter")
                outcome_checkpoint("outcomes_actual_quality")
                await expect(observation_dialog).to_contain_text("Result of reading: no contact")
                await require_outcome_render(page, replay_readiness, proof, rendered_opener)
            except AssertionError:
                quality_failed = outcome_phase == "outcomes_actual_quality"
                raise
            finally:
                captured = await finish_observation_trace(trace)
                if quality_failed:
                    observation_trace = captured
            outcome_checkpoint("outcomes_actual_initial_focus")
            await expect(
                observation_dialog.get_by_role("button", name="Close reading details", exact=True)
            ).to_be_focused()
            outcome_checkpoint("outcomes_actual_escape")
            await page.keyboard.press("Escape")
            await expect(observation_dialog).not_to_be_visible()
            await expect(opener).to_be_focused()
            await rendered_opener.dispose()
            observe_replay(None)
            outcome_checkpoint("outcomes_actual_filter_preview")
            actual_job = (
                await page.get_by_role(
                    "heading", name=re.compile(r"^Search [0-9a-f-]{36}$")
                ).inner_text()
            ).removeprefix("Search ")
            actual_cell = outcome_region.get_by_role(
                "table", name="Articles in this search"
            ).locator("tbody tr td:first-child")
            actual_item = re.search(r"Article ID: ([0-9a-f-]{36})", await actual_cell.inner_text())
            assert actual_item is not None
            presence_select = outcome_region.get_by_role(
                "combobox", name="Articles to show", exact=True
            )
            await select_index(page, presence_select, 1)
            await expect(outcome_region).to_contain_text("Page 1: 0 articles read")
            await select_index(page, presence_select, 2)
            await expect(outcome_region).to_contain_text("Page 1: 1 articles read")
            await activate(
                page,
                outcome_region.get_by_role("button", name="Contacts for this article", exact=True),
            )
            await expect(
                page.get_by_label("Article ID (optional, needs a search ID)", exact=True)
            ).to_have_value(actual_item.group(1))
            await expect(
                page.get_by_text("No contacts match these choices.", exact=True)
            ).to_be_visible()
            # Empty accepted Contacts still carries the exact selector, not an unfiltered fallback.
            await activate(
                page, page.get_by_role("button", name="Download these contacts", exact=True)
            )
            await expect(
                page.get_by_label("Search ID (leave empty for all searches)", exact=True)
            ).to_have_value(actual_job)
            await expect(
                page.get_by_label("Article ID (optional, needs a search ID)", exact=True)
            ).to_have_value(actual_item.group(1))
            export_presence = page.get_by_role("combobox", name="Articles to show", exact=True)
            await select_index(page, export_presence, 2)
            await activate(
                page,
                page.get_by_role("button", name="Count contacts for this file", exact=True),
            )
            filtered_preview = page.get_by_role("region", name="What the file will hold")
            await expect(filtered_preview).to_contain_text(
                "0 contacts; 1 articles in the separate list"
            )
            await expect(filtered_preview).to_contain_text(
                actual_job + " / " + actual_item.group(1)
            )
            await expect(filtered_preview).to_contain_text("(this does not change the contacts)")
            await select_index(page, export_presence, 3)
            await expect(filtered_preview).not_to_be_visible()
            await activate(
                page,
                page.get_by_role("button", name="Count contacts for this file", exact=True),
            )
            await expect(filtered_preview).to_contain_text(
                "0 contacts; 0 articles in the separate list"
            )
            await type_text(
                page,
                page.get_by_label("Search ID (leave empty for all searches)", exact=True),
                "",
            )
            await expect(
                page.get_by_label("Article ID (optional, needs a search ID)", exact=True)
            ).to_have_value("")
            await expect(filtered_preview).not_to_be_visible()
            await open_screen(page, "Jobs")
            await select_index(
                page,
                outcome_region.get_by_role("combobox", name="Articles to show", exact=True),
                0,
            )
            await authored_outcome_paging(
                page,
                str(setup["initial_organization"]),
                outcome_checkpoint,
                observe_replay,
                replay_changed,
            )
            await prove_delayed_outcome_replay(
                page,
                str(setup["initial_organization"]),
                actual_job,
                observe_replay,
                replay_changed,
                outcome_checkpoint,
            )
            await open_screen(page, "Contacts")
            await authored_contact_request_ownership(page, outcome_checkpoint)
            await type_text(
                page,
                page.get_by_label("Search contacts", exact=True),
                "no-such-observed-person",
            )
            checkpoint("empty_contacts")
            await page.request_gc()
            await page.get_by_text("No contacts match these choices.", exact=True).wait_for()
            await type_text(page, page.get_by_label("Search contacts", exact=True), "")
            await page.get_by_role("table", name="Authors and addresses").wait_for()
            old_address = (
                await page.get_by_role("table", name="Authors and addresses")
                .locator("tbody tr")
                .first.locator("td")
                .nth(2)
                .inner_text()
            ).splitlines()[0]
            checkpoint("old_contact_response")
            await channel.request({"kind": "control", "action": "hold_contacts"})
            await activate(
                page, page.get_by_role("button", name="Refresh current view", exact=True)
            )
            await channel.request({"kind": "control", "action": "wait_held"})
            await select_index(
                page,
                page.get_by_role("combobox", name="Active organization", exact=True),
                (
                    await page.get_by_role("combobox", name="Active organization", exact=True)
                    .locator("option")
                    .evaluate_all("nodes => nodes.map(node => node.value)")
                ).index(setup["other_organization"]),
            )
            await channel.request({"kind": "control", "action": "release_contacts"})
            await page.get_by_role("heading", name="Synthetic tenant 1", exact=True).wait_for()
            await page.get_by_text(
                "No searches yet. Start one to find your first authors.", exact=True
            ).wait_for()
            if old_address in await page.locator("body").inner_text():
                raise RuntimeError("Previous organization results survived switch")
            await open_screen(page, "Exports")
            checkpoint("readonly_role")
            await page.get_by_text(
                "Export capability is not available for this role.", exact=False
            ).wait_for()
            if context.service_workers or await page.evaluate(
                "navigator.serviceWorker.getRegistrations().then(rows=>rows.length)"
            ):
                raise RuntimeError("UI service workers must remain absent")

            await asyncio.wait_for(settled_requests(), timeout=10)
            if old_address in await page.locator("body").inner_text():
                raise RuntimeError("Late previous-tenant response survived switch")
            await open_screen(page, "Settings")
            await page.get_by_text(
                "Only an owner can change these settings.", exact=True
            ).wait_for()
            if await page.get_by_role(
                "button", name="Save limits and look", exact=True
            ).is_enabled():
                raise RuntimeError("Read-only tenant configuration edit was enabled")
            if "Keyboard authored workspace" in await page.locator("body").inner_text():
                raise RuntimeError("Previous organization branding survived switch")
            # Exercise the existing management action only after the preceding
            # retained-data journeys: suppression intentionally fences matching data.
            await channel.request({"kind": "control", "action": "verify_retained"})
            await asyncio.wait_for(settled_requests(), timeout=10)
            if channel.request_limit_refused:
                raise RuntimeError("UI diagnostic request cap exceeded")
            checkpoint("final_cleanup")
            print(
                json.dumps(
                    {
                        "kind": "result",
                        "diagnostic": "synthetic-operator-ui",
                        "journey": "operator_core",
                        "target_job": actual_job,
                        "request_count": channel.identifier,
                        "keyboard": True,
                        "built_assets": accepted,
                        "sandbox": sandbox,
                        "network_errno": network,
                        "interfaces": interfaces,
                        "api_statuses": api_statuses,
                        "keyword_partial": True,
                        "url_no_contact": True,
                        "actual_zero_contact_quality_dialog": True,
                        "actual_terminal_replay_render_ready": True,
                        "delayed_terminal_replay_render_proof": True,
                        "authored_127_outcome_paging": True,
                        "review": True,
                        "pause_resume_cancel_dismiss": True,
                        "dialog_focus_restore": True,
                        "evidence_focus_observations": evidence_focus_observations,
                        "configuration_keyboard": True,
                        "branding_scope_clear": True,
                        "optional_field_preview": True,
                        "usage_audit_settings": True,
                        "download_cancelled": True,
                        "org_switch": True,
                        "readonly_role": True,
                        "stale_network_retry": True,
                        "late_old_response_refused": True,
                        "late_old_replay_refused": True,
                    }
                ),
                flush=True,
            )
            await context.close()
            await browser.close()
    except Exception as error:
        name = type(error).__name__
        handoff = handoff_trace if stage == "export_preview" else None
        browser_failure = browser_failure_capture.result(error)
        # Report before cancelling the owned stdin reader: its executor shutdown awaits host EOF.
        print(
            json.dumps(
                {
                    "kind": "failure",
                    "stage": stage,
                    "error": name if name in ERRORS else "UnexpectedError",
                    "reason": failure_reason(error),
                    **(
                        {"browser_failure_trace": browser_failure.model_dump()}
                        if browser_failure is not None
                        else {}
                    ),
                    **(
                        {
                            "handoff_trace": handoff.model_dump()
                            if isinstance(handoff, HandoffTrace)
                            else handoff
                        }
                        if handoff is not None
                        else {}
                    ),
                    **(
                        {"export_assertion_line": export_assertion_line(error)}
                        if stage == "export_preview" and type(error) is AssertionError
                        else {}
                    ),
                    **({"outcome_phase": outcome_phase} if outcome_phase is not None else {}),
                    **(
                        {"job_deletion_phase": deletion_phase}
                        if stage == "job_deletion" and deletion_phase is not None
                        else {}
                    ),
                    **(
                        {"job_deletion_dialog_state": deletion_dialog_state}
                        if deletion_dialog_state is not None
                        else {}
                    ),
                    **(
                        {"job_deletion_receipt_state": deletion_receipt_state}
                        if deletion_receipt_state is not None
                        else {}
                    ),
                    **(
                        {"contact_suppression_phase": suppression_phase}
                        if stage == "contact_suppression" and suppression_phase is not None
                        else {}
                    ),
                    **(
                        {
                            "observation_trace": observation_trace.model_dump()
                            if isinstance(observation_trace, ObservationTrace)
                            else observation_trace
                        }
                        if observation_trace is not None
                        else {}
                    ),
                    **(
                        {
                            "evidence_focus_trace": evidence_focus_trace.model_dump()
                            if isinstance(evidence_focus_trace, EvidenceFocusTrace)
                            else evidence_focus_trace
                        }
                        if failure_reason(error) == "dialog_focus_restore"
                        else {}
                    ),
                    **({"evidence_phase": evidence_phase} if evidence_phase is not None else {}),
                    **(
                        {
                            "focus_exhaustion": focus_exhaustion.model_dump()
                            if isinstance(focus_exhaustion, FocusExhaustion)
                            else focus_exhaustion
                        }
                        if failure_reason(error) == "keyboard_focus"
                        else {}
                    ),
                    "api_statuses": api_statuses,
                }
            ),
            flush=True,
        )
        raise
    finally:
        receiver.cancel()
        await asyncio.gather(receiver, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
