# -*- coding: utf-8 -*-

from collections import namedtuple
from collections import OrderedDict

import six
from bika.lims import api
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport import UID_COLUMN
from hoch.lims.exportimport.bulkimport.converters import to_text
from hoch.lims.exportimport.bulkimport.types import get_raw_value
from openpyxl import load_workbook
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from senaite.core.i18n import translate as t

# The first row contains the names of the fields, followed by two rows with
# information for the user. This is also the layout of the setup data sheets.
HEADER_ROWS = 3

XLSX_MIMETYPE = \
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

Sheet = namedtuple("Sheet", ["name", "columns", "rows"])
Row = namedtuple("Row", ["number", "values", "errors"])


def read_workbook(data):
    """Reads the sheets of the workbook

    :param data: content of the xlsx file
    :returns: list of `Sheet`, with the cells that are not empty by column
    """
    workbook = load_workbook(six.BytesIO(data), data_only=True)
    return map(read_sheet, workbook.worksheets)


def read_sheet(worksheet):
    """Reads the columns and rows of a worksheet
    """
    columns = []
    rows = []
    for number, cells in enumerate(worksheet.iter_rows(), start=1):
        if number == 1:
            columns = [to_text(cell.value) for cell in cells]
            continue
        if number <= HEADER_ROWS:
            continue
        row = Row(number, OrderedDict(), [])
        for index, cell in enumerate(cells):
            if to_text(cell.value) == u"":
                continue
            column = columns[index]
            if cell.data_type == "e":
                row.errors.append(u"{}: {}".format(
                    column, to_text(cell.value)))
            row.values[column] = cell.value
        if row.values:
            rows.append(row)
    return Sheet(worksheet.title, columns, rows)


def write_row(worksheet, number, values):
    """Writes a row, with text that is never taken as a formula
    """
    for index, value in enumerate(values, start=1):
        cell = worksheet.cell(row=number, column=index)
        if isinstance(value, six.string_types):
            value = ILLEGAL_CHARACTERS_RE.sub(u"", api.safe_unicode(value))
            cell.set_explicit_value(value, "s")
            # keep codes like 0012 as they are when the user edits them
            cell.number_format = "@"
        else:
            cell.value = value


def set_widths(worksheet, count, width=24):
    for index in range(1, count + 1):
        worksheet.column_dimensions[get_column_letter(index)].width = width


def save_workbook(workbook):
    output = six.BytesIO()
    workbook.save(output)
    return output.getvalue()


def get_field_title(field):
    """Returns the translated label of an Archetypes or Dexterity field
    """
    widget = getattr(field, "widget", None)
    title = getattr(widget, "label", None) or getattr(field, "title", None)
    return t(title or u"")


def create_template(import_type, resolver, with_data=False):
    """Creates the workbook to create or update records of a type

    :param with_data: whether to add the existing records
    :returns: content of the xlsx file
    """
    fields = import_type.get_fields()
    converters = import_type.get_converters(resolver)

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = import_type.portal_type
    worksheet.freeze_panes = worksheet.cell(row=HEADER_ROWS + 1, column=1)

    columns = [UID_COLUMN] + list(converters)
    titles = [u"UID"]
    hints = [t(_(u"bulkimport_hint_uid",
                 default=u"Only for existing records, do not change"))]
    for name in converters:
        titles.append(get_field_title(fields[name]))
        required = getattr(fields[name], "required", False)
        hints.append(t(_(u"bulkimport_hint_required", default=u"Required"))
                     if required else u"")

    write_row(worksheet, 1, columns)
    write_row(worksheet, 2, titles)
    write_row(worksheet, 3, hints)
    set_widths(worksheet, len(columns))
    for number in range(1, HEADER_ROWS + 1):
        for cell in worksheet[number]:
            cell.font = Font(bold=number == 1, italic=number > 1)

    objects = import_type.get_objects() if with_data else []
    for number, obj in enumerate(objects, start=HEADER_ROWS + 1):
        values = [obj.UID()]
        for name, converter in converters.items():
            value = get_raw_value(obj, fields[name])
            values.append(converter.to_cell(obj, value))
        write_row(worksheet, number, values)

    return save_workbook(workbook)


def create_report(report):
    """Creates the workbook with the outcome of a bulk import

    :param report: `ImportReport` of the bulk import
    :returns: content of the xlsx file
    """
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Report"
    header = [
        t(_(u"bulkimport_sheet", default=u"Sheet")),
        t(_(u"bulkimport_row", default=u"Row")),
        t(_(u"bulkimport_record", default=u"Record")),
        t(_(u"bulkimport_action", default=u"Action")),
        t(_(u"bulkimport_field", default=u"Field")),
        t(_(u"bulkimport_old_value", default=u"Current value")),
        t(_(u"bulkimport_new_value", default=u"New value")),
        t(_(u"bulkimport_errors", default=u"Errors")),
    ]
    write_row(worksheet, 1, header)
    set_widths(worksheet, len(header))
    number = 1
    for row in report.rows:
        base = [row.sheet, row.number, row.name, row.action]
        errors = u"\n".join(row.errors)
        for change in row.changes or [(u"", u"", u"")]:
            number += 1
            write_row(worksheet, number, base + list(change) + [errors])
    return save_workbook(workbook)
