# -*- coding: utf-8 -*-

from zope.interface import Attribute
from zope.interface import Interface


class IBulkImportType(Interface):
    """Portal type that can be created and updated by the bulk import

    Named adapter of the portal. The name is the portal type, which is also
    the name of the sheet in the workbook.
    """

    links = Attribute("List of `Link` from the columns to other records")
    defaults = Attribute("Cells of the new rows without a value in the sheet")

    def get_container():
        """Returns the folder where new records are created
        """

    def get_fields():
        """Returns the name -> field mapping of the supported columns
        """


class IBulkImportTable(Interface):
    """Table of a portal type that can be updated by the bulk import

    A table is a field with a list of records, e.g. the interim fields of a
    calculation. Named adapter of the portal. The name is the name of the
    sheet in the workbook, so it cannot be longer than 31 characters.
    """

    portal_type = Attribute("Portal type of the records with the table")
    field_name = Attribute("Name of the field that contains the table")
    key_columns = Attribute("Names of the columns that identify a line")
    links = Attribute("List of `Link` from the columns to other records")
    defaults = Attribute("Cells of the new rows without a value in the sheet")

    def get_table_field(resolver):
        """Returns the `ITableField` of the table
        """

    def get_converters(resolver):
        """Returns the name -> `IFieldConverter` mapping of the columns
        """

    def get_form(obj, lines):
        """Returns the form data the validators of the field might look for
        """


class ITableField(Interface):
    """Uniform access to the lines of a field that contains a table

    Multi adapter of the field and the reference resolver. A line is a
    dictionary with the value of each column.
    """

    def get_columns():
        """Returns the names of the columns
        """

    def get_title(name):
        """Returns the title of the column
        """

    def is_required(name):
        """Returns whether each line needs a value for the column
        """

    def get_converter(name):
        """Returns the `IFieldConverter` of the column, None if not supported
        """

    def get_lines(obj):
        """Returns a copy of the stored lines
        """

    def get_new_line():
        """Returns a line with the default values
        """

    def validate_cell(obj, name, value):
        """Validates a single value

        :raises ValueError: when the value is not valid
        """

    def prepare(obj, lines):
        """Returns the lines to store, which are copies of the given ones

        Contains the values the form submits together with the columns.
        """

    def get_submitted(lines):
        """Returns the lines as the form would submit them

        The validators of the form do not expect anything else.
        """

    def validate(obj, lines):
        """Validates the whole table. The rules of the record are validated
        afterwards

        :raises ValueError: when the table is not valid
        """


class IReferenceResolver(Interface):
    """Converts references to other objects from and to readable names
    """


class IFieldConverter(Interface):
    """Converts the value of a field from and to the value of a cell

    Multi adapter of the field and the reference resolver. Fields without a
    converter are not available for the bulk import.
    """

    def to_cell(context, value):
        """Converts the raw field value to the value of the cell
        """

    def to_value(context, cell):
        """Converts the value of the cell to the value to set to the field

        :raises ValueError: when the cell cannot be converted
        """
