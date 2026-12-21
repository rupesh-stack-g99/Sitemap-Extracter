
import streamlit as st
import requests
import pandas as pd
import xml.etree.ElementTree as ET
import re
from urllib.parse import urlparse
from datetime import datetime
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor

# --------------------------------------------------
# 1. PAGE CONFIGURATION
# --------------------------------------------------

st.set_page_config(
    page_title="Growth99 Sitemap Extractor",
    page_icon="🗺️",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# --------------------------------------------------
# 2. CSS
# --------------------------------------------------

st.markdown("""
<style>
.block-container {
    padding-top: 2rem;
    padding-bottom: 3rem;
}

.main-title {
    font-size: 30px;
    font-weight: 700;
}

.stButton button {
    border-radius: 8px;
    font-weight: 600;
}

.status-box {
    padding: 15px;
    border-radius: 8px;
    background: #e8f5e9;
    border: 1px solid #a5d6a7;
    margin-bottom: 15px;
}
</style>
""", unsafe_allow_html=True)

# --------------------------------------------------
# 3. CONFIGURATION
# --------------------------------------------------

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; Growth99SitemapExtractor/1.0)"
}

TIMEOUT = 20

COMMON_SITEMAPS = [
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/wp-sitemap.xml",
    "/sitemap/sitemap-index.xml",
    "/post-sitemap.xml"
]

# --------------------------------------------------
# 4. URL NORMALIZATION
# --------------------------------------------------

def normalize_url(url):

    url = url.strip()

    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url

    return url.rstrip("/")


# --------------------------------------------------
# 5. FETCH URL
# --------------------------------------------------

def fetch_url(url):

    try:

        response = requests.get(
            url,
            headers=HEADERS,
            timeout=TIMEOUT,
            allow_redirects=True
        )

        return {
            "status": response.status_code,
            "content": response.text,
            "final_url": response.url
        }

    except requests.RequestException:

        return {
            "status": 0,
            "content": "",
            "final_url": url
        }


# --------------------------------------------------
# 6. DISCOVER SITEMAPS FROM ROBOTS.TXT
# --------------------------------------------------

def find_sitemaps_in_robots(base_url):

    robots_url = base_url + "/robots.txt"

    response = fetch_url(robots_url)

    sitemaps = []

    if response["status"] == 200:

        for line in response["content"].splitlines():

            match = re.match(
                r"^\s*Sitemap:\s*(.+)$",
                line,
                re.I
            )

            if match:

                sitemaps.append(match.group(1).strip())

    return list(dict.fromkeys(sitemaps))


# --------------------------------------------------
# 7. FALLBACK SITEMAP DISCOVERY
# --------------------------------------------------

def discover_sitemaps(base_url):

    discovered = find_sitemaps_in_robots(base_url)

    if discovered:
        return discovered

    for path in COMMON_SITEMAPS:

        sitemap_url = base_url + path

        response = fetch_url(sitemap_url)

        if response["status"] == 200:

            content = response["content"]

            if re.search(
                r"<(sitemapindex|urlset)\b",
                content,
                re.I
            ):

                discovered.append(sitemap_url)
                break

    return discovered


# --------------------------------------------------
# 8. XML CLEANING
# --------------------------------------------------

def sanitize_xml(content):

    content = content.strip()

    content = content.lstrip("\ufeff")

    content = re.sub(
        r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[a-fA-F0-9]+);)",
        "&amp;",
        content
    )

    return content


# --------------------------------------------------
# 9. XML TAG HELPER
# --------------------------------------------------

def get_tag(element, tag_name):

    for child in element:

        if child.tag.split("}")[-1] == tag_name:

            return (child.text or "").strip()

    return ""


# --------------------------------------------------
# 10. RECURSIVE SITEMAP RESOLUTION
# --------------------------------------------------

def resolve_sitemap_tree(
    sitemap_url,
    final_sitemaps,
    visited
):

    if sitemap_url in visited:
        return

    visited.add(sitemap_url)

    response = fetch_url(sitemap_url)

    if response["status"] != 200:
        return

    try:

        content = sanitize_xml(response["content"])

        root = ET.fromstring(content)

        root_name = root.tag.split("}")[-1]

        if root_name == "sitemapindex":

            for sitemap in root:

                if sitemap.tag.split("}")[-1] == "sitemap":

                    loc = get_tag(sitemap, "loc")

                    if loc:

                        resolve_sitemap_tree(
                            loc,
                            final_sitemaps,
                            visited
                        )

        elif root_name == "urlset":

            final_sitemaps.append(sitemap_url)

    except ET.ParseError:

        # Regex fallback for malformed XML

        content = response["content"]

        if re.search(r"<sitemapindex\b", content, re.I):

            matches = re.findall(
                r"<loc[^>]*>(.*?)</loc>",
                content,
                re.I | re.S
            )

            for loc in matches:

                resolve_sitemap_tree(
                    loc.strip(),
                    final_sitemaps,
                    visited
                )

        elif re.search(r"<urlset\b", content, re.I):

            final_sitemaps.append(sitemap_url)


# --------------------------------------------------
# 11. URL PATH EXTRACTION
# --------------------------------------------------

def get_url_path(url):

    try:

        parsed = urlparse(url)

        return parsed.path or "/"

    except Exception:

        return "/"


# --------------------------------------------------
# 12. EXTRACT URL DETAILS
# --------------------------------------------------

def parse_urlset(sitemap_url):

    results = []

    response = fetch_url(sitemap_url)

    if response["status"] != 200:
        return results

    try:

        content = sanitize_xml(response["content"])

        root = ET.fromstring(content)

        for url_element in root:

            if url_element.tag.split("}")[-1] != "url":
                continue

            loc = get_tag(url_element, "loc")

            if not loc:
                continue

            lastmod = get_tag(url_element, "lastmod") or "N/A"

            results.append({
                "Full URL": loc,
                "Last Modified": lastmod,
                "URL Path / Slug": get_url_path(loc)
            })

    except ET.ParseError:

        # Regex fallback

        blocks = re.findall(
            r"<url\b[^>]*>(.*?)</url>",
            response["content"],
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

            loc = loc_match.group(1).strip()

            lastmod = (
                lastmod_match.group(1).strip()
                if lastmod_match else "N/A"
            )

            results.append({
                "Full URL": loc,
                "Last Modified": lastmod,
                "URL Path / Slug": get_url_path(loc)
            })

    return results


# --------------------------------------------------
# 13. EXCEL / CSV EXPORT
# --------------------------------------------------

def create_csv(data):

    df = pd.DataFrame(data)

    return df.to_csv(index=False).encode("utf-8-sig")


# --------------------------------------------------
# 14. MAIN APPLICATION
# --------------------------------------------------

st.markdown(
    '<div class="main-title">🗺️ Growth99 Sitemap Extractor</div>',
    unsafe_allow_html=True
)

st.write(
    "Discover website sitemaps and extract all indexed URLs "
    "with their last modified dates."
)

st.divider()

website_url = st.text_input(
    "Enter Website URL",
    placeholder="https://example.com"
)

scan_button = st.button(
    "🔍 Discover & Extract Sitemap",
    type="primary",
    use_container_width=True
)

# --------------------------------------------------
# 15. RUN EXTRACTION
# --------------------------------------------------

if scan_button:

    if not website_url.strip():

        st.error("Please enter a valid website URL.")

    else:

        base_url = normalize_url(website_url)

        parsed = urlparse(base_url)

        if not parsed.netloc or parsed.scheme not in ("http", "https"):

            st.error("Please enter a valid website URL.")

            st.stop()

        with st.spinner("Discovering website sitemaps..."):

            discovered = discover_sitemaps(base_url)

        if not discovered:

            st.error(
                "No sitemap found. The website may not have "
                "a public sitemap or may be blocking automated access."
            )

            st.stop()

        st.success(
            f"Found {len(discovered)} sitemap entry point(s)."
        )

        final_sitemaps = []
        visited = set()

        progress = st.progress(0)

        for index, sitemap in enumerate(discovered):

            resolve_sitemap_tree(
                sitemap,
                final_sitemaps,
                visited
            )

            progress.progress(
                (index + 1) / len(discovered)
            )

        final_sitemaps = list(dict.fromkeys(final_sitemaps))

        if not final_sitemaps:

            st.error(
                "Sitemap entry point found, but no valid URL sets "
                "could be extracted."
            )

            st.stop()

        # Extract individual sitemap data

        sitemap_results = {}

        all_urls = []

        with st.spinner("Extracting sitemap URLs..."):

            with ThreadPoolExecutor(max_workers=5) as executor:

                extracted = list(
                    executor.map(
                        parse_urlset,
                        final_sitemaps
                    )
                )

            for sitemap_url, data in zip(final_sitemaps, extracted):

                if data:

                    sitemap_name = (
                        urlparse(sitemap_url).path.split("/")[-1]
                        or "Sitemap"
                    )

                    sitemap_results[sitemap_url] = {
                        "name": sitemap_name,
                        "data": data
                    }

                    all_urls.extend(data)

        if not all_urls:

            st.warning("No URLs could be extracted.")

            st.stop()

        # --------------------------------------------------
        # SUMMARY
        # --------------------------------------------------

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
            "Scan Date",
            datetime.now().strftime("%d %b %Y")
        )

        st.markdown(
            f"""
            <div class="status-box">
            <strong>Extraction Completed Successfully</strong><br>
            Website: {base_url}<br>
            Sitemap Files: {len(sitemap_results)}<br>
            Total URLs: {len(all_urls)}
            </div>
            """,
            unsafe_allow_html=True
        )

        # --------------------------------------------------
        # ALL URLS
        # --------------------------------------------------

        st.subheader("All Extracted URLs")

        all_df = pd.DataFrame(all_urls)

        st.dataframe(
            all_df,
            use_container_width=True,
            hide_index=True
        )

        st.download_button(
            "⬇️ Download All URLs (CSV)",
            data=create_csv(all_urls),
            file_name="sitemap_all_urls.csv",
            mime="text/csv",
            use_container_width=True
        )

        # --------------------------------------------------
        # INDIVIDUAL SITEMAPS
        # --------------------------------------------------

        st.divider()

        st.subheader("Individual Sitemap Details")

        for sitemap_url, result in sitemap_results.items():

            with st.expander(
                f"{result['name']} — {len(result['data'])} URLs"
            ):

                st.caption(sitemap_url)

                df = pd.DataFrame(result["data"])

                st.dataframe(
                    df,
                    use_container_width=True,
                    hide_index=True
                )

                st.download_button(
                    "Download This Sitemap (CSV)",
                    data=create_csv(result["data"]),
                    file_name=f"{result['name']}.csv",
                    mime="text/csv",
                    key=f"download_{sitemap_url}"
                )

        st.success("Sitemap extraction completed!")
