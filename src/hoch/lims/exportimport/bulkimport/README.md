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
* Any character can be used in the texts. The exceptions are the ones of
  SENAITE: the keyword of a service and the prefix of a sample type are limited
  to some characters, and the description of some types cannot contain closing
  HTML tags. Characters that look the same are the same when records and
  options are searched, no matter how they are encoded, but are stored as they
  are given. Spaces at the beginning and at the end are removed.
* Texts that do not fit into a cell (32767 characters) are left out of the
  export, so they are not changed.
* Formulas need a value, that can be an empty text. Files that were not created
  by a spreadsheet application must be opened and saved with one before.
* Dates have the format `YYYY-MM-DD`, durations look like `1d 2h 30m`.

## Import

The preview runs the import and aborts the transaction, so it shows what will
be stored and not only what the workbook contains. The import keeps the changes
of all the rows, or none if there is any error. It is refused when its outcome
is not the one displayed by the preview.

Modified records are validated, reindexed and added to the audit log in the
same way as when they are saved with the edit form.

All the values of a row are validated together before they are stored, because
some of them depend on each other, e.g. the limits of a service. Errors the
record had before do not prevent the update, unless they depend on one of the
values that change. If the lines of a table are in the same workbook, the values
that depend on them are validated at the end. See `validation.py`.

The import is stricter than the edit form in these cases:

* Codes and titles must be unique, because they identify the records. SENAITE
  allows services with the same title and instruments with the same asset
  number. See `unique_fields`.
* The limits of a service must be numbers.

It is less strict in this case: the edit form of a service only offers the
methods, instruments and calculations that are active and fit to each other,
while the import accepts any of them.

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

The columns are the fields of the edit form that have a converter. The
validators that are registered for the edit form are called as well. They get
neither a form nor a widget, so those that require one are skipped.

## Support tables

A table is a field with a list of records, like the interim fields of a
calculation. It does not matter whether this is an Archetypes `RecordsField` or
a Dexterity `DataGridField`. Each table has its own sheet, with one line per
row. The column `record` contains the code, title or UID of the record.

Lines are added or updated, depending on the operation selected in the form.
Lines that are not in the sheet are kept, they are never removed. The key
columns identify a line, so their value cannot be changed.

The spreadsheet of a type can be downloaded together with a sheet for each of
its tables. New records and their lines can be imported at once. If the code or
the title of a record is changed in its sheet, the other sheets can refer to it
by the new name or by the one it had before.

Only what is particular of the table has to be declared:

    class ProfileServices(BulkImportTable):
        portal_type = "AnalysisProfile"
        field_name = "services"
        key_columns = ("uid", )
        links = (Link("uid", ["AnalysisService"]), )

    <adapter
        name="Profile services"
        for="Products.CMFPlone.interfaces.IPloneSiteRoot"
        factory=".tables.ProfileServices"
        />

The name of the adapter is the name of the sheet, with 31 characters at most.
See `tests/test_bulkimport_tables.py` for more examples.

Some validators of Archetypes fields read the values from the request. Override
`get_form` if the widget of the field submits them in its own way, like the one
of the specification ranges does. They are not validated otherwise.

If the form submits further values together with the columns, register an
`ITableField` for the field and override `prepare`. The ranges of the
specifications are an example, because they contain the UID of the service.

## Links between records

Both types and tables can declare links. A link describes a column that refers
to another record, the conditions this record has to fulfil and the columns
that are filled from it:

    links = (
        Link("Method", ["Method"],
             conditions={"title": Column("ProtocolID")},
             fill={"Unit": "unit"}),
    )

* The condition is fulfilled if the field of the linked record has a value in
  common with a `Column` of the same row, with a `RecordField` of the record
  that contains the table or with a fixed `Value`. The values are compared as
  they are stored, e.g. a checked checkbox of an Archetypes table is `on`.
* Conditions also tell apart records with the same name.
* If a record is given, the conditions whose column or field is empty are not
  checked.
* New rows without a value for the column are linked to the only record that
  fulfils all the conditions. It is an error if there are several.
* The columns are filled when the link is set or changed, unless they have a
  value in the sheet. Empty values of the linked record are not copied. The
  preview displays the filled values.
* A column that does not exist in the record is not stored, and only fills the
  others: `Link("template", ["AnalysisService"], fill={"Unit": "Unit"})`.
* `value` is the field to store instead of the UID, e.g. the keyword.
* The links are resolved in the given order, so a link can fill the column of
  the next one.

`defaults` contains the cells of the new rows without a value in the sheet.

The sheets are processed in the order of their links, so a workbook can contain
new records together with others that refer to them.

## Links between lines

`Link` refers to a record, and `LineLink` to a single line in the table of
another record. It declares the table and the values the line must have:

    links = (
        LineLink("copy_from", SpecRanges,
                 lines={"keyword": Column("keyword")},
                 conditions={"SampleType": RecordField("SampleType")},
                 fill={"min": "min", "max": "max"}),
    )

* The column names the record that contains the line. The record needs exactly
  one line that fulfils `lines`, everything else is an error. This includes a
  missing value of the row for one of them.
* `conditions` are the ones of the record, like in the other links.
* New rows without a value for the column are linked to the only line of all
  the records that fulfils both `conditions` and `lines`, if there is one.
* The columns are filled from the columns of the line.
* Types can also link to a line, not only tables.
* If the table is in the same workbook, its sheet is processed before, except
  for the tables of the same type. Within the same sheet, only the changes of
  the previous rows are considered.

The position of a line is never used to refer to it, because it changes when
lines are added or removed.

## Support further fields

Register a multi adapter of the field and `IReferenceResolver` that provides
`IFieldConverter`. See `converters.py` for examples.
