Reconstruct any financial tables on this page into clean row/column structure from the raw text and raw table data provided.

Respond with a single JSON object matching exactly this shape:
{
  "tables": [
    {
      "title": "<table title as printed, or empty string>",
      "column_headers": ["<fiscal year / date exactly as printed>", "..."],
      "rows": [
        {"label": "<row label exactly as printed>", "values": ["<value as printed>", "..."], "row_note_refs": []}
      ]
    }
  ],
  "loose_text": "<any page text not captured in a table>",
  "currency_mentions": ["<any currency codes/symbols found on this page>"],
  "unit_scale_mentions": ["<any unit-scale phrases found, e.g. \"in thousands of AED\">"]
}

Repair common extraction artifacts: merged cells, wrapped labels spanning two lines, subtotal indentation. Do not rename labels — keep exact wording from the document.
