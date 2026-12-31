# -*- coding: utf-8 -*-

from collections import OrderedDict

from bika.lims import api
from hoch.lims.exportimport.bulkimport.converters import ATReferenceConverter
from hoch.lims.exportimport.bulkimport.converters import ReferenceConverter
from hoch.lims.exportimport.bulkimport.converters import to_text
from hoch.lims.exportimport.bulkimport.converters import to_texts
from hoch.lims.exportimport.bulkimport.utils import get_field_value


class Column(object):
    """Value of another column of the same row
    """

    def __init__(self, name):
        self.name = name

    def get_value(self, row):
        return row.get_value(self.name)


class RecordField(object):
    """Value of a field of the record that contains the table
    """

    def __init__(self, name):
        self.name = name

    def get_value(self, row):
        return get_field_value(row.context, self.name)


class Value(object):
    """Fixed value
    """

    def __init__(self, value):
        self.value = value

    def get_value(self, row):
        return self.value


class Link(object):
    """Link from a column to another record

    The record is searched by code, title or UID, and has to fulfil the
    conditions. New rows without a value for the column are linked to the only
    record that fulfils all the conditions, if there are any.

    Once the row is linked, the columns to fill get their value from the
    linked record, unless they have a value in the sheet.
    """

    def __init__(self, column, portal_types, conditions=None, fill=None,
                 value=None, title=None):
        """
        :param column: name of the column. If this is not a column of the
            record or table, it is only used to fill the others
        :param portal_types: types of the records the column can be linked to
        :param conditions: field name of the linked record -> `Column`,
            `RecordField` or `Value` it must have a value in common with
        :param fill: column name -> field name of the linked record, or
            function that returns the value for the linked record
        :param value: name of the field of the linked record to store in the
            column instead of the UID, e.g. its code
        :param title: title of a column that is only used to fill the others
        """
        self.column = column
        self.portal_types = tuple(portal_types)
        self.conditions = OrderedDict(conditions or {})
        self.fill = OrderedDict(fill or {})
        self.value = value
        self.title = title


class LinkConverter(ATReferenceConverter):
    """Converter for the columns that are described by a link
    """

    def __init__(self, link, resolver):
        super(LinkConverter, self).__init__(None, resolver)
        self.link = link

    def is_multi_valued(self):
        return False

    def get_allowed_types(self):
        return self.link.portal_types

    def to_cell(self, context, value):
        if self.link.value:
            return to_text(value)
        return super(LinkConverter, self).to_cell(context, value)

    def to_value(self, context, cell):
        uid = super(LinkConverter, self).to_value(context, cell)
        if self.link.value:
            return get_field_value(
                api.get_object_by_uid(uid), self.link.value)
        return uid


def get_converters(columns, links, resolver, get_converter):
    """Returns the converters of the supported columns by column name

    :param columns: names of the columns
    :param get_converter: function that returns the converter of a column that
        is not described by a link, None if it is not supported
    """
    links = dict((link.column, link) for link in links)
    converters = OrderedDict()
    for name in columns:
        converter = get_converter(name)
        link = links.get(name)
        if isinstance(converter, ReferenceConverter):
            # columns of a table might not know the types they refer to
            is_known = hasattr(converter.field, "allowed_types")
            converter = converter if is_known else None
            link = None if is_known else link
        if link:
            converter = LinkConverter(link, resolver)
        if converter is not None:
            converters[name] = converter
    return converters


class RowData(object):
    """Cells of a row together with the stored values, if any

    The same for a record and for a line of a table.
    """

    def __init__(self, context, cells, converters, current=None):
        """
        :param context: record the row belongs to
        :param cells: value of the cells by column name
        :param current: function that returns the stored value of a column,
            None if the row is new
        """
        self.context = context
        self.cells = OrderedDict(cells)
        self.converters = converters
        self.current = current

    @property
    def is_new(self):
        return self.current is None

    def get_stored(self, name):
        if self.is_new or name not in self.converters:
            return None
        return self.current(name)

    def get_cell(self, name):
        """Returns the stored value as shown in a cell
        """
        if self.is_new or name not in self.converters:
            return u""
        return self.converters[name].to_cell(self.context, self.current(name))

    def get_value(self, name):
        """Returns the value the column will have
        """
        if name in self.cells and name in self.converters:
            return self.converters[name].to_value(
                self.context, self.cells[name])
        return self.get_stored(name)


class LinkResolver(object):
    """Resolves the links of the rows of a sheet
    """

    def __init__(self, links, converters, resolver):
        self.links = links
        self.columns = dict((link.column, link) for link in links)
        self.converters = converters
        self.resolver = resolver

    def get_extra_columns(self):
        """Returns the columns that are only used to fill the others
        """
        return [link.column for link in self.links
                if link.column not in self.converters]

    def apply(self, row):
        """Links the row and fills the dependent columns

        :param row: `RowData`. Its cells are modified: those of the links
            contain UIDs afterwards
        :returns: list of (column name, error)
        """
        errors = []
        for link in self.links:
            try:
                uid = self.get_uid(link, row)
                if uid:
                    self.set_link(link, row, uid)
            except ValueError as exc:
                errors.append((link.column, exc))
        for name in self.get_extra_columns():
            row.cells.pop(name, None)
        return errors

    def get_uid(self, link, row):
        """Returns the UID of the record to link, None to not change it

        :raises ValueError: when there is not exactly one such record
        """
        name = to_text(row.cells.get(link.column))
        conditions = self.get_conditions(link, row)
        if name:
            if name == to_text(row.get_cell(link.column)):
                return None
            # conditions that depend on an empty value cannot be checked
            known = [item for item in conditions if item[1]]
            return self.resolver.resolve(name, link.portal_types, known)
        if not row.is_new or not conditions:
            return None
        if not all(texts for field_name, texts in conditions):
            return None
        return self.resolver.resolve_conditions(link.portal_types, conditions)

    def normalize(self, row, name):
        """Returns the cell of the row as it would be exported
        """
        if name in self.columns:
            row.cells[name] = self.get_uid(self.columns[name], row)
        return to_text(self.converters[name].to_cell(
            row.context, row.get_value(name)))

    def get_conditions(self, link, row):
        """Returns a list of (field name, texts it must have in common)
        """
        return [(name, to_texts(source.get_value(row)))
                for name, source in link.conditions.items()]

    def set_link(self, link, row, uid):
        """Sets the UID to the row and fills the dependent columns
        """
        row.cells[link.column] = uid
        stored = to_texts(row.get_stored(link.column))
        if stored and stored == to_texts(row.get_value(link.column)):
            return
        linked = api.get_object_by_uid(uid)
        for name, source in link.fill.items():
            if name in row.cells:
                continue
            if callable(source):
                value = source(linked)
            else:
                value = get_field_value(linked, source)
            if isinstance(value, (list, tuple)):
                value = u"\n".join(map(to_text, value))
            if to_text(value):
                row.cells[name] = value
