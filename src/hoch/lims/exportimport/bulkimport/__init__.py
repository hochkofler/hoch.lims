# -*- coding: utf-8 -*-
"""Bulk import: create and update existing records from a spreadsheet

See `README.md` in this folder for the format of the workbook and for how to
support further portal types and fields.
"""

# Operation modes
MODE_CREATE = "create"
MODE_UPDATE = "update"
MODE_UPSERT = "upsert"
MODES = (MODE_CREATE, MODE_UPDATE, MODE_UPSERT)

# How the records are identified
MATCH_CODE = "code"
MATCH_TITLE = "title"
MATCHES = (MATCH_CODE, MATCH_TITLE)

# Name of the optional column that identifies a record by its UID
UID_COLUMN = "uid"

# Name of the column of the sheets with tables that refers to the record
RECORD_COLUMN = "record"
