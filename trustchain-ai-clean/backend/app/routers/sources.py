import http.client
import ipaddress
import socket
import ssl
from html.parser import HTMLParser
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.audit_ledger import append_event
from app.database import get_db
from app.models import Evidence
from app.routers.investigations import get_investigation
from app.schemas import EvidenceResponse, WebsiteSourceCreate

router = APIRouter(prefix="/api/investigations", tags=["sources"])
MAX_PAGE_BYTES = 1024 * 1024


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() in {"script", "style", "noscript", "svg"}:
            self.hidden_depth += 1

    def handle_endtag(self, tag):
        if tag.lower() in {"script", "style", "noscript", "svg"} and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data):
        text = " ".join(data.split())
        if text and not self.hidden_depth:
            self.parts.append(text)


def fetch_public_text(url: str) -> tuple[str, str]:
    """Fetch public HTTP(S) text without redirects, private hosts, or large bodies."""
    parsed = urlsplit(url.strip())
    scheme = parsed.scheme.lower()
    host = parsed.hostname
    if scheme not in {"http", "https"} or not host or parsed.username or parsed.password:
        raise HTTPException(status_code=422, detail="Enter a public HTTP or HTTPS URL without credentials")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="The URL port is invalid") from exc
    if port != (443 if scheme == "https" else 80):
        raise HTTPException(status_code=422, detail="Only standard HTTP and HTTPS ports are supported")

    try:
        literal_ip = ipaddress.ip_address(host)
        addresses = [(socket.AF_INET6 if literal_ip.version == 6 else socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (literal_ip.compressed, port, 0, 0) if literal_ip.version == 6 else (literal_ip.compressed, port))]
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii")
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (UnicodeError, socket.gaierror) as exc:
            raise HTTPException(status_code=422, detail="The website host could not be resolved") from exc
    if not addresses:
        raise HTTPException(status_code=422, detail="The website host could not be resolved")
    for address in addresses:
        try:
            if not ipaddress.ip_address(address[4][0]).is_global:
                raise HTTPException(status_code=422, detail="Private and local network addresses are not allowed")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="The website resolved to an invalid address") from exc

    path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parsed.query:
        path += "?" + quote(parsed.query, safe="/%?:@!$&'()*+,;=-._~")
    host_header = f"[{host}]" if ":" in host else host
    request = (
        f"GET {path} HTTP/1.1\r\nHost: {host_header}\r\n"
        "User-Agent: TrustChain-AI/0.2\r\nAccept: text/html, application/xhtml+xml, text/plain\r\n"
        "Accept-Encoding: identity\r\nConnection: close\r\n\r\n"
    ).encode("ascii", "strict")

    response = None
    last_error = None
    for family, socktype, proto, _, sockaddr in addresses:
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(6)
        try:
            sock.connect(sockaddr)  # Connect to the already validated IP to avoid a second DNS lookup.
            connected = ssl.create_default_context().wrap_socket(sock, server_hostname=host) if scheme == "https" else sock
            connected.sendall(request)
            response = http.client.HTTPResponse(connected)
            response.begin()
            break
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            last_error = exc
            sock.close()
    if response is None:
        raise HTTPException(status_code=502, detail="The public website could not be reached") from last_error
    try:
        if response.status != 200:
            raise HTTPException(status_code=422, detail=f"The website returned HTTP {response.status}; redirects are not followed")
        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
            raise HTTPException(status_code=415, detail="Only HTML and plain text web pages are supported")
        length = response.getheader("Content-Length")
        if length and int(length) > MAX_PAGE_BYTES:
            raise HTTPException(status_code=413, detail="Website content is larger than the 1 MB limit")
        body = response.read(MAX_PAGE_BYTES + 1)
        if len(body) > MAX_PAGE_BYTES:
            raise HTTPException(status_code=413, detail="Website content is larger than the 1 MB limit")
        charset = response.headers.get_content_charset() or "utf-8"
        decoded = body.decode(charset, errors="replace")
        if content_type == "text/plain":
            text = "\n".join(line.strip() for line in decoded.splitlines() if line.strip())
        else:
            parser = VisibleText()
            parser.feed(decoded)
            text = " ".join(parser.parts)
        if not text.strip():
            raise HTTPException(status_code=422, detail="No readable page text was found")
        return text.strip()[:10000], content_type
    finally:
        response.close()


@router.post("/{investigation_id}/web-source", response_model=EvidenceResponse, status_code=201)
def add_web_source(
    investigation_id: str,
    payload: WebsiteSourceCreate,
    db: Session = Depends(get_db),
) -> EvidenceResponse:
    investigation = get_investigation(db, investigation_id)
    text, content_type = fetch_public_text(payload.url)
    item = Evidence(
        investigation_id=investigation.id,
        title=urlsplit(payload.url).hostname or "Website source",
        source_type="WEB_SOURCE",
        content=text,
        url=payload.url,
        reliability="UNASSESSED",
    )
    db.add(item)
    db.flush()
    append_event(db, investigation.id, "WEB_SOURCE_COLLECTED", f"Fetched {payload.url} ({content_type}); source remains unverified")
    db.commit()
    db.refresh(item)
    return EvidenceResponse(
        id=item.id,
        title=item.title,
        sourceType=item.source_type,
        content=item.content,
        url=item.url,
        reliability=item.reliability,
        createdAt=item.created_at,
    )
