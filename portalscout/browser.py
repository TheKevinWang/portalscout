"""Public-page checks using Zendriver and Chrome."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from inspect import signature
import logging
from pathlib import Path
import re
from urllib.parse import urlsplit

from .core import Observation, classify, source_url


SETTLE_SECONDS = 1.5
CLEANUP_TIMEOUT = 5


async def visible_inputs(tab, nodes, cdp) -> list[dict[str, str]]:
    inputs = []
    for node in nodes:
        if (
            node.ignored
            or not node.role
            or node.role.value not in {"textbox", "searchbox"}
            or not node.backend_dom_node_id
        ):
            continue
        element = await tab.send(
            cdp.dom.describe_node(backend_node_id=node.backend_dom_node_id)
        )
        if element.node_name.lower() != "input":
            continue
        values = element.attributes or []
        selected = {
            key: value
            for key, value in zip(values[::2], values[1::2])
            if key
            in {"type", "id", "name", "placeholder", "aria-label", "autocomplete"}
        }
        selected["accessible_name"] = (
            str(node.name.value) if node.name and node.name.value else ""
        )
        inputs.append(selected)
    return inputs


async def finish_trace(browser, tab) -> None:
    try:
        async with asyncio.timeout(CLEANUP_TIMEOUT):
            async with browser.trace_action(
                tab_=tab,
                class_name="Page",
                method_name="content",
                params={},
                title="Read public sign-in page",
                page_id=str(tab.target_id),
            ):
                await tab.get_content()
    except Exception as error:
        logging.warning("Final trace snapshot failed (%s)", type(error).__name__)
    finally:
        try:
            await asyncio.wait_for(
                browser.stop_playwright_trace(archive=True), CLEANUP_TIMEOUT
            )
        except Exception as error:
            logging.warning(
                "Diagnostic trace could not be completed (%s)", type(error).__name__
            )


@dataclass
class Options:
    timeout: float = 30
    delay: float = 2
    cdp: str | None = None
    keep_open: bool = False
    trace_dir: Path | None = None
    proxy: str | None = None
    workers: int = 1

    def __post_init__(self) -> None:
        if self.workers < 1:
            raise ValueError("--workers must be a positive integer")
        if self.trace_dir is not None and self.workers > 1:
            raise ValueError(
                "--trace-dir requires one worker because the browser shares a trace recorder"
            )


async def inspect_candidate(
    browser,
    url: str,
    timeout: float,
    keep_open: bool = False,
    trace_dir: Path | None = None,
) -> dict:
    from zendriver import cdp

    tab = None
    latest = None
    history = []
    responses = {}
    tracing = False

    # Async handlers also avoid the shared event variable in upstream 0.16's
    # thread dispatch for synchronous callbacks.
    async def on_navigation(event, _connection=None):
        if event.frame.parent_id is None:
            location = source_url(event.frame.url)
            if location not in history and location != "about:blank":
                history.append(location)

    async def on_response(event, _connection=None):
        if event.type_ == cdp.network.ResourceType.DOCUMENT:
            responses[source_url(event.response.url)] = int(event.response.status)

    try:
        async with asyncio.timeout(timeout):
            tab = await browser.get("about:blank", new_tab=True)
            if trace_dir:
                trace_dir.mkdir(parents=True, exist_ok=True)
                name = datetime.now(timezone.utc).strftime(
                    "portalscout-%Y%m%dT%H%M%S-%f"
                )
                await browser.start_playwright_trace(
                    traces_dir=trace_dir, name=name, tab=tab
                )
                tracing = True
            tab.add_handler(cdp.page.FrameNavigated, on_navigation)
            tab.add_handler(cdp.network.ResponseReceived, on_response)
            await tab.send(cdp.network.enable())
            await tab.send(cdp.page.enable())
            await tab.get(url)
            previous = None
            stable_since = asyncio.get_running_loop().time()
            while True:
                try:
                    frame = await tab.send(cdp.page.get_frame_tree())
                    nodes = await tab.send(cdp.accessibility.get_full_ax_tree())
                    html = await tab.get_content()
                    inputs = await visible_inputs(tab, nodes, cdp)
                    after = await tab.send(cdp.page.get_frame_tree())
                    if frame.frame.url != after.frame.url:
                        latest = None
                        previous = None
                        await asyncio.sleep(0.75)
                        continue
                    text = "\n".join(
                        str(node.name.value)
                        for node in nodes
                        if (
                            not node.ignored
                            and node.name
                            and node.name.value
                            and node.role
                            and node.role.value
                            in {
                                "StaticText",
                                "heading",
                                "button",
                                "textbox",
                                "searchbox",
                                "image",
                                "img",
                            }
                        )
                    )
                    latest = classify(
                        Observation(
                            frame.frame.url,
                            html,
                            text,
                            responses.get(source_url(frame.frame.url)),
                            bool(inputs),
                            inputs,
                        )
                    )
                    fingerprint = (
                        latest["final_url"],
                        latest["status"],
                        text,
                        latest["organization"],
                    )
                    now = asyncio.get_running_loop().time()
                    if fingerprint != previous:
                        stable_since = now
                    if now - stable_since >= SETTLE_SECONDS and (
                        latest["status"] != "unknown"
                        or "not enabled" in latest["reason"]
                        or "blocked" in latest["reason"]
                    ):
                        break
                    previous = fingerprint
                except Exception as error:
                    # Navigation can replace the document between the protocol reads.
                    if type(error).__name__ != "ProtocolException":
                        raise
                    latest = None
                    previous = None
                await asyncio.sleep(0.75)
    except TimeoutError:
        if latest is None:
            latest = {
                "status": "error",
                "reason": "Timed out before a document could be read",
            }
        latest["timed_out"] = True
    except Exception as error:
        network_code = re.search(r"(?:net::)?ERR_[A-Z_]+", str(error))
        detail = network_code.group() if network_code else type(error).__name__
        latest = {"status": "error", "reason": f"Page inspection failed ({detail})"}
    finally:
        try:
            if tracing:
                await finish_trace(browser, tab)
        finally:
            if tab is not None and not keep_open:
                with suppress(Exception):
                    await asyncio.wait_for(tab.close(), CLEANUP_TIMEOUT)
    latest["redirects"] = history
    return latest


async def scan(candidates, options: Options):
    """Yield one timestamped observation per normalized candidate."""
    try:
        import zendriver
    except ImportError as error:
        raise RuntimeError(
            "Install PortalScout and its dependencies with pip install -e ."
        ) from error

    if options.trace_dir and not hasattr(zendriver.Browser, "start_playwright_trace"):
        raise ValueError(
            "--trace-dir requires a Zendriver build with Playwright trace support"
        )
    kwargs = {"headless": True, "browser": "chrome"}
    if options.cdp:
        endpoint = urlsplit(options.cdp)
        if (
            endpoint.scheme != "http"
            or not endpoint.hostname
            or not endpoint.port
            or endpoint.username
            or endpoint.password
            or endpoint.path not in ("", "/")
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError("--cdp requires an HTTP debugging endpoint with a port")
        kwargs.update(host=endpoint.hostname, port=endpoint.port)
    if options.proxy:
        if "browser_proxy" in signature(zendriver.Config).parameters:
            kwargs["browser_proxy"] = options.proxy
        else:
            if options.cdp:
                raise ValueError(
                    "Configure the proxy on Chrome before attaching with --cdp"
                )
            proxy = urlsplit(options.proxy)
            if (
                proxy.scheme not in {"http", "https", "socks4", "socks5"}
                or not re.fullmatch(r"[a-zA-Z0-9_.:-]+", proxy.hostname or "")
                or not proxy.port
                or proxy.username is not None
                or proxy.path not in ("", "/")
                or proxy.query
                or proxy.fragment
            ):
                raise ValueError(
                    "Public Zendriver requires an unauthenticated proxy URL with a port"
                )
            kwargs["browser_args"] = [
                f"--proxy-server={proxy.scheme}://{proxy.netloc}",
                "--proxy-bypass-list=<-loopback>",
            ]
    if options.workers > 1 and not options.cdp:
        browser_args = kwargs.setdefault("browser_args", [])
        browser_args.append("--disable-background-timer-throttling")
    browser = await asyncio.wait_for(zendriver.start(**kwargs), timeout=options.timeout)

    async def check_candidate(candidate, url, delay=0):
        if delay:
            await asyncio.sleep(delay)
        result = await inspect_candidate(
            browser, url, options.timeout, options.keep_open, options.trace_dir
        )
        return {
            "candidate": candidate,
            "start_url": url,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            **result,
        }

    pending = set()
    try:
        remaining = iter(candidates)
        for _, (candidate, url) in zip(range(options.workers), remaining):
            pending.add(asyncio.create_task(check_candidate(candidate, url)))
        while pending:
            completed, _ = await asyncio.wait(
                pending, return_when=asyncio.FIRST_COMPLETED
            )
            for task in completed:
                row = task.result()
                pending.remove(task)
                yield row
                next_candidate = next(remaining, None)
                if next_candidate is not None:
                    pending.add(
                        asyncio.create_task(
                            check_candidate(*next_candidate, delay=options.delay)
                        )
                    )
    finally:
        try:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        finally:
            await asyncio.wait_for(browser.stop(), CLEANUP_TIMEOUT)
