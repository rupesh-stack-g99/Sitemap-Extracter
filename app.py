
import streamlit as st
import requests
import pandas as pd
import xml.etree.ElementTree as ET
import re
import gzip
from urllib.parse import urlparse, urljoin
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from html import unescape

# ==================================================
# 1. PAGE CONFIGURATION
# ==================================================

st.set_page_config(
    page_title="Growth99 Sitemap Extractor",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# ==================================================
# 2. CUSTOM CSS
# ==================================================

st.markdown("""
<style>

.block-container {
    padding-top: 2rem;
    padding-bottom: 3rem;
}

.main-title {
    font-size: 30px;
    font-weight: 700;
    margin-bottom: 5px;
}

.subtitle {
    color: #777;
    font-size: 15px;
    margin-bottom: 20px;
}

.stButton button {
    border-radius: 8px;
    font-weight: 600;
}

.metric-card {
    padding: 15px;
    border: 1px solid #e5e7eb;
    border-radius: 10px;
}

</style>
""", unsafe_allow_html=True)

# ==================================================
# 3. CONFIGURATION
# ==================================================

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/xml,text/xml,text/plain,*/*"
}

TIMEOUT = 30
MAX_WORKERS = 5

COMMON_SITEMAPS = [
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/sitemap-index.xml",
    "/wp-sitemap.xml",
    "/sitemap/sitemap-index.xml",
    "/post-sitemap.xml",
    "/page-sitemap.xml",
    "/sitemap.xml.gz",
    "/sitemap_index.xml.gz"
]

URL_COLUMNS = [
    "Full URL",
    "Last Modified",
    "URL Path / Slug"
]

# ==================================================
# 4. NORMALIZE WEBSITE URL
# ==================================================

def normalize_url(url):

    url = url.strip()

    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url

    parsed = urlparse(url)

    if not parsed.netloc:
        raise ValueError("Invalid website URL.")

    return url.rstrip("/")


# ==================================================
# 5. FETCH URL
# ==================================================

def fetch_url(url):

    try:

        response = requests.get(
            url,
            headers=HEADERS,
            timeout=TIMEOUT,
            allow_redirects=True
        )

        content = response.content

        # Detect and decompress gzip files
        if content[:2] == b"\x1f\x8b":

            try:
                content = gzip.decompress(content)
            except Exception:
                pass

        text_content = content.decode(
            "utf-8",
            errors="replace"
        )

        return {
            "status": response.status_code,
            "content": text_content,
            "final_url": response.url,
            "error": ""
        }

    except requests.RequestException as e:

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


# ==================================================
# 6. CHECK VALID SITEMAP XML
# ==================================================

def is_valid_sitemap(content):

    if not content:
        return False

    try:

        root = ET.fromstring(content)

        root_name = root.tag.split("}")[-1].lower()

        return root_name in ["urlset", "sitemapindex"]

    except ET.ParseError:

        return bool(
            re.search(
                r"<(sitemapindex|urlset)\b",
                content,
                re.I
            )
        )


# ==================================================
# 7. DISCOVER SITEMAPS THROUGH ROBOTS.TXT
# ==================================================

def find_sitemaps_in_robots(base_url):

    robots_url = urljoin(
        base_url.rstrip("/") + "/",
        "robots.txt"
    )

    response = fetch_url(robots_url)

    sitemaps = []

    if response["status"] == 200:

        for line in response["content"].splitlines():

            match = re.match(
                r"^\s*Sitemap:\s*(.+?)\s*$",
                line,
                re.I
            )

            if match:

                sitemap_url = match.group(1).strip()

                sitemap_url = urljoin(
                    response["final_url"],
                    sitemap_url
                )

                sitemaps.append(sitemap_url)

    return list(dict.fromkeys(sitemaps)), response


# ==================================================
# 8. SITEMAP DISCOVERY
# ==================================================

def discover_sitemaps(input_url):

    discovered = []
    diagnostics = []

    # Direct sitemap URL support
    if re.search(
        r"\.(xml|xml\.gz)(\?.*)?$",
        input_url,
        re.I
    ):

        response = fetch_url(input_url)

        diagnostics.append({
            "URL": input_url,
            "Source": "Direct Sitemap URL",
            "HTTP Status": response["status"],
            "Result": (
                "Valid sitemap"
                if response["status"] == 200
                and is_valid_sitemap(response["content"])
                else "Invalid or inaccessible sitemap"
            )
        })

        if (
            response["status"] == 200
            and is_valid_sitemap(response["content"])
        ):

            return [response["final_url"]], diagnostics

        return [], diagnostics

    base_url = input_url.rstrip("/")

    # Step 1: robots.txt
    robots_sitemaps, robots_response = find_sitemaps_in_robots(
        base_url
    )

    diagnostics.append({
        "URL": urljoin(base_url + "/", "robots.txt"),
        "Source": "robots.txt",
        "HTTP Status": robots_response["status"],
        "Result": (
            f"{len(robots_sitemaps)} sitemap(s) declared"
            if robots_sitemaps
            else "No sitemap declaration found"
        )
    })

    discovered.extend(robots_sitemaps)

    # Step 2: Check common sitemap locations
    for path in COMMON_SITEMAPS:

        sitemap_url = urljoin(
            base_url + "/",
            path.lstrip("/")
        )

        response = fetch_url(sitemap_url)

        valid = (
            response["status"] == 200
            and is_valid_sitemap(response["content"])
        )

        diagnostics.append({
            "URL": sitemap_url,
            "Source": "Common Sitemap Location",
            "HTTP Status": response["status"],
            "Result": (
                "Valid sitemap"
                if valid
                else "Not a valid sitemap"
            )
        })

        if valid:

            discovered.append(response["final_url"])

    # Remove duplicate sitemap references
    discovered = list(dict.fromkeys(discovered))

    return discovered, diagnostics


# ==================================================
# 9. XML SANITIZATION
# ==================================================

def sanitize_xml(content):

    content = content.strip()

    content = content.lstrip("\ufeff")

    content = re.sub(
        r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[a-fA-F0-9]+);)",
        "&amp;",
        content
    )

    return content


# ==================================================
# 10. XML TAG HELPER
# ==================================================

def get_tag(element, tag_name):

    for child in element:

        current_tag = child.tag.split("}")[-1].lower()

        if current_tag == tag_name.lower():

            return (child.text or "").strip()

    return ""


# ==================================================
# 11. EXTRACT URL PATH
# ==================================================

def get_url_path(url):

    try:

        parsed = urlparse(url)

        return parsed.path or "/"

    except Exception:

        return "/"


# ==================================================
# 12. RECURSIVE SITEMAP RESOLUTION
# ==================================================

def resolve_sitemap_tree(
    sitemap_url,
    final_sitemaps,
    visited,
    errors
):

    if sitemap_url in visited:
        return

    visited.add(sitemap_url)

    response = fetch_url(sitemap_url)

    if response["status"] != 200:

        errors.append({
            "Sitemap URL": sitemap_url,
            "Issue": (
                response["error"]
                if response["error"]
                else f"HTTP {response['status']}"
            )
        })

        return

    content = sanitize_xml(response["content"])

    try:

        root = ET.fromstring(content)

        root_name = root.tag.split("}")[-1].lower()

        if root_name == "sitemapindex":

            for sitemap in root:

                if sitemap.tag.split("}")[-1].lower() == "sitemap":

                    loc = get_tag(sitemap, "loc")

                    if loc:

                        child_url = urljoin(
                            response["final_url"],
                            loc
                        )

                        resolve_sitemap_tree(
                            child_url,
                            final_sitemaps,
                            visited,
                            errors
                        )

        elif root_name == "urlset":

            final_sitemaps.append(response["final_url"])

    except ET.ParseError:

        # Regex fallback for malformed XML

        if re.search(
            r"<sitemapindex\b",
            content,
            re.I
        ):

            matches = re.findall(
                r"<loc[^>]*>(.*?)</loc>",
                content,
                re.I | re.S
            )

            for loc in matches:

                child_url = urljoin(
                    response["final_url"],
                    unescape(loc.strip())
                )

                resolve_sitemap_tree(
                    child_url,
                    final_sitemaps,
                    visited,
                    errors
                )

        elif re.search(
            r"<urlset\b",
            content,
            re.I
        ):

            final_sitemaps.append(response["final_url"])

        else:

            errors.append({
                "Sitemap URL": sitemap_url,
                "Issue": "Unable to parse sitemap XML"
            })


# ==================================================
# 13. PARSE INDIVIDUAL URLSET
# ==================================================

def parse_urlset(sitemap_url):

    results = []

    response = fetch_url(sitemap_url)

    if response["status"] != 200:

        return results, f"HTTP {response['status']}"

    content = sanitize_xml(response["content"])

    try:

        root = ET.fromstring(content)

        for url_element in root:

            if url_element.tag.split("}")[-1].lower() != "url":
                continue

            loc = get_tag(url_element, "loc")

            if not loc:
                continue

            lastmod = get_tag(
                url_element,
                "lastmod"
            ) or "N/A"

            results.append({
                "Full URL": loc,
                "Last Modified": lastmod,
                "URL Path / Slug": get_url_path(loc)
            })

    except ET.ParseError:

        # Regex fallback

        blocks = re.findall(
            r"<url\b[^>]*>(.*?)</url>",
            content,
            re.I | re.S
        )

        for block in blocks:

            loc_match = re.search(
                r"<loc[^>]*>(.*?)</loc>",
                block,
                re.I | re.S
            )

            lastmod_match = re.search(
                r"<lastmod[^>]*>(.*?)</lastmod>",
                block,
                re.I | re.S
            )

            if not loc_match:
                continue

            loc = unescape(
                loc_match.group(1).strip()
            )

            lastmod = (
                unescape(lastmod_match.group(1).strip())
                if lastmod_match
                else "N/A"
            )

            results.append({
                "Full URL": loc,
                "Last Modified": lastmod,
                "URL Path / Slug": get_url_path(loc)
            })

    return results, ""


# ==================================================
# 14. EXTRACT ALL SITEMAPS
# ==================================================

def extract_all_sitemaps(final_sitemaps):

    sitemap_results = {}
    extraction_errors = []

    with ThreadPoolExecutor(
        max_workers=MAX_WORKERS
    ) as executor:

        futures = {
            executor.submit(
                parse_urlset,
                sitemap
            ): sitemap

            for sitemap in final_sitemaps
        }

        for future in as_completed(futures):

            sitemap_url = futures[future]

            try:

                data, error = future.result()

                if data:

                    sitemap_name = (
                        urlparse(sitemap_url).path.split("/")[-1]
                        or "Sitemap"
                    )

                    sitemap_results[sitemap_url] = {
                        "name": sitemap_name,
                        "data": data
                    }

                elif error:

                    extraction_errors.append({
                        "Sitemap URL": sitemap_url,
                        "Issue": error
                    })

            except Exception as e:

                extraction_errors.append({
                    "Sitemap URL": sitemap_url,
                    "Issue": str(e)
                })

    return sitemap_results, extraction_errors


# ==================================================
# 15. CSV GENERATION
# ==================================================

def create_csv(data):

    df = pd.DataFrame(
        data,
        columns=URL_COLUMNS
    )

    return df.to_csv(
        index=False
    ).encode("utf-8-sig")


# ==================================================
# 16. MAIN APPLICATION UI
# ==================================================

st.markdown(
    '<div class="main-title">⚡ Growth99 Sitemap Extractor</div>',
    unsafe_allow_html=True
)

st.markdown(
    '<div class="subtitle">'
    'Discover website sitemaps and extract all URLs with their last modified dates.'
    '</div>',
    unsafe_allow_html=True
)

st.divider()

website_url = st.text_input(
    "Enter Website URL or Sitemap URL",
    placeholder="https://example.com",
    help="You can enter a main website URL or a direct sitemap.xml URL."
)

scan_button = st.button(
    "🔍 Discover & Extract Sitemap",
    type="primary",
    use_container_width=True
)

# ==================================================
# 17. EXECUTE SCAN
# ==================================================

if scan_button:

    if not website_url.strip():

        st.error("Please enter a website URL.")

        st.stop()

    try:

        base_url = normalize_url(website_url)

    except ValueError:

        st.error("Please enter a valid website URL.")

        st.stop()

    st.session_state.pop("sitemap_scan_results", None)

    # --------------------------------------------------
    # DISCOVER SITEMAPS
    # --------------------------------------------------

    with st.spinner("Discovering website sitemaps..."):

        discovered, diagnostics = discover_sitemaps(
            base_url
        )

    # --------------------------------------------------
    # DISCOVERY DIAGNOSTICS
    # --------------------------------------------------

    if not discovered:

        st.error("No valid sitemap discovered.")

        st.warning(
            "The website may not have a public sitemap, "
            "or the server may be blocking automated requests."
        )

        st.subheader("Discovery Diagnostics")

        st.dataframe(
            pd.DataFrame(diagnostics),
            use_container_width=True,
            hide_index=True
        )

        st.info(
            "Tip: Try entering the direct sitemap URL, "
            "for example https://example.com/sitemap.xml"
        )

        st.stop()

    st.success(
        f"Discovered {len(discovered)} sitemap entry point(s)."
    )

    # --------------------------------------------------
    # RESOLVE SITEMAP INDEXES
    # --------------------------------------------------

    final_sitemaps = []
    visited = set()
    resolution_errors = []

    progress_bar = st.progress(0)

    status_text = st.empty()

    for index, sitemap in enumerate(discovered):

        status_text.write(
            f"Resolving sitemap {index + 1} of {len(discovered)}..."
        )

        resolve_sitemap_tree(
            sitemap,
            final_sitemaps,
            visited,
            resolution_errors
        )

        progress_bar.progress(
            (index + 1) / len(discovered)
        )

    final_sitemaps = list(
        dict.fromkeys(final_sitemaps)
    )

    status_text.empty()
    progress_bar.empty()

    if not final_sitemaps:

        st.error(
            "Sitemap entry points were found, "
            "but no valid URL sets could be extracted."
        )

        if resolution_errors:

            st.dataframe(
                pd.DataFrame(resolution_errors),
                use_container_width=True,
                hide_index=True
            )

        st.stop()

    # --------------------------------------------------
    # EXTRACT URLS
    # --------------------------------------------------

    with st.spinner(
        f"Extracting URLs from {len(final_sitemaps)} sitemap files..."
    ):

        sitemap_results, extraction_errors = extract_all_sitemaps(
            final_sitemaps
        )

    # --------------------------------------------------
    # COMBINE RESULTS
    # --------------------------------------------------

    all_urls = []

    for result in sitemap_results.values():

        all_urls.extend(result["data"])

    if not all_urls:

        st.error(
            "Sitemap files were found, but no URLs could be extracted."
        )

        if extraction_errors:

            st.dataframe(
                pd.DataFrame(extraction_errors),
                use_container_width=True,
                hide_index=True
            )

        st.stop()

    # --------------------------------------------------
    # SAVE RESULTS IN SESSION STATE
    # --------------------------------------------------

    st.session_state["sitemap_scan_results"] = {
        "website": base_url,
        "sitemap_results": sitemap_results,
        "all_urls": all_urls,
        "diagnostics": diagnostics,
        "errors": resolution_errors + extraction_errors,
        "scan_date": datetime.now().strftime(
            "%d %b %Y %H:%M:%S"
        )
    }


# ==================================================
# 18. DISPLAY RESULTS
# ==================================================

if "sitemap_scan_results" in st.session_state:

    scan = st.session_state["sitemap_scan_results"]

    sitemap_results = scan["sitemap_results"]
    all_urls = scan["all_urls"]

    st.divider()

    st.subheader("Extraction Summary")

    col1, col2, col3 = st.columns(3)

    col1.metric(
        "Sitemap Files",
        len(sitemap_results)
    )

    col2.metric(
        "Total URLs Extracted",
        len(all_urls)
    )

    col3.metric(
        "Unique URLs",
        len(set(
            row["Full URL"] for row in all_urls
        ))
    )

    st.success("Sitemap extraction completed successfully!")

    st.caption(
        f"Website: {scan['website']} | "
        f"Scan Date: {scan['scan_date']}"
    )

    # --------------------------------------------------
    # ALL URLS
    # --------------------------------------------------

    st.divider()

    st.subheader("All Extracted URLs")

    all_df = pd.DataFrame(
        all_urls,
        columns=URL_COLUMNS
    )

    st.dataframe(
        all_df,
        use_container_width=True,
        hide_index=True
    )

    st.download_button(
        label="⬇️ Download All URLs (CSV)",
        data=create_csv(all_urls),
        file_name="sitemap_all_urls.csv",
        mime="text/csv",
        use_container_width=True
    )

    # --------------------------------------------------
    # INDIVIDUAL SITEMAP RESULTS
    # --------------------------------------------------

    st.divider()

    st.subheader("Individual Sitemap Details")

    for index, (sitemap_url, result) in enumerate(
        sitemap_results.items()
    ):

        with st.expander(
            f"{result['name']} — {len(result['data'])} URLs"
        ):

            st.caption(sitemap_url)

            df = pd.DataFrame(
                result["data"],
                columns=URL_COLUMNS
            )

            st.dataframe(
                df,
                use_container_width=True,
                hide_index=True
            )

            st.download_button(
                label="⬇️ Download This Sitemap (CSV)",
                data=create_csv(result["data"]),
                file_name=f"sitemap_{index + 1}.csv",
                mime="text/csv",
                key=f"download_sitemap_{index}"
            )

    # --------------------------------------------------
    # DIAGNOSTICS
    # --------------------------------------------------

    if scan["diagnostics"]:

        with st.expander("Sitemap Discovery Diagnostics"):

            st.dataframe(
                pd.DataFrame(scan["diagnostics"]),
                use_container_width=True,
                hide_index=True
            )

    # --------------------------------------------------
    # ERRORS
    # --------------------------------------------------

    if scan["errors"]:

        with st.expander(
            f"Extraction Issues ({len(scan['errors'])})"
        ):

            st.dataframe(
                pd.DataFrame(scan["errors"]),
                use_container_width=True,
                hide_index=True
            )

