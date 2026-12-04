"""Normalize candidates and interpret public, rendered sign-in pages."""

from dataclasses import dataclass
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit, urlunsplit

from tldextract import TLDExtract


ALIAS = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
REGIONAL = re.compile(
    r"ssoins-[a-z0-9-]+(?:\.[a-z0-9-]+\.portal\.amazonaws\.com"
    r"|\.portal\.[a-z0-9-]+\.app\.aws)\Z"
)
MISSING_PORTAL = re.compile(
    r"(?:could(?:n['\u2019]t| not)|cannot|can['\u2019]t|unable to) find (?:your |the |this )?"
    r"(?:organization|organisation|directory)|"
    r"(?:organization|organisation|directory) (?:does not exist|not found)|"
    r"invalid (?:start url|portal url)",
    re.IGNORECASE,
)
BRAND_IDS = {
    "boilerplatetext",
    "idboilerplatetext",
    "idtd_footer",
    "companyname",
    "organizationname",
}
GENERIC_BRANDS = {
    "microsoft",
    "amazon",
    "amazon web services",
    "aws",
    "sign in",
    "welcome",
    "organization banner logo",
    "company logo",
    "logo",
    "amazon workdocs",
    "aws access portal",
    "aws builder id",
    "google",
    "okta",
    "onelogin",
    "microsoft entra id",
    "your account",
    "your organization",
    "single sign-on",
    "single sign on",
    "sso",
    "web login service",
    "need help",
    "trouble logging in",
    "trouble signing in",
    "sign-in options",
}
EXAMPLE_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "contoso.com",
    "domain.com",
    "company.com",
    "yourcompany.com",
    "your-company.com",
}
SHARED_DOMAINS = {
    "amazon.com",
    "amazonaws.com",
    "app.aws",
    "auth0.com",
    "awsapps.com",
    "cloudflareaccess.com",
    "duosecurity.com",
    "gmail.com",
    "google.com",
    "hotmail.com",
    "icloud.com",
    "live.com",
    "login.gov",
    "microsoft.com",
    "microsoftonline.com",
    "microsoftonline.us",
    "okta.com",
    "okta-emea.com",
    "okta-gov.com",
    "oktapreview.com",
    "onelogin.com",
    "onmicrosoft.com",
    "outlook.com",
    "pingone.com",
    "pingone.eu",
    "signin.aws",
    "yahoo.com",
}
EMAIL_DOMAIN = re.compile(r"[\w.+-]+@([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.IGNORECASE)
PUBLIC_SUFFIX = TLDExtract(
    suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
)
VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}


def normalize_candidate(value: str) -> str:
    """Accept one exact alias, AWS hostname, or commercial portal URL."""
    value = value.strip()
    if not value:
        raise ValueError("Candidate is empty")
    if ALIAS.fullmatch(value.lower()):
        return f"https://{value.lower()}.awsapps.com/start/"
    parsed = urlsplit(value if "://" in value else "https://" + value)
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.port is not None
    ):
        raise ValueError("Use an HTTPS AWS portal URL without credentials or a port")
    hostname = (parsed.hostname or "").lower()
    if hostname.endswith(".awsapps.com") and ALIAS.fullmatch(hostname[:-12]):
        if parsed.path not in ("", "/", "/start", "/start/"):
            raise ValueError("Classic portals use /start/")
        return f"https://{hostname}/start/"
    if REGIONAL.fullmatch(hostname) and parsed.path in ("", "/"):
        return f"https://{hostname}/"
    raise ValueError("Use an AWS alias or a documented commercial AWS portal URL")


def source_url(value: str) -> str:
    """Remove transient authentication parameters from a recorded source."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return "(malformed URL)"
    return urlunsplit(
        (parsed.scheme, parsed.netloc.rsplit("@", 1)[-1], parsed.path, "", "")
    )


class SignInHTML(HTMLParser):
    """Read selected public labels and form attributes from the rendered DOM."""

    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.title = []
        self.inputs = []
        self.brands = []
        self.brand_blocks = []
        self.feed(html)
        self.brands.extend(" ".join(parts) for parts in self.brand_blocks)

    def handle_starttag(self, tag, attrs):
        attributes = {name: value or "" for name, value in attrs}
        hidden = (
            any(frame[1] for frame in self.stack)
            or tag in {"script", "style", "noscript", "template"}
            or "hidden" in attributes
            or attributes.get("aria-hidden") == "true"
            or bool(
                re.search(
                    r"display\s*:\s*none|visibility\s*:\s*hidden",
                    attributes.get("style", ""),
                    re.I,
                )
            )
        )
        brand = [] if attributes.get("id", "").lower() in BRAND_IDS else None
        if brand is not None and not hidden:
            self.brand_blocks.append(brand)
        if (
            not hidden
            and tag == "input"
            and attributes.get("type", "text").lower() != "hidden"
        ):
            self.inputs.append(attributes)
        if not hidden and tag == "img" and attributes.get("alt"):
            self.brands.append(attributes["alt"])
        if tag not in VOID_TAGS:
            self.stack.append((tag, hidden, brand))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, text):
        if any(frame[0] == "title" for frame in self.stack):
            self.title.append(text)
        if not any(frame[1] for frame in self.stack):
            for frame in self.stack:
                if frame[2] is not None:
                    frame[2].append(text)


@dataclass
class Observation:
    url: str
    html: str
    text: str
    status_code: int | None = None
    form_visible: bool = False
    visible_inputs: list[dict[str, str]] | None = None


def credential_input(attributes: dict[str, str]) -> bool:
    input_type = attributes.get("type", "text").lower()
    if input_type in {"email", "password"}:
        return True
    if input_type != "text":
        return False
    labels = " ".join(
        attributes.get(key, "")
        for key in (
            "name",
            "id",
            "placeholder",
            "aria-label",
            "autocomplete",
            "accessible_name",
        )
    )
    return bool(
        re.search(r"user.?name|loginfmt|e.?mail|someone@|account", labels, re.I)
    )


def organization_clues(page: SignInHTML, observation: Observation) -> dict:
    source = source_url(observation.url)
    host = urlsplit(observation.url).hostname or ""
    visible_text = " ".join(observation.text.split())
    names = {}
    for label in dict.fromkeys(" ".join(text.split()) for text in page.brands):
        # A branding string is evidence only if users can also see it.
        if (
            label.casefold() not in GENERIC_BRANDS
            and "?" not in label
            and 2 < len(label) <= 160
            and label in visible_text
        ):
            names.setdefault(
                label.casefold(),
                {
                    "value": label,
                    "source_url": source,
                    "method": "sign_in_branding",
                    "evidence": label,
                },
            )
    title = " ".join("".join(page.title).split())
    title_match = re.fullmatch(
        r"(?:Web Login Service|Sign in|Log in|Login)\s*[-\u2013\u2014|]\s*(.+)",
        title,
        re.I,
    ) or re.fullmatch(r"(.+?)\s+(?:Login|Sign[- ]in)", title, re.I)
    if title_match:
        name = title_match.group(1).strip()
        if (
            2 < len(name) <= 160
            and name.casefold() not in GENERIC_BRANDS
            and name.casefold() not in names
        ):
            names[name.casefold()] = {
                "value": name,
                "source_url": source,
                "method": "page_title",
                "evidence": title,
            }
    inputs = (
        observation.visible_inputs
        if observation.visible_inputs is not None
        else page.inputs
    )
    domains = {}
    for item in inputs:
        if not credential_input(item):
            continue
        for match in EMAIL_DOMAIN.finditer(item.get("placeholder", "")):
            domain = match[1].lower()
            if domain not in EXAMPLE_DOMAINS:
                domains.setdefault(domain, match[0])
    result = {
        "names": list(names.values()),
        "domains": [
            {
                "value": domain,
                "source_url": source,
                "method": "email_placeholder",
                "evidence": domains[domain],
            }
            for domain in sorted(domains)
        ],
        "attribution": "unverified",
        "identification": {"status": "not_evaluated", "name": None, "domain": None},
    }
    if (
        urlsplit(observation.url).scheme in {"http", "https"}
        and host
        and not host.endswith(
            (
                ".awsapps.com",
                ".amazonaws.com",
                ".app.aws",
                ".signin.aws",
                ".signin.aws.amazon.com",
            )
        )
    ):
        result["identity_provider_host"] = host
    if host == "login.microsoftonline.com":
        tenant = urlsplit(observation.url).path.strip("/").split("/")[0]
        if re.fullmatch(
            r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", tenant
        ):
            result["microsoft_tenant_id"] = tenant.lower()
    return result


def is_shared_domain(domain: str) -> bool:
    return any(
        domain == shared or domain.endswith("." + shared) for shared in SHARED_DOMAINS
    )


def identify_organization(clues: dict, url: str) -> dict:
    """Select a likely name and domain only from evidence on a valid sign-in page."""
    names = clues["names"]
    domains = [item for item in clues["domains"] if not is_shared_domain(item["value"])]
    name = names[0] if len(names) == 1 else None
    domain = domains[0] if len(domains) == 1 else None
    parsed = urlsplit(url)
    host = (parsed.hostname or "").rstrip(".")
    if name and not domains and parsed.scheme == "https" and not is_shared_domain(host):
        parts = PUBLIC_SUFFIX(host)
        if parts.domain and parts.suffix and not parts.is_private:
            registered = f"{parts.domain}.{parts.suffix}"
            if registered not in EXAMPLE_DOMAINS:
                domain = {
                    "value": registered,
                    "source_url": source_url(url),
                    "method": "sign_in_hostname",
                    "evidence": host,
                }
    if len(names) > 1 or len(domains) > 1:
        status = "ambiguous"
    elif name and domain:
        status = "identified"
    elif name or domain:
        status = "partial"
    else:
        status = "unresolved"
    return {"status": status, "name": name, "domain": domain}


def classify(observation: Observation) -> dict:
    page = SignInHTML(observation.html)
    text = " ".join(observation.text.split())
    lower = text.lower()
    result = {
        "status": "unknown",
        "reason": "No conclusive public sign-in form or missing-organization message was observed",
        "final_url": source_url(observation.url),
        "page_title": " ".join("".join(page.title).split())[:200],
        "http_status": observation.status_code,
        "organization": organization_clues(page, observation),
    }
    if urlsplit(observation.url).scheme == "chrome-error":
        error_code = re.search(r"ERR_[A-Z_]+", text)
        detail = f" ({error_code.group()})" if error_code else ""
        result.update(
            status="error",
            reason=f"The browser could not load the sign-in page{detail}",
        )
        return result
    if observation.status_code in {403, 429} or re.search(
        r"verify you are human|unusual traffic|complete the captcha", lower
    ):
        result["reason"] = "Access was blocked or rate limited"
        return result
    missing = MISSING_PORTAL.search(text)
    if missing and not text[missing.end() :].lstrip().startswith("?"):
        result.update(status="invalid", reason=missing.group())
        return result
    if "this application has not been enabled for your directory" in lower:
        result["reason"] = (
            "The page reports that the application is not enabled for the directory"
        )
        return result
    if observation.status_code and observation.status_code >= 400:
        result["reason"] = f"The final document returned HTTP {observation.status_code}"
        return result
    if "builder id" in lower:
        result.update(
            status="other_service", reason="The page identifies AWS Builder ID"
        )
        return result
    if urlsplit(observation.url).hostname == "view.awsapps.com":
        result.update(
            status="other_service",
            reason="The hostname is the documented AWS Builder ID endpoint",
        )
        return result
    inputs = (
        observation.visible_inputs
        if observation.visible_inputs is not None
        else page.inputs
    )
    credential_inputs = [item for item in inputs if credential_input(item)]
    if (
        (observation.visible_inputs is not None or observation.form_visible)
        and credential_inputs
        and re.search(r"sign\s*in|log\s*in|username|user name", text, re.I)
    ):
        result.update(
            status="valid",
            reason="A public sign-in form was reached from the candidate start URL",
        )
        organization = result["organization"]
        organization["identification"] = identify_organization(
            organization, observation.url
        )
    return result
