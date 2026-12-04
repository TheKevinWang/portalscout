# PortalScout

PortalScout helps you find a company's AWS single sign-on (SSO) start URL. Give it a list of possible addresses and it shows which ones reach a sign-in page and what that page says about the organization. 

Use your cloud recon tool to collect candidate aliases or subdomains. AWS Builder ID also uses an `awsapps.com` address and loaded successfully (HTTP 200) in the example below. PortalScout opens each distinct candidate in Chrome using zendriver and follows redirects to check whether it reaches an AWS IAM Identity Center sign-in form. The JSON Lines report includes the outcome and any organization name or domain it can infer, with the source URL and evidence for each inference.

## Check a candidate list

Save one alias, AWS hostname, or commercial AWS start URL per line in `candidates.txt`. This example pairs a university candidate with a comparison entry.

```text
uw-madison-dlt3
view.awsapps.com
```

With Chrome installed, install PortalScout and run the checker. The standard install uses public Zendriver. [Setup and CLI guide](CLI.md)

```sh
python -m pip install -e .
python -m portalscout --input candidates.txt --workers 2 --output results.jsonl
```

Set `--workers` (or `--threads`) to check several candidates at once in separate Chrome tabs. The default is one worker. Parallel results can appear out of input order.

These are selected fields from the recorded JSON Lines report.

```jsonl
{"start_url":"https://uw-madison-dlt3.awsapps.com/start/","status":"valid","page_title":"University of Wisconsin-Madison Login","organization":{"identity_provider_host":"login.wisc.edu","identification":{"name":{"value":"University of Wisconsin-Madison"},"domain":{"value":"wisc.edu"}}}}
{"start_url":"https://view.awsapps.com/start/","http_status":200,"status":"other_service","reason":"The hostname is the documented AWS Builder ID endpoint"}
```

The university name came from the sign-in title and the domain from the sign-in hostname. PortalScout marks attribution as `unverified`. UW–Madison's IT guide independently lists this URL for its UW3 production organization. [UW–Madison IT guide](https://kb.wisc.edu/page.php?id=129991)
