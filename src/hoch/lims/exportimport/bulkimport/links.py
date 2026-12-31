# -*- coding: utf-8 -*-

from collections import OrderedDict
from itertools import islice

from bika.lims import api
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport.converters import ATReferenceConverter
from hoch.lims.exportimport.bulkimport.converters import ReferenceConverter
from hoch.lims.exportimport.bulkimport.converters import to_key
from hoch.lims.exportimport.bulkimport.converters import to_text
from hoch.lims.exportimport.bulkimport.converters import to_texts
from hoch.lims.exportimport.bulkimport.interfaces import IFieldConverter
from hoch.lims.exportimport.bulkimport.utils import decode
from hoch.lims.exportimport.bulkimport.utils import get_field_value
from hoch.lims.exportimport.bulkimport.utils import translate as t
from zope.component import queryMultiAdapter


class Column(object):
    """Value of another column of the same row
    """

    def __init__(self, name):
        self.name = name

    def get_value(self, row):
        if self.name not in row.converters:
            raise KeyError(u"There is no column '{}'".format(self.name))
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
    # conditions of the line to link, see `LineLink`
    lines = {}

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

    def get_required_keys(self):
        """Returns the keys of the importers of the linked records
        """
        return set(self.portal_types)

    def find(self, resolver, name, conditions, lines=()):
        """Returns the record to link and the source of the values to fill

        :param name: code, title or UID of the record. If empty, the only
            record that fulfils the conditions is returned
        :param conditions: list of (field name, texts)
        :param lines: list of (column name, texts) of the line, if any
        :returns: tuple of (UID, source), None if there is no such record
        :raises ValueError: when there is not exactly one such record
        """
        if name:
            uid = resolver.resolve(name, self.portal_types, conditions)
        else:
            uid = resolver.resolve_conditions(self.portal_types, conditions)
        return (uid, api.get_object_by_uid(uid)) if uid else None

    def get_value(self, resolver, uid, source, name):
        """Returns the value of the source to fill a column with
        """
        value = get_field_value(source, name)
        converter = queryMultiAdapter(
            (api.get_fields(source)[name], resolver), IFieldConverter)
        if converter is None or isinstance(converter, ReferenceConverter):
            # there is no better name for a record than its UID
            return value
        return converter.to_cell(source, value)


class LineLink(Link):
    """Link from a column to a line in the table of another record

    The column refers to the record that contains the line. The line itself is
    found by its values, because it has neither a code nor an UID.

    The columns to fill get their value from the line.
    """

    def __init__(self, column, table, lines, conditions=None, fill=None,
                 value=None, title=None):
        """
        :param table: subclass of `BulkImportTable` that contains the line
        :param lines: column name of the table -> `Column`, `RecordField` or
            `Value` the line must have a value in common with
        :param conditions: the same for the fields of the record that contains
            the line
        :param fill: column name -> column name of the table, or function that
            returns the value for the line
        """
        super(LineLink, self).__init__(
            column, (table.portal_type, ), conditions=conditions, fill=fill,
            value=value, title=title)
        self.table = table
        self.lines = OrderedDict(lines)

    def get_required_keys(self):
        keys = super(LineLink, self).get_required_keys()
        keys.add((self.table.portal_type, self.table.field_name))
        return keys

    def find(self, resolver, name, conditions, lines=()):
        """Returns the record to link and its line
        """
        uids = None
        if name:
            uids = set([
                resolver.resolve(name, self.portal_types, conditions)])
        elif conditions:
            uids = resolver.find_by_conditions(self.portal_types, conditions)
        found = resolver.get_table_lines(self.table).find(lines, uids)
        # two are enough to know that there is more than one
        found = list(islice(found, 2))
        if len(found) == 1:
            uid, line = found[0]
            # functions that fill a column can combine it with other texts
            return uid, decode(line)
        mapping = {
            "name": name,
            "columns": u", ".join(map(api.safe_unicode, self.lines))}
        if found:
            raise ValueError(t(_(
                u"bulkimport_error_link_line_ambiguous",
                default=u"There is more than one line to link with the same "
                        u"values (${columns})",
                mapping=mapping)))
        if name:
            raise ValueError(t(_(
                u"bulkimport_error_link_line_not_found",
                default=u"'${name}' has no line with the same values "
                        u"(${columns})",
                mapping=mapping)))
        return None

    def get_value(self, resolver, uid, source, name):
        return resolver.get_table_lines(self.table).get_cell(
            uid, source, name)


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

    def __init__(self, context, cells, converters, current=None,
                 defaults=None):
        """
        :param context: record the row belongs to
        :param cells: value of the cells by column name
        :param current: function that returns the stored value of a column,
            None if the row is new
        :param defaults: value of the cells that are neither given nor filled
        """
        self.context = context
        self.cells = OrderedDict(cells)
        self.converters = converters
        self.current = current
        self.defaults = defaults or {}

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
        cell = self.cells.get(name, self.defaults.get(name))
        if cell is not None and name in self.converters:
            return self.converters[name].to_value(self.context, cell)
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
                found = self.find(link, row)
                if found:
                    self.set_link(link, row, *found)
            except ValueError as exc:
                errors.append((link.column, exc))
        for name in self.get_extra_columns():
            row.cells.pop(name, None)
        return errors

    def find(self, link, row):
        """Returns the record to link and the source of the values to fill

        :returns: tuple of (UID, source), None to not change the link
        :raises ValueError: when there is not exactly one such record
        """
        name = to_text(row.cells.get(link.column))
        if name and name == to_text(row.get_cell(link.column)):
            return None
        if not name and not row.is_new:
            return None
        conditions = self.get_conditions(link.conditions, row)
        lines = self.get_conditions(link.lines, row)
        if name:
            # conditions that depend on an empty value cannot be checked
            conditions = [item for item in conditions if item[1]]
            for column, texts in lines:
                if not texts:
                    raise ValueError(t(_(
                        u"bulkimport_error_link_line_missing",
                        default=u"The value to find the line is missing "
                                u"(${column})",
                        mapping={"column": column})))
        elif not conditions + lines:
            return None
        elif not all(texts for key, texts in conditions + lines):
            return None
        return link.find(self.resolver, name, conditions, lines)

    def get_linked(self, name, stored):
        """Returns the UIDs of the records a stored value refers to

        The code of the record might have changed since it was stored.
        """
        link = self.columns.get(name)
        if link is None or not link.value or not to_text(stored):
            return set()
        return self.resolver.find(stored, link.portal_types) or \
            self.resolver.find_former(stored, link.portal_types)

    def is_same(self, name, *stored):
        """Returns whether the stored values refer to the same record
        """
        uids = [self.get_linked(name, value) for value in stored]
        return len(uids[0]) == 1 and all(item == uids[0] for item in uids)

    def normalize(self, row, name):
        """Returns the cell of the row as it would be exported
        """
        if name in self.columns:
            found = self.find(self.columns[name], row)
            row.cells[name] = found[0] if found else None
        return to_key(self.converters[name].to_cell(
            row.context, row.get_value(name)))

    def get_conditions(self, conditions, row):
        """Returns a list of (name, texts it must have in common)
        """
        return [(name, to_texts(source.get_value(row)))
                for name, source in conditions.items()]

    def set_link(self, link, row, uid, linked):
        """Sets the UID to the row and fills the dependent columns
        """
        row.cells[link.column] = uid
        stored = row.get_stored(link.column)
        if to_texts(stored) and (
                to_texts(stored) == to_texts(row.get_value(link.column)) or
                uid in self.get_linked(link.column, stored)):
            return
        for name, source in link.fill.items():
            if name not in self.converters and name not in self.columns:
                raise KeyError(
                    u"There is no column '{}' to fill".format(name))
            if name in row.cells:
                continue
            if callable(source):
                value = source(linked)
            else:
                value = link.get_value(self.resolver, uid, linked, source)
            if isinstance(value, (list, tuple)):
                value = u"\n".join(map(to_text, value))
            if to_text(value):
                row.cells[name] = value
