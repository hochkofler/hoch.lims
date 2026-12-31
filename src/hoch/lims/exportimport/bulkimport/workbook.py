# -*- coding: utf-8 -*-

import re
import zipfile
from collections import namedtuple
from collections import OrderedDict

import six
from bika.lims import api
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport import RECORD_COLUMN
from hoch.lims.exportimport.bulkimport import UID_COLUMN
from hoch.lims.exportimport.bulkimport.converters import \
    ILLEGAL_CHARACTERS
from hoch.lims.exportimport.bulkimport.converters import to_text
from hoch.lims.exportimport.bulkimport.utils import get_raw_value
from hoch.lims.exportimport.bulkimport.utils import translate as t
from openpyxl import Workbook
from openpyxl.cell.text import Text
from openpyxl.reader.excel import ExcelReader
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.xml.constants import SHARED_STRINGS
from openpyxl.xml.constants import SHEET_MAIN_NS
from openpyxl.xml.functions import fromstring

# The first row contains the names of the fields, followed by two rows with
# information for the user. This is also the layout of the setup data sheets.
HEADER_ROWS = 3

FORMULA_REGEX = re.compile(r"<(\w+:)?f[ />]")

# Characters that are not allowed in XML are written as `_x000D_`, and a text
# that looks like that as `_x005F_x000D_`
ESCAPED_REGEX = re.compile(u"_x([0-9A-Fa-f]{4})_")
ESCAPE_REGEX = re.compile(u"_(?=x[0-9A-Fa-f]{4}_)")

# Maximum number of characters of a cell, see `get_length`
MAX_LENGTH = 32767

XLSX_MIMETYPE = \
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

Sheet = namedtuple("Sheet", ["name", "columns", "rows"])
Row = namedtuple("Row", ["number", "values", "errors"])


class WorkbookReader(ExcelReader):
    """Reader that keeps the texts as they are in the file

    The original one removes parts of the escaped characters. They cannot be
    told apart from the text afterwards.
    """

    def read_strings(self):
        part = self.package.find(SHARED_STRINGS)
        if part is None:
            return
        root = fromstring(self.archive.read(part.PartName[1:]))
        self.shared_strings = [
            Text.from_tree(node).content
            for node in root.findall("{%s}si" % SHEET_MAIN_NS)]


def load_workbook(data, data_only=False):
    """Loads the workbook

    :param data: content of the xlsx file
    :param data_only: whether to read the values instead of the formulas
    """
    reader = WorkbookReader(six.BytesIO(data), data_only=data_only)
    reader.read()
    return reader.wb


def unescape(value):
    """Returns the value with the characters that are escaped in the file
    """
    if not isinstance(value, six.string_types):
        return value
    return ESCAPED_REGEX.sub(
        lambda match: six.unichr(int(match.group(1), 16)), value)


def escape(value):
    """Returns the text the way it has to be written to the file
    """
    return ESCAPE_REGEX.sub(u"_x005F_", value)


def read_workbook(data):
    """Reads the sheets of the workbook

    :param data: content of the xlsx file
    :returns: list of `Sheet`, with the cells that are not empty by column
    """
    workbook = load_workbook(data, data_only=True)
    if not has_formulas(data):
        return map(read_sheet, workbook.worksheets)
    formulas = load_workbook(data)
    return map(read_sheet, workbook.worksheets, formulas.worksheets)


def has_formulas(data):
    """Returns whether there are formulas in any sheet of the workbook
    """
    archive = zipfile.ZipFile(six.BytesIO(data))
    return any(
        FORMULA_REGEX.search(archive.read(name)) for name in archive.namelist()
        if name.startswith("xl/worksheets/") and name.endswith(".xml"))


def read_sheet(worksheet, formulas=None):
    """Reads the columns and rows of a worksheet

    :param formulas: the same worksheet with the formulas instead of values
    """
    columns = []
    rows = []
    for number, cells in enumerate(worksheet.iter_rows(), start=1):
        if number == 1:
            columns = [to_text(unescape(cell.value)) for cell in cells]
            continue
        if number <= HEADER_ROWS:
            continue
        row = Row(number, OrderedDict(), [])
        for index, cell in enumerate(cells):
            column = columns[index]
            value = unescape(cell.value)
            if to_text(value) == u"":
                # an empty text is the result of the formula
                if formulas and cell.data_type not in ("s", "str") and \
                        formulas.cell(
                            row=number, column=index + 1).data_type == "f":
                    # the file was not saved by a spreadsheet application
                    row.errors.append(u"{}: {}".format(column, t(_(
                        u"bulkimport_error_formula",
                        default=u"The formula has no value, open the file in "
                                u"a spreadsheet application and save it"))))
                continue
            if cell.data_type == "e":
                row.errors.append(u"{}: {}".format(
                    column, to_text(value)))
            row.values[column] = value
        if row.values or row.errors:
            rows.append(row)
    return Sheet(worksheet.title, columns, rows)


def write_row(worksheet, number, values, shorten=False):
    """Writes a row, with text that is never taken as a formula

    :param shorten: whether to cut the texts that do not fit into a cell off,
        they are left out otherwise
    """
    for index, value in enumerate(values, start=1):
        cell = worksheet.cell(row=number, column=index)
        if isinstance(value, six.string_types):
            value = ILLEGAL_CHARACTERS.sub(u"", api.safe_unicode(value))
            value = escape(value)
            if get_length(value) > MAX_LENGTH:
                # an empty cell does not change the record, but a text that is
                # cut off would replace the whole one
                if not shorten:
                    continue
                value = value[:MAX_LENGTH // 2] + u"\u2026"
            cell.set_explicit_value(value, "s")
            # keep codes like 0012 as they are when the user edits them
            cell.number_format = "@"
        else:
            cell.value = value


def get_length(text):
    """Returns the length of the text for a spreadsheet application

    Characters like the emojis count twice.
    """
    return len(text.encode("utf-16-le")) // 2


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


def create_template(import_type, resolver, with_data=False,
                    with_tables=False):
    """Creates the workbook to create or update records of a type

    :param with_data: whether to add the existing records
    :param with_tables: whether to add a sheet for each table of the records
    :returns: content of the xlsx file
    """
    sheets = [get_type_sheet(import_type, resolver, with_data)]
    if with_tables:
        for name, table in resolver.get_tables(import_type.portal_type):
            sheets.append(get_table_sheet(name, table, resolver, with_data))
    return create_workbook(sheets)


def create_table_template(name, table, resolver, with_data=False):
    """Creates the workbook to add or update the lines of a table

    :param name: name of the sheet
    :param with_data: whether to add the existing lines
    :returns: content of the xlsx file
    """
    return create_workbook([
        get_table_sheet(name, table, resolver, with_data)])


def get_type_sheet(import_type, resolver, with_data=False):
    """Returns the name, header and rows of the sheet of a type
    """
    fields = import_type.get_fields()
    converters = import_type.get_converters(resolver)

    header = [(UID_COLUMN, u"UID", t(_(
        u"bulkimport_hint_uid",
        default=u"Only for existing records, do not change")))]
    for name in converters:
        required = getattr(fields[name], "required", False)
        header.append((name, get_field_title(fields[name]),
                       get_required_hint(required)))

    header.extend(get_link_header(import_type.links, converters))

    rows = []
    for obj in import_type.get_objects() if with_data else []:
        values = [obj.UID()]
        for name, converter in converters.items():
            value = get_raw_value(obj, fields[name])
            values.append(converter.to_cell(obj, value))
        rows.append(values)

    return import_type.portal_type, header, rows


def get_table_sheet(name, table, resolver, with_data=False):
    """Returns the name, header and rows of the sheet of a table
    """
    table_field = table.get_table_field(resolver)
    converters = table.get_converters(resolver)

    header = [(RECORD_COLUMN, t(_(u"bulkimport_record", default=u"Record")),
               t(_(u"bulkimport_hint_record",
                   default=u"Code, title or UID of the record")))]
    for column in converters:
        if column in table.key_columns:
            hint = t(_(u"bulkimport_hint_key",
                       default=u"Identifies the line, do not change"))
        else:
            hint = get_required_hint(table_field.is_required(column))
        header.append((column, t(table_field.get_title(column)), hint))

    header.extend(get_link_header(table.links, converters))

    rows = []
    portal_types = (table.portal_type, )
    items = resolver.get_items(table.portal_type) if with_data else []
    for obj in map(api.get_object, items):
        record = resolver.get_name(api.get_uid(obj), portal_types)
        for line in table_field.get_lines(obj):
            rows.append([record] + [
                converter.to_cell(obj, line.get(column))
                for column, converter in converters.items()])

    return name, header, rows


def get_link_header(links, converters):
    """Returns the header of the columns that are only used to fill others
    """
    hint = t(_(u"bulkimport_hint_link",
               default=u"Fills other columns, is not stored"))
    return [(link.column, t(link.title or link.column), hint)
            for link in links if link.column not in converters]


def get_required_hint(required):
    if not required:
        return u""
    return t(_(u"bulkimport_hint_required", default=u"Required"))


def create_workbook(sheets):
    """Creates a workbook with the sheets

    :param sheets: list of (name, header, rows)
    :returns: content of the xlsx file
    """
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, header, rows in sheets:
        write_sheet(workbook.create_sheet(name), header, rows)
    return save_workbook(workbook)


def write_sheet(worksheet, header, rows):
    """Writes the header and the rows of a sheet

    :param header: list of (column name, title, hint)
    :param rows: list with the values of each row
    """
    worksheet.freeze_panes = worksheet.cell(row=HEADER_ROWS + 1, column=1)
    set_widths(worksheet, len(header))
    for number, values in enumerate(zip(*header), start=1):
        write_row(worksheet, number, values)
        for cell in worksheet[number]:
            cell.font = Font(bold=number == 1, italic=number > 1)
    for number, values in enumerate(rows, start=HEADER_ROWS + 1):
        write_row(worksheet, number, values)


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
            write_row(worksheet, number, base + list(change) + [errors],
                      shorten=True)
    return save_workbook(workbook)
