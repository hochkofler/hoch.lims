# -*- coding: utf-8 -*-

from zope.interface import Interface


class IBulkImportType(Interface):
    """Portal type that can be created and updated by the bulk import

    Named adapter of the portal. The name is the portal type, which is also
    the name of the sheet in the workbook.
    """

    def get_container():
        """Returns the folder where new records are created
        """

    def get_fields():
        """Returns the name -> field mapping of the supported columns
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
