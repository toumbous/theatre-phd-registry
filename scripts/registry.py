"""Read the public-approved doctoral register without publishing or modifying it."""
from io import BytesIO
import http.cookiejar
import os
import urllib.parse
import urllib.request
import zipfile

from openpyxl import load_workbook

CATEGORIES = (
    "Ιστορία & αρχεία",
    "Αρχαίο δράμα",
    "Σκηνή & επιτέλεση",
    "Θέατρο & εκπαίδευση",
    "Κοινωνία & πολιτισμός",
    "Μέσα & τεχνολογία",
)
SHEETS = {"Υπό εξέλιξη": "active", "Ολοκληρωμένες": "completed"}
HEADERS = (
    "ID", "Ονοματεπώνυμο", "Τίτλος διατριβής", "Επιβλέπων / Επιβλέπουσα",
    "Συμβουλευτική επιτροπή", "Έτος έναρξης", "Έτος ολοκλήρωσης",
    "Θεματική κατηγορία", "Αποθετήριο", "Σύνδεσμος διατριβής", "Δημοσίευση",
)
FIELDS = (
    "id", "name", "title", "supervisor", "committee", "start_year", "completion_year",
    "category", "repository", "link", "publication",
)

def download_excel():
    """Initialize an anonymous session, then request the actual XLSX bytes."""
    url = os.environ.get("ONEDRIVE_EXCEL_URL", "").strip()
    if not url:
        raise ValueError("ONEDRIVE_EXCEL_URL is missing.")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or not parts.hostname.endswith(".sharepoint.com"):
        raise ValueError("Expected an HTTPS SharePoint URL.")
    session = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k != "download"]
    query.append(("download", "1"))
    download = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))
    try:
        with session.open(urllib.request.Request(url, headers=headers), timeout=45) as response:
            response.read(2_000_000)
        with session.open(urllib.request.Request(download, headers=headers), timeout=45) as response:
            data = response.read(10_000_001)
    except Exception as exc:
        # Never log URLs, request objects or exception details that may contain the sharing token.
        raise RuntimeError(f"SharePoint request failed ({type(exc).__name__}).") from None
    if len(data) > 10_000_000 or not zipfile.is_zipfile(BytesIO(data)):
        raise ValueError("SharePoint did not return a valid XLSX archive.")
    with zipfile.ZipFile(BytesIO(data)) as archive:
        if "xl/workbook.xml" not in archive.namelist():
            raise ValueError("Download is not an Excel workbook.")
    return data

def _text(value):
    return "" if value is None else str(value).strip()

def read_registry(data):
    """Validate all rows, preserving human categories and marking publication status."""
    workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    records, ids, errors = [], set(), []
    try:
        for name, status in SHEETS.items():
            if name not in workbook.sheetnames:
                errors.append(f"{name}: worksheet missing")
                continue
            sheet = workbook[name]
            header = next(sheet.iter_rows(min_row=7, max_row=7, min_col=2, max_col=12, values_only=True))
            if tuple(_text(v) for v in header) != HEADERS:
                errors.append(f"{name}: unexpected headers")
                continue
            for number, values in enumerate(sheet.iter_rows(min_row=8, min_col=2, max_col=12, values_only=True), 8):
                if not any(_text(v) for v in values):
                    continue
                row = dict(zip(FIELDS, map(_text, values)))
                row["status"] = status
                issue = []
                if not row["id"] or row["id"] in ids:
                    issue.append("missing or duplicate ID")
                if not row["name"] or not row["title"]:
                    issue.append("missing name or title")
                if row["category"] and row["category"] not in CATEGORIES:
                    issue.append("unknown category")
                if row["publication"].casefold() not in ("ναι", "όχι"):
                    issue.append("invalid publication flag")
                if issue:
                    errors.append(f"{name}, row {number}: " + ", ".join(issue))
                    continue
                ids.add(row["id"])
                row["published"] = row.pop("publication").casefold() == "ναι"
                records.append(row)
    finally:
        workbook.close()
    if errors:
        # Row indices and generic issue types only; no personal data.
        raise ValueError("Registry validation failed: " + "; ".join(errors[:25]))
    if not records:
        raise ValueError("Registry has no records.")
    return records
