---
name: file-operations
description: Creating, editing, comparing and converting files of any type - text, code, JSON/YAML, CSV, Excel, Word, PDF.
keywords: [file, files, edit, update, compare, diff, merge, convert, rename, csv, excel, word, docx, pdf, json, yaml, xml, rewrite, create]
allowed_tools: []
---

# File operations

- Read before editing: `read_file` (text) or `read_document` (xlsx/docx/pdf/csv/json); change with the smallest `edit_file`, not whole rewrites.
- Compare with `compare_files` (files or folders) and summarise what changed and why it matters.
- For bulk or format-specific work no tool covers (e.g. rewrite an Excel sheet, convert a format), use `create_python_tool` with the standard library or an installed package; show the plan first.
- Keep a backup copy (`copy_path`) before large changes; never delete without approval.
- Do not read or write secret files (.env, keys); report their existence only.
