# Bulk import

Creates and updates many records at once from a spreadsheet. It complements
the setup data import of SENAITE, which only creates records and is meant for
new sites. The setup data import is not changed.

The form is available at `/bulk_import` and linked from `/import`. It requires
the permission `senaite.core: Manage Bika`.

## Workbook

* Each sheet is named after a portal type, e.g. `AnalysisService`. Sheets of
  other types are ignored and reported.
* The first row contains the field names. The second and the third row are for
  information only. The records start in the fourth row, like in the setup
  data sheets.
* Empty cells and missing columns do not change the record. It is therefore
  not possible to clear a value.
* The records are identified by code or by title, whatever is chosen in the
  form. The value of the `uid` column has priority, and allows to change both.
* References are given by code, title or UID.
* Fields with several values contain one value per line.
* Dates have the format `YYYY-MM-DD`, durations look like `1d 2h 30m`.

## Import

The preview runs the import and aborts the transaction, so it shows what will
be stored and not only what the workbook contains. The import keeps the changes
of all the rows, or none if there is any error. It is refused when its outcome
is not the one displayed by the preview.

Modified records are validated, reindexed and added to the audit log in the
same way as when they are saved with the edit form.

## Support further types

Register a named adapter of the portal. The name is the portal type:

    class Methods(BulkImportType):
        portal_type = "Method"
        code_field = "method_id"
        unique_fields = ("title", )

        def get_container(self):
            return api.get_senaite_setup().methods

    <adapter
        name="Method"
        for="Products.CMFPlone.interfaces.IPloneSiteRoot"
        factory=".types.Methods"
        />

The columns are the fields of the edit form that have a converter.

## Support further fields

Register a multi adapter of the field and `IReferenceResolver` that provides
`IFieldConverter`. See `converters.py` for examples. Fields that contain
records, such as the interim fields, are not supported yet.
