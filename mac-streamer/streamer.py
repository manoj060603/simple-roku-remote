#!/usr/bin/env python3
"""A browser-controlled DLNA video library for one Roku. MIT licensed."""
import argparse
import dataclasses
import html
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import sys
import threading
import uuid
from datetime import datetime, timezone
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from string import Template
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

APP_NAME = "Mac Video Library"
MEDIA_TYPES = {".mp4": "video/mp4", ".mkv": "video/x-matroska", ".mov": "video/quicktime"}
ROKU_KEYS = frozenset({"Home", "Back", "Up", "Down", "Left", "Right", "Select", "Play"})
SSDP_GROUP = "239.255.255.250"
DEVICE_TYPE = "urn:schemas-upnp-org:device:MediaServer:1"
CONTENT_TYPE = "urn:schemas-upnp-org:service:ContentDirectory:1"
CONNECTION_TYPE = "urn:schemas-upnp-org:service:ConnectionManager:1"
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
DIDL_NS = "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"
DC_NS = "http://purl.org/dc/elements/1.1/"
UPNP_NS = "urn:schemas-upnp-org:metadata-1-0/upnp/"
DLNA_FEATURES = "DLNA.ORG_OP=01;DLNA.ORG_CI=0"
MAX_BODY = 16_384
RANGE = re.compile(r"bytes=(\d{0,20})-(\d{0,20})")
# Some macOS Python installations lack their own CA bundle.
DEFAULT_CERTS = ssl.get_default_verify_paths()
MAC_CA = "/etc/ssl/cert.pem"
if sys.platform == "darwin" and not (DEFAULT_CERTS.cafile or DEFAULT_CERTS.capath) and os.path.isfile(MAC_CA):
    TLS = ssl.create_default_context(cafile=MAC_CA)
else:
    TLS = ssl.create_default_context()


class VideoError(ValueError):
    pass


@dataclasses.dataclass(frozen=True)
class Video:
    id: str
    title: str
    source: str
    media_type: str
    size: int


class Library:
    def __init__(self, tv_ip, local_ip):
        self.tv_ip = tv_ip
        self.local_ip = local_ip
        self.uid = "uuid:" + str(uuid.uuid4())
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.videos = {}
        self.update_id = 0

    def add(self, video):
        with self.lock:
            if any(item.source == video.source and item.title == video.title for item in self.videos.values()):
                return
            if len(self.videos) >= 50:
                raise VideoError("Remove a video before adding another one.")
            self.videos[video.id] = video
            self.update_id += 1

    def remove(self, video_id):
        with self.lock:
            if self.videos.pop(video_id, None) is not None:
                self.update_id += 1

    def snapshot(self):
        with self.lock:
            return dict(self.videos), self.update_id


class PublicMediaConnection(http.client.HTTPConnection):
    def __init__(self, host, port, addresses, secure):
        super().__init__(host, port, timeout=8)
        self.addresses = addresses
        self.secure = secure

    def connect(self):
        for address in self.addresses:
            try:
                self.sock = socket.create_connection((address, self.port), self.timeout)
                break
            except OSError as error:
                last_error = error
        else:
            raise last_error
        if self.secure:
            try:
                self.sock = TLS.wrap_socket(self.sock, server_hostname=self.host)
            except OSError:
                self.close()
                raise


def open_source(url, requested_range):
    """Open a public media URL. Verify and pin the destination on every redirect."""
    for _ in range(5):
        if len(url) > 8192 or any(ord(char) < 32 or ord(char) == 127 for char in url):
            raise VideoError("Enter a valid video URL.")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
            raise VideoError("Enter a public HTTP or HTTPS video URL.")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if port not in (80, 443):
            raise VideoError("Use the video's public HTTP or HTTPS URL.")
        host = parts.hostname.encode("idna").decode("ascii")
        addresses = tuple(dict.fromkeys(
            info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        ))
        if not addresses or any(
            not ipaddress.ip_address(address).is_global or ipaddress.ip_address(address).is_multicast
            for address in addresses
        ):
            raise VideoError("The video URL must resolve to a public server.")
        path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if parts.query:
            path += "?" + quote(parts.query, safe="%:@/?&=+$,;!-._~*'()")
        connection = PublicMediaConnection(host, port, addresses, parts.scheme == "https")
        try:
            connection.request("GET", path, headers={
                "Range": requested_range,
                "Accept-Encoding": "identity",
                "Connection": "close",
                "User-Agent": "Mac-Video-Library/1.0",
            })
            response = connection.getresponse()
        except (OSError, http.client.HTTPException):
            connection.close()
            raise
        if response.status not in (301, 302, 303, 307, 308):
            return url, connection, response
        next_url = response.getheader("Location")
        connection.close()
        if not next_url:
            break
        url = urljoin(url, next_url)
    raise VideoError("The video server did not provide a usable redirect.")


def inspect_video(source, title=""):
    source = source.strip()
    effective_url, connection, response = open_source(source, "bytes=0-0")
    try:
        content_type = (response.getheader("Content-Type") or "").partition(";")[0].lower()
        filename = unquote(urlsplit(effective_url).path.rsplit("/", 1)[-1])
        extension = "." + filename.rsplit(".", 1)[-1].lower()
        media_type = {**{value: value for value in MEDIA_TYPES.values()},
                      "video/matroska": "video/x-matroska"}.get(content_type)
        if not media_type and content_type in ("", "application/octet-stream"):
            media_type = MEDIA_TYPES.get(extension)
        if not media_type:
            raise VideoError("Use a direct MP4, MKV, or MOV link from the video player.")
        content_range = re.fullmatch(r"bytes 0-0/([1-9]\d{0,19})",
                                     response.getheader("Content-Range") or "")
        if response.status != 206 or not content_range or len(response.read(1)) != 1:
            raise VideoError("Choose a direct video link that supports seeking.")
        title = (title.strip() or filename.rsplit(".", 1)[0] or "Video")[:120]
        title = "".join(char for char in title if char.isprintable()).strip() or "Video"
        return Video(secrets.token_hex(10), title, source, media_type, int(content_range[1]))
    finally:
        connection.close()


def byte_range(header, size):
    if header is None:
        return 0, size - 1
    match = RANGE.fullmatch(header)
    if not match or not any(match.groups()):
        raise ValueError("Invalid range")
    start, end = match.groups()
    if not start:
        suffix = int(end)
        if not suffix:
            raise ValueError("Invalid suffix")
        return max(0, size - suffix), size - 1
    first = int(start)
    last = min(int(end), size - 1) if end else size - 1
    if first > last:
        raise ValueError("Unsatisfiable range")
    return first, last


def roku_request(library, path, method="GET"):
    request = Request(f"http://{library.tv_ip}:8060/{path}",
                      data=b"" if method == "POST" else None, method=method)
    with urlopen(request, timeout=4) as response:
        return response.read(262144)


def open_roku_player(library):
    apps = ET.fromstring(roku_request(library, "query/apps"))
    for app in apps.findall("app"):
        app_id = app.get("id", "")
        if (app.text or "").strip() == "Roku Media Player" and re.fullmatch(r"[A-Za-z0-9._-]+", app_id):
            roku_request(library, f"launch/{app_id}", "POST")
            return
    raise VideoError("Add Roku Media Player from the TV's Streaming Store, then open it here.")


def xml_element(parent, name, value):
    child = ET.SubElement(parent, name)
    child.text = str(value)
    return child


def device_description(library):
    root = ET.Element("root", {"xmlns": "urn:schemas-upnp-org:device-1-0"})
    spec = ET.SubElement(root, "specVersion")
    xml_element(spec, "major", 1)
    xml_element(spec, "minor", 0)
    device = ET.SubElement(root, "device")
    for tag, value in (
        ("deviceType", DEVICE_TYPE), ("friendlyName", APP_NAME),
        ("manufacturer", APP_NAME), ("modelName", APP_NAME),
        ("modelNumber", "1"), ("UDN", library.uid),
    ):
        xml_element(device, tag, value)
    services = ET.SubElement(device, "serviceList")
    for name, service_type in (("ContentDirectory", CONTENT_TYPE), ("ConnectionManager", CONNECTION_TYPE)):
        service = ET.SubElement(services, "service")
        for tag, value in (
            ("serviceType", service_type), ("serviceId", f"urn:upnp-org:serviceId:{name}"),
            ("SCPDURL", f"/{name}.xml"), ("controlURL", f"/{name}/control"),
            ("eventSubURL", f"/{name}/events"),
        ):
            xml_element(service, tag, value)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


CONTENT_ACTIONS = {
    "Browse": (("ObjectID", "BrowseFlag", "Filter", "StartingIndex", "RequestedCount", "SortCriteria"),
               ("Result", "NumberReturned", "TotalMatches", "UpdateID")),
    "GetSearchCapabilities": ((), ("SearchCaps",)),
    "GetSortCapabilities": ((), ("SortCaps",)),
    "GetSystemUpdateID": ((), ("Id",)),
}
CONNECTION_ACTIONS = {
    "GetProtocolInfo": ((), ("Source", "Sink")),
    "GetCurrentConnectionIDs": ((), ("ConnectionIDs",)),
    "GetCurrentConnectionInfo": (("ConnectionID",), (
        "RcsID", "AVTransportID", "ProtocolInfo", "PeerConnectionManager",
        "PeerConnectionID", "Direction", "Status"
    )),
}
INTEGER_STATES = {
    "StartingIndex": "ui4", "RequestedCount": "ui4", "NumberReturned": "ui4",
    "TotalMatches": "ui4", "UpdateID": "ui4", "Id": "ui4", "ConnectionID": "i4",
    "RcsID": "i4", "AVTransportID": "i4", "PeerConnectionID": "i4",
}


def service_description(actions):
    root = ET.Element("scpd", {"xmlns": "urn:schemas-upnp-org:service-1-0"})
    spec = ET.SubElement(root, "specVersion")
    xml_element(spec, "major", 1)
    xml_element(spec, "minor", 0)
    action_list = ET.SubElement(root, "actionList")
    states = set()
    for name, (inputs, outputs) in actions.items():
        action = ET.SubElement(action_list, "action")
        xml_element(action, "name", name)
        if inputs or outputs:
            args = ET.SubElement(action, "argumentList")
        for direction, names in (("in", inputs), ("out", outputs)):
            for argument_name in names:
                arg = ET.SubElement(args, "argument")
                xml_element(arg, "name", argument_name)
                xml_element(arg, "direction", direction)
                xml_element(arg, "relatedStateVariable", argument_name)
                states.add(argument_name)
    state_table = ET.SubElement(root, "serviceStateTable")
    for name in sorted(states):
        state = ET.SubElement(state_table, "stateVariable", {"sendEvents": "no"})
        xml_element(state, "name", name)
        xml_element(state, "dataType", INTEGER_STATES.get(name, "string"))
        if name == "BrowseFlag":
            allowed = ET.SubElement(state, "allowedValueList")
            for value in ("BrowseMetadata", "BrowseDirectChildren"):
                xml_element(allowed, "allowedValue", value)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def didl_response(videos, include_root, base):
    root = ET.Element("DIDL-Lite", {"xmlns": DIDL_NS, "xmlns:dc": DC_NS, "xmlns:upnp": UPNP_NS})
    if include_root:
        container = ET.SubElement(root, "container", {
            "id": "0", "parentID": "-1", "restricted": "1", "childCount": str(len(videos)),
        })
        xml_element(container, "dc:title", APP_NAME)
        xml_element(container, "upnp:class", "object.container.storageFolder")
    else:
        for video in videos:
            item = ET.SubElement(root, "item", {"id": video.id, "parentID": "0", "restricted": "1"})
            xml_element(item, "dc:title", video.title)
            xml_element(item, "upnp:class", "object.item.videoItem.movie")
            extension = next(ext for ext, mime in MEDIA_TYPES.items() if mime == video.media_type)
            resource = ET.SubElement(item, "res", {
                "protocolInfo": f"http-get:*:{video.media_type}:{DLNA_FEATURES}",
                "size": str(video.size),
            })
            resource.text = f"{base}/video/{video.id}{extension}"
    return ET.tostring(root, encoding="unicode")


def browse(library, arguments, base):
    videos, update_id = library.snapshot()
    object_id = arguments.get("ObjectID", "")
    flag = arguments.get("BrowseFlag")
    first = int(arguments.get("StartingIndex", "0"))
    count = int(arguments.get("RequestedCount", "0"))
    if first < 0 or count < 0:
        raise ValueError("Invalid browse range")
    if flag == "BrowseMetadata" and object_id == "0":
        content = didl_response(list(videos.values()), True, base)
        returned = total = 1
    elif flag == "BrowseMetadata" and object_id in videos:
        content = didl_response([videos[object_id]], False, base)
        returned = total = 1
    elif flag == "BrowseDirectChildren" and object_id == "0":
        all_videos = list(videos.values())
        selected = all_videos[first:first + count] if count else all_videos[first:]
        content = didl_response(selected, False, base)
        returned, total = len(selected), len(all_videos)
    else:
        raise LookupError("No such object")
    return {"Result": content, "NumberReturned": returned, "TotalMatches": total, "UpdateID": update_id}


def soap_envelope():
    root = ET.Element("s:Envelope", {"xmlns:s": SOAP_NS,
                                     "s:encodingStyle": "http://schemas.xmlsoap.org/soap/encoding/"})
    return root, ET.SubElement(root, "s:Body")


def soap_success(service_type, action, values):
    root, body = soap_envelope()
    reply = ET.SubElement(body, "u:" + action + "Response", {"xmlns:u": service_type})
    for name, value in values.items():
        xml_element(reply, name, value)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def soap_fault(code, message):
    root, body = soap_envelope()
    fault = ET.SubElement(body, "s:Fault")
    xml_element(fault, "faultcode", "s:Client")
    xml_element(fault, "faultstring", "UPnPError")
    detail = ET.SubElement(fault, "detail")
    error = ET.SubElement(detail, "UPnPError", {"xmlns": "urn:schemas-upnp-org:control-1-0"})
    xml_element(error, "errorCode", code)
    xml_element(error, "errorDescription", message)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


class Handler(BaseHTTPRequestHandler):
    @property
    def library(self):
        return self.server.library

    def log_message(self, *_args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def reply(self, status, body, mime="text/plain; charset=utf-8", headers=()):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= MAX_BODY:
            raise ValueError("Invalid request size")
        return self.rfile.read(length)


class MediaHandler(Handler):
    @property
    def base(self):
        return f"http://{self.library.local_ip}:{self.server.server_port}"

    def do_GET(self):
        if self.client_address[0] != self.library.tv_ip:
            self.reply(403, "This library serves the selected Roku.")
            return
        path = urlsplit(self.path).path
        if path == "/device.xml":
            self.reply(200, device_description(self.library), "text/xml; charset=utf-8")
        elif path == "/ContentDirectory.xml":
            self.reply(200, service_description(CONTENT_ACTIONS), "text/xml; charset=utf-8")
        elif path == "/ConnectionManager.xml":
            self.reply(200, service_description(CONNECTION_ACTIONS), "text/xml; charset=utf-8")
        elif re.fullmatch(r"/video/[0-9a-f]{20}\.(mp4|mkv|mov)", path):
            videos, _ = self.library.snapshot()
            video = videos.get(path.split("/")[-1].split(".")[0])
            if video is None:
                self.reply(404, "This video was removed.")
                return
            self.send_video(video)
        else:
            self.reply(404, "Not found.")

    do_HEAD = do_GET

    def do_POST(self):
        if self.client_address[0] != self.library.tv_ip:
            self.reply(403, "This library serves the selected Roku.")
            return
        services = {"/ContentDirectory/control": CONTENT_TYPE, "/ConnectionManager/control": CONNECTION_TYPE}
        service_type = services.get(urlsplit(self.path).path)
        if service_type is None:
            self.reply(404, "Not found.")
            return
        content_type = "text/xml; charset=utf-8"
        try:
            body = self.body()
            if b"<!DOCTYPE" in body.upper():
                raise ValueError("DOCTYPE is not supported")
            command = ET.fromstring(body).find(f"{{{SOAP_NS}}}Body")
            if command is None or len(command) != 1:
                raise ValueError("Expected SOAP action")
            action = self.headers.get("SOAPAction", "").strip('"')
            expected_service, separator, name = action.partition("#")
            if not separator or expected_service != service_type or command[0].tag != f"{{{service_type}}}{name}":
                raise ValueError("Invalid SOAP action")
            arguments = {child.tag.rsplit("}", 1)[-1]: child.text or "" for child in command[0]}
            if service_type == CONTENT_TYPE and name == "Browse":
                result = browse(self.library, arguments, self.base)
            elif service_type == CONTENT_TYPE and name == "GetSystemUpdateID":
                result = {"Id": self.library.snapshot()[1]}
            else:
                results = {
                    (CONTENT_TYPE, "GetSearchCapabilities"): {"SearchCaps": ""},
                    (CONTENT_TYPE, "GetSortCapabilities"): {"SortCaps": ""},
                    (CONNECTION_TYPE, "GetProtocolInfo"): {
                        "Source": ",".join(f"http-get:*:{mime}:{DLNA_FEATURES}" for mime in MEDIA_TYPES.values()),
                        "Sink": "",
                    },
                    (CONNECTION_TYPE, "GetCurrentConnectionIDs"): {"ConnectionIDs": "0"},
                    (CONNECTION_TYPE, "GetCurrentConnectionInfo"): {
                        "RcsID": -1, "AVTransportID": -1, "ProtocolInfo": "",
                        "PeerConnectionManager": "", "PeerConnectionID": -1,
                        "Direction": "Output", "Status": "OK",
                    },
                }
                result = results.get((service_type, name))
                if result is None:
                    self.reply(500, soap_fault(401, "Invalid Action"), content_type)
                    return
            self.reply(200, soap_success(service_type, name, result), content_type)
        except LookupError:
            self.reply(500, soap_fault(701, "No Such Object"), content_type)
        except (ValueError, ET.ParseError):
            self.reply(500, soap_fault(402, "Invalid Args"), content_type)

    def send_video(self, video):
        range_header = self.headers.get("Range")
        try:
            first, last = byte_range(range_header, video.size)
        except ValueError:
            self.reply(416, b"", headers=(("Content-Range", f"bytes */{video.size}"),))
            return
        expected = f"bytes {first}-{last}/{video.size}"
        length = last - first + 1
        upstream = None
        if self.command != "HEAD":
            try:
                _, upstream, response = open_source(video.source, f"bytes={first}-{last}")
                if response.status != 206 or response.getheader("Content-Range") != expected:
                    raise VideoError("The upstream video changed or stopped supporting ranges.")
            except (ValueError, OSError, http.client.HTTPException):
                if upstream is not None:
                    upstream.close()
                self.reply(502, "The source video could not be read. Re-add a fresh video link.")
                return
        try:
            self.send_response(206 if range_header is not None else 200)
            self.send_header("Content-Type", video.media_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("transferMode.dlna.org", "Streaming")
            self.send_header("contentFeatures.dlna.org", DLNA_FEATURES)
            if range_header is not None:
                self.send_header("Content-Range", expected)
            self.end_headers()
            if upstream is not None:
                remaining = length
                while remaining:
                    chunk = response.read(min(131072, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (OSError, http.client.HTTPException):
            pass
        finally:
            if upstream is not None:
                upstream.close()


def start_discovery(library, media_port, stop):
    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        listener.bind(("", 1900))
        listener.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(SSDP_GROUP) + socket.inet_aton(library.local_ip))
        listener.settimeout(0.5)
    except OSError:
        listener.close()
        raise
    boot_id = int(datetime.now(timezone.utc).timestamp())
    types = ("upnp:rootdevice", library.uid, DEVICE_TYPE, CONTENT_TYPE, CONNECTION_TYPE)

    def discover():
        with listener:
            while not stop.is_set():
                try:
                    packet, peer = listener.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if peer[0] != library.tv_ip or not packet.startswith(b"M-SEARCH "):
                    continue
                headers = dict(
                    (key.strip().lower(), value.strip())
                    for line in packet.decode("ascii", errors="ignore").splitlines()[1:]
                    for key, delimiter, value in (line.partition(":"),) if delimiter
                )
                target = headers.get("st")
                for match in types if target == "ssdp:all" else (target,):
                    if match not in types:
                        continue
                    usn = library.uid if match == library.uid else f"{library.uid}::{match}"
                    reply = "\r\n".join((
                        "HTTP/1.1 200 OK", "CACHE-CONTROL: max-age=300",
                        f"DATE: {formatdate(usegmt=True)}", "EXT:",
                        f"LOCATION: http://{library.local_ip}:{media_port}/device.xml",
                        "SERVER: Python/3 UPnP/1.0 MacVideoLibrary/1.0",
                        f"ST: {match}", f"USN: {usn}", f"BOOTID.UPNP.ORG: {boot_id}", "", "",
                    ))
                    try:
                        listener.sendto(reply.encode("ascii"), peer)
                    except OSError:
                        continue

    threading.Thread(target=discover, daemon=True).start()


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mac Video Library</title>
<style>
:root{color-scheme:dark;--bg:#10131a;--panel:#181e28;--line:#343d4d;--text:#f3f6fa;--muted:#b9c4d4;--accent:#a6ede0}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,sans-serif}
main{max-width:780px;margin:auto;padding:38px 20px 60px}h1{font-size:clamp(2rem,6vw,3.1rem);line-height:1.06;margin:0 0 12px;letter-spacing:-.045em}
h2{font-size:1.06rem;margin:0 0 14px}p{margin:0 0 14px}header{margin-bottom:24px}
section{border:1px solid var(--line);border-radius:16px;background:var(--panel);padding:18px;margin-bottom:16px}
form{margin:0}label{display:grid;gap:5px;margin:0 0 12px}input{width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--text);font:inherit}
button{font:inherit;font-weight:650;padding:8px 13px;border-radius:8px;border:1px solid transparent;background:var(--accent);color:#0d2624;cursor:pointer}
button.secondary{background:var(--bg);border-color:var(--line);color:var(--text)}a{color:var(--accent)}button:focus-visible,a:focus-visible,input:focus-visible{outline:3px solid #ebc084;outline-offset:3px}
.muted,small{color:var(--muted)}.row,.buttons{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.list{list-style:none;padding:0;margin:0}.list li{display:flex;align-items:center;gap:8px;justify-content:space-between;padding:9px 0;border-top:1px solid var(--line)}
.list strong{overflow-wrap:anywhere}.empty{color:var(--muted)}details{margin:14px 0 0}summary{cursor:pointer;color:var(--muted)}
.notice{border-left:3px solid var(--accent);padding:5px 10px;margin:0 0 16px;color:var(--text)}.error{border-color:#f8aa96}
</style></head><body><main>
<header><h1>Mac Video Library</h1>
<p class="muted">Add a video on this Mac, then open it in Roku Media Player on your TV.</p></header>
$notice
<section aria-labelledby="add-heading"><h2 id="add-heading">Add a video</h2>
<form method="post" action="/add">$token
<label>Video URL <input id="video-url" name="url" type="url" placeholder="https://example.com/movie.mp4" maxlength="8192" required></label>
<label>Title <input id="video-title" name="title" maxlength="120" placeholder="Optional"></label>
<div class="row"><button>Add to library</button><a href="https://moviesjoy.mom/" target="_blank" rel="noopener noreferrer">Open MoviesJoy</a></div></form>
<details><summary>Import a video from your browser</summary>
<p class="muted">Copy the video address from the player, or drag <a href="$bookmarklet">Send video to Mac Library</a> to your bookmarks bar. Open the tab that contains the playing video, then use the bookmark. The player must expose a direct MP4, MKV, or MOV URL.</p>
</details></section>
<section aria-labelledby="library-heading">
<div class="row"><h2 id="library-heading">On this Mac</h2></div>
$videos
</section>
<section aria-labelledby="tv-heading"><h2 id="tv-heading">TV controls</h2>
<form method="post" action="/roku" class="buttons">$token
<button name="key" value="open">Open Roku Media Player</button>
$remote
</form><p class="muted" style="margin:12px 0 0">In Roku Media Player, choose <strong>Mac Video Library</strong> and select a video. Keep the Mac awake while it plays.</p></section>
</main><script nonce="$nonce">
const imported = new URLSearchParams(location.hash.slice(1));
if (imported.has("video")) {
  document.getElementById("video-url").value = imported.get("video");
  document.getElementById("video-title").value = (imported.get("title") || "").slice(0, 120);
  history.replaceState(null, "", location.pathname);
}
</script></body></html>"""


class BrowserHandler(Handler):
    def valid_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def page(self, notice="", error=False):
        nonce = secrets.token_urlsafe(16)
        token = f'<input type="hidden" name="token" value="{self.library.token}">'
        message = ""
        if notice:
            message = f'<p class="notice {"error" if error else ""}" role="status">{html.escape(notice)}</p>'
        videos, _ = self.library.snapshot()
        if videos:
            items = []
            for video in videos.values():
                items.append(f'<li><strong>{html.escape(video.title)}</strong>'
                             f'<form method="post" action="/remove">{token}'
                             f'<button class="secondary" name="video" value="{video.id}">Remove</button></form></li>')
            listing = '<ul class="list">' + "".join(items) + "</ul>"
        else:
            listing = '<p class="empty">Your library is empty.</p>'
        remote = "".join(
            f'<button class="secondary" name="key" value="{key}">{label}</button>'
            for key, label in (("Home", "Home"), ("Back", "Back"), ("Up", "&#8593;"), ("Left", "&#8592;"),
                               ("Select", "OK"), ("Right", "&#8594;"), ("Down", "&#8595;"), ("Play", "Play/Pause"))
        )
        origin = f"http://127.0.0.1:{self.server.server_port}/"
        script = ("(()=>{const v=[...document.querySelectorAll('video')].find(x=>/^https?:/.test(x.currentSrc));"
                  "if(!v){alert('Open the actual video player tab, then try again.');return;}"
                  f"window.open({json.dumps(origin)}+'#'+new URLSearchParams("
                  "{video:v.currentSrc,title:document.title}),'_blank','noopener,noreferrer')})()")
        bookmarklet = "javascript:" + quote(script, safe="()'!~.*")
        page = Template(PAGE).substitute(notice=message, token=token, bookmarklet=html.escape(bookmarklet, quote=True),
                                         videos=listing, remote=remote, nonce=nonce)
        self.reply(400 if error else 200, page, "text/html; charset=utf-8", (
            ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
            ("Content-Security-Policy", f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; "
                                        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
        ))

    def do_GET(self):
        if not self.valid_host():
            self.reply(403, "Open the library using its local address.")
        elif urlsplit(self.path).path == "/":
            self.page()
        else:
            self.reply(404, "Not found.")

    def do_POST(self):
        if not self.valid_host():
            self.reply(403, "Open the library using its local address.")
            return
        try:
            fields = parse_qs(self.body().decode("utf-8"), max_num_fields=8)
            token = fields.get("token", [""])[0]
            if not secrets.compare_digest(token, self.library.token):
                self.reply(403, "Reload the library and try again.")
                return
            if self.path == "/add":
                video = inspect_video(fields.get("url", [""])[0], fields.get("title", [""])[0])
                self.library.add(video)
                self.page(f"Added {video.title}. Open Mac Video Library on the TV.")
            elif self.path == "/remove":
                self.library.remove(fields.get("video", [""])[0])
                self.page()
            elif self.path == "/roku":
                key = fields.get("key", [""])[0]
                if key == "open":
                    open_roku_player(self.library)
                elif key in ROKU_KEYS:
                    roku_request(self.library, f"keypress/{key}", "POST")
                else:
                    raise VideoError("Unknown Roku command.")
                self.page()
            else:
                self.reply(404, "Not found.")
        except VideoError as error:
            self.page(str(error), error=True)
        except (ValueError, OSError, ET.ParseError, http.client.HTTPException):
            self.page("The video or TV could not be reached. Check the URL and try again.", error=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tv", required=True, help="Roku TV's local IPv4 address")
    parser.add_argument("--port", type=int, default=8765, help="Local browser port, or 0 for an available port")
    args = parser.parse_args()
    try:
        tv = ipaddress.IPv4Address(args.tv)
        if not any(tv in ipaddress.IPv4Network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            raise ValueError("Use the TV's private IPv4 address.")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((str(tv), 8060))
            local_ip = probe.getsockname()[0]
        library = Library(str(tv), local_ip)
        stop = threading.Event()
        with ThreadingHTTPServer((local_ip, 0), MediaHandler) as media:
            media.library = library
            with ThreadingHTTPServer(("127.0.0.1", args.port), BrowserHandler) as browser:
                browser.library = library
                start_discovery(library, media.server_port, stop)
                threading.Thread(target=media.serve_forever, daemon=True).start()
                print(f"Open http://127.0.0.1:{browser.server_port}/", flush=True)
                print(f"Serving {APP_NAME} to Roku at {library.tv_ip}.", flush=True)
                try:
                    browser.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    stop.set()
                    media.shutdown()
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
