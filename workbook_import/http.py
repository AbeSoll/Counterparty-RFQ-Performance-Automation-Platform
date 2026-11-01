"""Bounded request decoding for the staging endpoints (no cgi dependency)."""
import io
import json
from email import policy
from email.parser import BytesParser

from .models import ImportFailure


def read_bytes(handler, maximum):
    if handler.headers.get("Transfer-Encoding"):
        raise ImportFailure("INVALID_REQUEST", "Chunked request bodies are not supported.", 400)
    lengths = handler.headers.get_all("Content-Length", [])
    if len(lengths) != 1 or not lengths[0].isdigit():
        raise ImportFailure("INVALID_REQUEST", "One valid Content-Length header is required.", 411)
    length = int(lengths[0])
    if length > maximum:
        raise ImportFailure("LIMIT_EXCEEDED", "The request exceeds the upload size limit.", 413)
    # Waitress supplies an already received, bounded WSGI body, not a socket.
    # Native HTTP handlers still enforce the existing socket deadline here.
    connection = getattr(handler, 'connection', None)
    old_timeout = connection.gettimeout() if connection is not None else None
    if connection is not None:
        connection.settimeout(15)
    try:
        data = handler.rfile.read(length)
    except TimeoutError as exc:
        raise ImportFailure("UPLOAD_TIMEOUT", "The upload did not complete in time.", 408) from exc
    finally:
        if connection is not None:
            connection.settimeout(old_timeout)
    if len(data) != length:
        raise ImportFailure("INVALID_REQUEST", "The request body is incomplete.", 400)
    return data


def upload_part(handler, maximum):
    content_type = handler.headers.get("Content-Type", "")
    if not content_type.lower().startswith("multipart/form-data;"):
        raise ImportFailure("INVALID_REQUEST", "Upload one workbook using multipart/form-data.", 400)
    raw = read_bytes(handler, maximum + 64 * 1024)
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii", errors="strict") + b"\r\nMIME-Version: 1.0\r\n\r\n" + raw)
    parts = list(message.iter_parts())
    if message.defects or len(parts) != 1 or parts[0].defects:
        raise ImportFailure("INVALID_REQUEST", "The multipart request must contain exactly one complete file.", 400)
    part = parts[0]
    if part.get_param("name", header="content-disposition") != "file" or not part.get_filename() or part.is_multipart():
        raise ImportFailure("INVALID_REQUEST", "The workbook field must be named file.", 400)
    if part.get("Content-Transfer-Encoding"):
        raise ImportFailure("INVALID_REQUEST", "Encoded multipart files are not supported.", 400)
    data = part.get_payload(decode=True)
    if data is None or len(data) > maximum:
        raise ImportFailure("LIMIT_EXCEEDED", "The workbook exceeds the upload size limit.", 413)
    return io.BytesIO(data), part.get_filename()


def json_body(handler, maximum=64 * 1024):
    if handler.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise ImportFailure("INVALID_REQUEST", "Content-Type must be application/json.", 400)
    try:
        body = json.loads(read_bytes(handler, maximum))
    except (ValueError, UnicodeError) as exc:
        raise ImportFailure("INVALID_REQUEST", "The request must contain valid JSON.", 400) from exc
    if not isinstance(body, dict):
        raise ImportFailure("INVALID_REQUEST", "The JSON request must be an object.", 400)
    return body
