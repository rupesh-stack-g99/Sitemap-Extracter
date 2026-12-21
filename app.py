
def create_sitemap_excel(sitemap_results):

    output = BytesIO()

    used_names = set()

    with pd.ExcelWriter(
        output,
        engine="openpyxl"
    ) as writer:

        for index, (sitemap_url, result) in enumerate(
            sitemap_results.items()
        ):

            # Get sitemap name
            sheet_name = result["name"]

            # Excel sheet name restrictions
            sheet_name = re.sub(
                r'[\\/*?:\[\]]',
                '_',
                sheet_name
            )

            sheet_name = sheet_name[:31] or f"Sitemap_{index + 1}"

            # Ensure unique worksheet names
            original_name = sheet_name
            counter = 1

            while sheet_name.lower() in used_names:

                suffix = f"_{counter}"
                sheet_name = original_name[:31-len(suffix)] + suffix
                counter += 1

            used_names.add(sheet_name.lower())

            # Create individual worksheet
            df = pd.DataFrame(
                result["data"],
                columns=URL_COLUMNS
            )

            df.to_excel(
                writer,
                sheet_name=sheet_name,
                index=False
            )

            # Format worksheet
            ws = writer.sheets[sheet_name]

            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions

            ws.column_dimensions["A"].width = 65
            ws.column_dimensions["B"].width = 22
            ws.column_dimensions["C"].width = 45

    output.seek(0)

    return output.getvalue()
