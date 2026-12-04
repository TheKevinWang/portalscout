# PortalScout CLI guide

## Install and run

Use Python 3.11 or newer and Chrome. From the PortalScout checkout, install the project into your Python environment. This installs Zendriver from PyPI. [Zendriver on PyPI](https://pypi.org/project/zendriver/)

```powershell
python -m pip install -e .
python -m portalscout --input candidates.txt --output results.jsonl
```

To use a custom Zendriver checkout, install it alongside PortalScout in a separate Python environment. Both environments run the same PortalScout source.

```powershell
python -m pip install -e 'C:/path/to/zendriver' -e .
```

Pass a browser proxy URL with `--proxy` or set `PORTALSCOUT_PROXY`. A custom Zendriver build may require a proxy when launching Chrome. With public Zendriver, PortalScout passes an unauthenticated HTTP, HTTPS, SOCKS4, or SOCKS5 proxy with an explicit port to the Chrome process it launches. For an existing Chrome session, configure its proxy when starting Chrome and leave `--proxy` and `PORTALSCOUT_PROXY` unset when attaching with public Zendriver.

```powershell
python -m portalscout --input candidates.txt --proxy socks5://127.0.0.1:9050 --output results.jsonl
```

Replace the proxy address with your own. Run `python -m portalscout --help` for the available options. Installing the package also provides the `portalscout` command.

## Supply candidates

Export an exact list from your cloud recon tool, with one alias, AWS portal hostname, or start URL per line in a UTF-8 file. PortalScout accepts the classic `*.awsapps.com/start/` form and the commercial regional portal forms. A bare alias is expanded to the classic form. Candidate URLs are normalized to the portal entry address and checked once per distinct URL. Blank lines and lines beginning with `#` are skipped. [AWS access portal URL formats](https://docs.aws.amazon.com/singlesignon/latest/userguide/multi-region-workforce-access.html)

Pass names as positional arguments, use `--input FILE`, or pipe the list to `--input -`. You can combine positional arguments and file input.

```powershell
Get-Content candidates.txt | python -m portalscout --input -
```

Each candidate gets a fresh browser tab. Set `--workers` or `--threads` to check several candidates at once in the same Chrome session. The default is one worker. The deadline defaults to 30 seconds per candidate, and each worker waits two seconds after a check before starting its next candidate. Adjust these with `--timeout` and `--delay`.

```powershell
python -m portalscout --input candidates.txt --workers 4 --output results.jsonl
```

## Read the report

PortalScout writes JSON Lines, with one complete JSON object per line. `--output` creates a new UTF-8 file and preserves existing files. Without it, records go to standard output. The status summary goes to standard error. Each completed record is flushed immediately. With multiple workers, results can appear out of input order.

| Status | Meaning |
| --- | --- |
| `valid` | Chrome reached a recognizable, rendered public sign-in form. |
| `invalid` | The page explicitly reported that the organization, directory, or start URL could not be found. |
| `unknown` | The page was inconclusive, such as a generic shell, access block, disabled application, or incomplete redirect. |
| `other_service` | The page identifies AWS Builder ID or matches its documented endpoint. |
| `error` | Navigation or transport failed, or the deadline elapsed before Chrome could read a document. |
| `invalid_input` | The supplied value was outside the supported candidate formats. |

Browser records include `start_url`, `status`, `reason`, `checked_at` in UTC, and the observed final URL, navigation locations, page title, and HTTP status when available. Recorded URL fields omit query strings and fragments. A record with `timed_out: true` retains the last readable page when available. Standard-output JSON escapes non-ASCII characters for use with non-UTF-8 pipes.

For valid portals, `organization.identification` selects a likely name and domain when the evidence supports them. A name can come from visible branding or the sign-in title. A domain can come from an example address in a visible login field or, when a name is selected, the registrable part of the sign-in hostname. Shared providers and hosted suffixes are excluded from domain selection. The domain can differ from the organization's website.

Each selected field includes the value, source URL, extraction method, and evidence. The saved UW–Madison result, for example, includes this name clue. [Example output](README.md#check-a-candidate-list)

```json
{
  "value": "University of Wisconsin-Madison",
  "source_url": "https://login.wisc.edu/idp/profile/SAML2/POST/SSO",
  "method": "page_title",
  "evidence": "University of Wisconsin-Madison Login"
}
```

| Identification status | Meaning |
| --- | --- |
| `identified` | Both name and domain were selected. |
| `partial` | One field was selected. |
| `unresolved` | Both fields are empty. |
| `ambiguous` | Conflicting clues prevented selection of at least one field. |
| `not_evaluated` | The browser observation was classified outside `valid`. |

Unselected fields are `null`. The `names` and `domains` arrays retain observed branding, title, and email clues. Reports also include the identity-provider hostname and public Microsoft tenant ID when observed. Attribution remains `unverified`. For independent corroboration, compare the exact start URL with an organization-published IT guide or owner-provided portal inventory.

Exit codes are `0` for a completed run with no transport errors or malformed inputs, `1` when those errors occur, `2` for usage or setup failure, and `130` for interruption. An `invalid` or `unknown` observation can be part of a successful run.

## Diagnose a run

To leave result tabs open in an existing Chrome debugging session, add its HTTP endpoint with `--cdp` and pass `--keep-open`. With a Zendriver build that supports Playwright traces, use one worker and add `--trace-dir .artifacts/debug` to save one trace per candidate. Trace snapshots can contain transient authentication parameters. Keep them local.

For parallel checks, PortalScout disables Chrome's background timer throttling on browsers it launches so delayed sign-in content can load in each tab. When attaching with `--cdp`, set `--disable-background-timer-throttling` when launching Chrome. [Chrome background timer behavior](https://developer.chrome.com/blog/background_tabs/#opt-outs)

```powershell
python -m portalscout --input candidates.txt --cdp http://127.0.0.1:9222 --keep-open
```

Within the candidate deadline, the browser waits for conclusive observations to stay stable for 1.5 seconds. It uses Chrome's accessibility tree to identify rendered credential fields. Diagnostic snapshots, trace finalization, tab closure, and browser shutdown each have a five-second cleanup wait limit.
