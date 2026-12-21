
import streamlit as st
import requests
import pandas as pd
import xml.etree.ElementTree as ET
import re
import gzip
import io
import time
from urllib.parse import urlparse, urljoin, unquote
from concurrent.futures import ThreadPoolExecutor, as_completed
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


# ============================================================
# PAGE CONFIGURATION
# ============================================================

st.set_page_config(
    page_title="Sitemap Extractor",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="collapsed"
)

st.markdown("""
<style>
.block-container {
    padding-top: 2rem;
    padding-bottom: 2rem;
    max-width: 1500px;
}
.main-title {
    font-size: 30px;
    font-weight: 700;
    margin-bottom: 5px;
}
.sub-title {
    color: #888;
    font-size: 14px;
    margin-bottom: 25px;
}
.stButton button {
    border-radius: 8px;
    font-weight: 600;
}
</style>
""", unsafe_allow_html=True)


# ============================================================
# CONSTANTS
# ============================================================

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
    ),
    "Accept": "application/xml,text/xml,text/plain,*/*"
}

URL_COLUMNS = [
    "Full URL",
    "Last Modified",
    "URL Path / Slug"
]

COMMON_SITEMAP_PATHS = [
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/wp-sitemap.xml",
    "/sitemap/sitemap-index.xml",
    "/post-sitemap.xml",
    "/sitemap.xml.gz",
]


# ============================================================
# URL HELPERS
# ============================================================

def normalize_url(url):
    url = url.strip()

    if not url:
        return ""

    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url

    parsed = urlparse(url)

    if not parsed.netloc:
        raise ValueError("Please enter a valid website URL.")

    return url.rstrip("/")


def get_website_domain(url):
    parsed = urlparse(url)

    domain = parsed.netloc.lower()
    domain = re.sub(r"[^a-zA-Z0-9.-]", "_", domain)

    return domain or "website"


def get_url_path(url):
    try:
        parsed = urlparse(url)
        return unquote(parsed.path) or "/"
    except Exception:
        return "/"


# ============================================================
# FETCH URL
# ============================================================

def fetch_url(url, timeout=20):
    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=timeout,
            allow_redirects=True
        )

        content = response.content

        # Handle gzip content if it was not automatically decompressed
        if content.startswith(b"\x1f\x8b"):
            try:
                content = gzip.decompress(content)
            except Exception:
                pass

        encoding = response.encoding or "utf-8"

        try:
            text = content.decode(encoding, errors="replace")
        except Exception:
            text = content.decode("utf-8", errors="replace")

        return {
            "status": response.status_code,
            "content": text,
            "final_url": response.url,
            "error": None
        }

    except requests.exceptions.Timeout:
        return {
            "status": 0,
            "content": "",
            "final_url": url,
            "error": "Request timed out"
        }

    except requests.exceptions.RequestException as e:
        return {
            "status": 0,
            "content": "",
            "final_url": url,
            "error": str(e)
        }

    except Exception as e:
        return {
            "status": 0,
            "content": "",
            "final_url": url,
            "error": str(e)
        }


# ============================================================
# XML CLEANING
# ============================================================

def sanitize_xml(xml_text):
    if not xml_text:
        return ""

    xml_text = xml_text.strip()

    xml_text = xml_text.replace("\ufeff", "")

    # Repair invalid ampersands without changing valid XML entities
    xml_text = re.sub(
        r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[a-fA-F0-9]+);)",
        "&amp;",
        xml_text
    )

    return xml_text


def parse_xml(xml_text):
    cleaned = sanitize_xml(xml_text)

    if not cleaned:
        return None

    try:
        return ET.fromstring(cleaned)
    except ET.ParseError:
        return None


def get_tag_name(tag):
    return tag.split("}")[-1].lower()


def get_child_text(element, child_name):
    for child in element:
        if get_tag_name(child.tag) == child_name.lower():
            return (child.text or "").strip()

    return ""


# ============================================================
# SITEMAP DISCOVERY
# ============================================================

def find_sitemaps_in_robots(base_url):
    robots_url = base_url.rstrip("/") + "/robots.txt"

    result = fetch_url(robots_url)

    sitemaps = []

    if result["status"] != 200:
        return sitemaps

    for line in result["content"].splitlines():

        line = line.strip()

        match = re.match(
            r"^Sitemap:\s*(.+)$",
            line,
            re.I
        )

        if match:
            sitemap_url = match.group(1).strip()

            if sitemap_url:
                sitemaps.append(
                    urljoin(robots_url, sitemap_url)
                )

    return list(dict.fromkeys(sitemaps))


def is_valid_sitemap(url):
    result = fetch_url(url)

    if result["status"] != 200:
        return False

    root = parse_xml(result["content"])

    if root is None:
        return False

    root_name = get_tag_name(root.tag)

    return root_name in ["sitemapindex", "urlset"]


def discover_sitemaps(input_url):
    parsed = urlparse(input_url)

    # Direct XML sitemap input
    if parsed.path.lower().endswith((".xml", ".xml.gz")):
        return [input_url]

    # 1. Check robots.txt
    sitemaps = find_sitemaps_in_robots(input_url)

    if sitemaps:
        return list(dict.fromkeys(sitemaps))

    # 2. Check common sitemap locations
    discovered = []

    for path in COMMON_SITEMAP_PATHS:

        test_url = input_url.rstrip("/") + path

        if is_valid_sitemap(test_url):
            discovered.append(test_url)

    return list(dict.fromkeys(discovered))


# ============================================================
# RECURSIVE SITEMAP INDEX RESOLUTION
# ============================================================

def resolve_sitemap_tree(
    sitemap_url,
    final_sitemaps,
    visited,
    errors
):

    if sitemap_url in visited:
        return

    visited.add(sitemap_url)

    result = fetch_url(sitemap_url)

    if result["status"] != 200:
        errors.append(
            f"{sitemap_url} - HTTP {result['status']} "
            f"{result['error'] or ''}"
        )
        return

    root = parse_xml(result["content"])

    if root is None:
        errors.append(
            f"{sitemap_url} - Invalid XML"
        )
        return

    root_name = get_tag_name(root.tag)

    # Sitemap index
    if root_name == "sitemapindex":

        for sitemap in root:

            if get_tag_name(sitemap.tag) != "sitemap":
                continue

            loc = get_child_text(sitemap, "loc")

            if loc:
                child_url = urljoin(
                    result["final_url"],
                    loc
                )

                resolve_sitemap_tree(
                    child_url,
                    final_sitemaps,
                    visited,
                    errors
                )

    # Individual URL sitemap
    elif root_name == "urlset":

        final_sitemaps.append(
            result["final_url"]
        )

    else:
        errors.append(
            f"{sitemap_url} - Unsupported XML root: {root_name}"
        )


# ============================================================
# EXTRACT URLS FROM INDIVIDUAL SITEMAP
# ============================================================

def extract_sitemap_urls(sitemap_url):

    result = fetch_url(sitemap_url)

    if result["status"] != 200:
        return []

    root = parse_xml(result["content"])

    if root is None:
        return []

    if get_tag_name(root.tag) != "urlset":
        return []

    rows = []

    for url_element in root:

        if get_tag_name(url_element.tag) != "url":
            continue

        loc = get_child_text(
            url_element,
            "loc"
        )

        lastmod = get_child_text(
            url_element,
            "lastmod"
        )

        if not loc:
            continue

        row = {
            "Full URL": loc,
            "Last Modified": lastmod or "N/A",
            "URL Path / Slug": get_url_path(loc)
        }

        rows.append(row)

    return rows


# ============================================================
# SITEMAP WORKSHEET NAME
# ============================================================

def get_sitemap_sheet_name(sitemap_url, index):

    parsed = urlparse(sitemap_url)

    filename = parsed.path.rstrip("/").split("/")[-1]

    filename = re.sub(
        r"\.xml(?:\.gz)?$",
        "",
        filename,
        flags=re.I
    )

    filename = unquote(filename)

    filename = re.sub(
        r'[\\/*?:\[\]]',
        "_",
        filename
    )

    filename = filename.strip(" _")

    if not filename:
        filename = "Sitemap"

    # Excel worksheet names have a 31-character limit
    filename = filename[:31]

    return filename


def make_unique_sheet_name(name, used_names):

    original = name
    counter = 2

    while name.lower() in used_names:

        suffix = f"_{counter}"

        name = original[:31 - len(suffix)] + suffix

        counter += 1

    used_names.add(name.lower())

    return name


# ============================================================
# CREATE EXCEL WORKBOOK
# EACH SITEMAP GETS A SEPARATE WORKSHEET
# ============================================================

def create_sitemap_excel(sitemap_results):

    output = io.BytesIO()

    used_names = set()

    with pd.ExcelWriter(
        output,
        engine="openpyxl"
    ) as writer:

        summary_rows = []

        # Create one worksheet for each sitemap
        for index, (sitemap_url, data) in enumerate(
            sitemap_results.items(),
            start=1
        ):

            sheet_name = get_sitemap_sheet_name(
                sitemap_url,
                index
            )

            sheet_name = make_unique_sheet_name(
                sheet_name,
                used_names
            )

            df = pd.DataFrame(
                data,
                columns=URL_COLUMNS
            )

            df.to_excel(
                writer,
                sheet_name=sheet_name,
                index=False
            )

            summary_rows.append({
                "Sitemap Worksheet": sheet_name,
                "Sitemap XML URL": sitemap_url,
                "Total URLs": len(df)
            })

            worksheet = writer.sheets[sheet_name]

            # Header formatting
            for cell in worksheet[1]:

                cell.font = Font(
                    bold=True,
                    color="FFFFFF"
                )

                cell.fill = PatternFill(
                    start_color="1F4E78",
                    end_color="1F4E78",
                    fill_type="solid"
                )

                cell.alignment = Alignment(
                    vertical="center"
                )

            # Freeze header row
            worksheet.freeze_panes = "A2"

            # Enable filters
            worksheet.auto_filter.ref = (
                worksheet.dimensions
            )

            # Column widths
            widths = {
                "A": 65,
                "B": 22,
                "C": 55
            }

            for column, width in widths.items():
                worksheet.column_dimensions[
                    column
                ].width = width

        # Summary worksheet at the beginning
        summary_df = pd.DataFrame(summary_rows)

        summary_df.to_excel(
            writer,
            sheet_name="Summary",
            index=False
        )

        summary_ws = writer.sheets["Summary"]

        for cell in summary_ws[1]:

            cell.font = Font(
                bold=True,
                color="FFFFFF"
            )

            cell.fill = PatternFill(
                start_color="1F4E78",
                end_color="1F4E78",
                fill_type="solid"
            )

        summary_ws.freeze_panes = "A2"
        summary_ws.auto_filter.ref = summary_ws.dimensions

        summary_ws.column_dimensions["A"].width = 30
        summary_ws.column_dimensions["B"].width = 75
        summary_ws.column_dimensions["C"].width = 18

    output.seek(0)

    return output.getvalue()


# ============================================================
# SCAN WEBSITE
# ============================================================

def scan_website(website_url):

    errors = []

    discovered_sitemaps = discover_sitemaps(
        website_url
    )

    if not discovered_sitemaps:
        return {
            "sitemaps": {},
            "errors": [
                "No sitemap found. Check robots.txt and common sitemap locations."
            ]
        }

    final_sitemaps = []

    visited = set()

    for sitemap_url in discovered_sitemaps:

        resolve_sitemap_tree(
            sitemap_url,
            final_sitemaps,
            visited,
            errors
        )

    # Remove duplicate sitemap URLs
    final_sitemaps = list(
        dict.fromkeys(final_sitemaps)
    )

    if not final_sitemaps:

        return {
            "sitemaps": {},
            "errors": errors or [
                "No valid URL-set sitemap files found."
            ]
        }

    sitemap_results = {}

    # Fetch individual sitemap files concurrently
    max_workers = min(
        8,
        max(1, len(final_sitemaps))
    )

    with ThreadPoolExecutor(
        max_workers=max_workers
    ) as executor:

        futures = {
            executor.submit(
                extract_sitemap_urls,
                sitemap_url
            ): sitemap_url

            for sitemap_url in final_sitemaps
        }

        for future in as_completed(futures):

            sitemap_url = futures[future]

            try:
                data = future.result()

                sitemap_results[sitemap_url] = data

            except Exception as e:

                errors.append(
                    f"{sitemap_url} - {str(e)}"
                )

                sitemap_results[sitemap_url] = []

    # Preserve the original sitemap order
    sitemap_results = {
        url: sitemap_results[url]
        for url in final_sitemaps
        if url in sitemap_results
    }

    return {
        "sitemaps": sitemap_results,
        "errors": errors
    }


# ============================================================
# MAIN HEADER
# ============================================================

st.markdown(
    '<div class="main-title">🗺️ Sitemap Discovery & Extractor</div>',
    unsafe_allow_html=True
)

st.markdown(
    '<div class="sub-title">'
    'Discover XML sitemaps and extract URLs into separate Excel worksheets.'
    '</div>',
    unsafe_allow_html=True
)


# ============================================================
# INPUT SECTION
# ============================================================

st.markdown("### Enter Website URL")

col1, col2 = st.columns([4, 1])

with col1:

    website_input = st.text_input(
        "Website URL",
        placeholder="https://example.com",
        label_visibility="collapsed"
    )

with col2:

    scan_button = st.button(
        "🔍 Extract Sitemap",
        type="primary",
        use_container_width=True
    )


# ============================================================
# RUN SCAN
# ============================================================

if scan_button:

    if not website_input.strip():

        st.error("Please enter a website URL.")

    else:

        try:

            website_url = normalize_url(
                website_input
            )

            st.session_state["sitemap_scan"] = None

            with st.status(
                "Discovering and extracting sitemaps...",
                expanded=True
            ) as status:

                st.write("Checking robots.txt...")
                time.sleep(0.2)

                scan_result = scan_website(
                    website_url
                )

                sitemap_results = scan_result["sitemaps"]

                total_urls = sum(
                    len(data)
                    for data in sitemap_results.values()
                )

                st.write(
                    f"Individual sitemap files found: "
                    f"{len(sitemap_results)}"
                )

                st.write(
                    f"Total URLs extracted: {total_urls}"
                )

                status.update(
                    label="Sitemap extraction completed",
                    state="complete",
                    expanded=False
                )

            st.session_state["sitemap_scan"] = {
                "website": website_url,
                "sitemaps": sitemap_results,
                "errors": scan_result["errors"]
            }

        except Exception as e:

            st.error(
                f"Unable to process website: {str(e)}"
            )


# ============================================================
# DISPLAY RESULTS
# ============================================================

scan = st.session_state.get(
    "sitemap_scan"
)

if scan:

    sitemap_results = scan["sitemaps"]

    total_sitemaps = len(sitemap_results)

    total_urls = sum(
        len(data)
        for data in sitemap_results.values()
    )

    st.markdown("---")

    st.markdown("### 📊 Extraction Summary")

    m1, m2, m3 = st.columns(3)

    m1.metric(
        "Sitemap Files",
        total_sitemaps
    )

    m2.metric(
        "Total URLs",
        total_urls
    )

    m3.metric(
        "Website",
        urlparse(scan["website"]).netloc
    )

    # --------------------------------------------------------
    # SITEMAP TABLE
    # --------------------------------------------------------

    st.markdown("### 📋 Individual Sitemap Details")

    summary_rows = []

    for sitemap_url, data in sitemap_results.items():

        summary_rows.append({
            "Sitemap XML": sitemap_url,
            "Total URLs": len(data),
            "Status": (
                "Extracted"
                if data
                else "Empty / Unreadable"
            )
        })

    if summary_rows:

        summary_df = pd.DataFrame(
            summary_rows
        )

        st.dataframe(
            summary_df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Sitemap XML": st.column_config.LinkColumn(
                    "Sitemap XML",
                    width="large"
                )
            }
        )

    else:

        st.warning(
            "No individual sitemap URL sets were extracted."
        )

    # --------------------------------------------------------
    # INDIVIDUAL SITEMAP PREVIEW
    # --------------------------------------------------------

    st.markdown("### 🔎 Sitemap URL Preview")

    if sitemap_results:

        sitemap_options = list(
            sitemap_results.keys()
        )

        selected_sitemap = st.selectbox(
            "Select Sitemap",
            sitemap_options,
            format_func=lambda x: (
                urlparse(x).path.split("/")[-1]
            )
        )

        selected_data = sitemap_results[
            selected_sitemap
        ]

        if selected_data:

            preview_df = pd.DataFrame(
                selected_data,
                columns=URL_COLUMNS
            )

            st.dataframe(
                preview_df,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Full URL": st.column_config.LinkColumn(
                        "Full URL",
                        width="large"
                    )
                }
            )

        else:

            st.info(
                "No URLs were extracted from this sitemap."
            )

    # --------------------------------------------------------
    # DOWNLOAD EXCEL
    # --------------------------------------------------------

    st.markdown("---")

    st.markdown("### 📥 Download Sitemap Data")

    if sitemap_results and total_urls > 0:

        domain = get_website_domain(
            scan["website"]
        )

        excel_data = create_sitemap_excel(
            sitemap_results
        )

        filename = f"{domain}_sitemap.xlsx"

        st.download_button(
            label="⬇️ Download All Sitemaps (Excel)",
            data=excel_data,
            file_name=filename,
            mime=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            type="primary",
            use_container_width=True
        )

        st.caption(
            "All sitemap files are included in one Excel workbook. "
            "Each sitemap has its own worksheet, along with a Summary tab."
        )

    else:

        st.warning(
            "No URLs available to download."
        )

    # --------------------------------------------------------
    # ERRORS / DIAGNOSTICS
    # --------------------------------------------------------

    if scan["errors"]:

        with st.expander(
            "⚠️ Sitemap Discovery Warnings",
            expanded=False
        ):

            for error in scan["errors"]:
                st.warning(error)

    else:

        st.success(
            "All discovered sitemap files were processed without reported errors."
        )


# ============================================================
# FOOTER
# ============================================================

st.markdown("---")

st.caption(
    "Sitemap Discovery & Extractor | XML Sitemap URL Extraction"
)
