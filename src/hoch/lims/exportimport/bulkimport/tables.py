# -*- coding: utf-8 -*-

from collections import OrderedDict

from bika.lims import api
from bika.lims.browser.fields import ResultsRangesField
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport.converters import BooleanConverter
from hoch.lims.exportimport.bulkimport.converters import FieldConverter
from hoch.lims.exportimport.bulkimport.converters import find_option
from hoch.lims.exportimport.bulkimport.converters import to_text
from hoch.lims.exportimport.bulkimport.converters import to_texts
from hoch.lims.exportimport.bulkimport.converters import TRUE_VALUES
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportTable
from hoch.lims.exportimport.bulkimport.interfaces import IFieldConverter
from hoch.lims.exportimport.bulkimport.interfaces import IReferenceResolver
from hoch.lims.exportimport.bulkimport.interfaces import ITableField
from hoch.lims.exportimport.bulkimport.links import get_converters
from hoch.lims.exportimport.bulkimport.types import create_blank
from hoch.lims.exportimport.bulkimport.types import get_type_info
from hoch.lims.exportimport.bulkimport.utils import get_validation_message
from hoch.lims.exportimport.bulkimport.utils import translate as t
from senaite.core.browser.fields.records import RecordsField
from senaite.core.schema.interfaces import IDataGridField
from zope.component import adapter
from zope.component import getMultiAdapter
from zope.component import queryMultiAdapter
from zope.interface import implementer
from zope.interface import Invalid
from zope.schema import getFieldsInOrder
from zope.schema.interfaces import IBool
from zope.schema.interfaces import IText

# Types of Archetypes subfields without a representation in a single cell
UNSUPPORTED_SUBFIELD_TYPES = ("datetime", "lines")


@implementer(IBulkImportTable)
class BulkImportTable(object):
    """Base class for the tables supported by the bulk import

    A table is a field that contains a list of records with the same columns,
    like the interim fields of a calculation.
    """
    # portal type of the records that contain the table
    portal_type = None

    # name of the field that contains the table
    field_name = None

    # columns that identify a line within the table of a record
    key_columns = ()

    # list of `Link`: columns that refer to another record
    links = ()

    # cells of the new lines without a value in the sheet, by column name
    defaults = {}

    # columns that must not be offered
    skip_columns = ()

    def __init__(self, context):
        self.context = context

    def get_field(self):
        """Returns the field that contains the table
        """
        return self.get_fields()[self.field_name]

    def get_fields(self):
        """Returns all the fields of the record by name
        """
        if get_type_info(self.context, self.portal_type).product:
            return api.get_fields(
                create_blank(self.context, self.portal_type))
        return api.get_fields(self.portal_type)

    def get_table_field(self, resolver):
        """Returns the adapter to read, validate and convert the lines
        """
        return getMultiAdapter((self.get_field(), resolver), ITableField)

    def get_converters(self, resolver):
        """Returns the converters of the supported columns by column name
        """
        table_field = self.get_table_field(resolver)
        columns = [name for name in table_field.get_columns()
                   if name not in self.skip_columns]
        return get_converters(
            columns, self.links, resolver, table_field.get_converter)

    def get_form(self, obj, lines):
        """Returns the form data the validators of the field might look for

        Some validators of Archetypes fields do not check the given value, but
        the one in the request. These are the names used by the core. Override
        if the widget of the field submits the table in another way.
        """
        return {
            self.field_name: lines,
            "{}_value".format(self.field_name): lines,
        }


@implementer(ITableField)
@adapter(IDataGridField, IReferenceResolver)
class DXTableField(object):
    """Table stored in a Dexterity data grid field
    """

    def __init__(self, field, resolver):
        self.field = field
        self.resolver = resolver
        self.columns = OrderedDict(getFieldsInOrder(field.value_type.schema))

    def get_columns(self):
        return list(self.columns)

    def get_title(self, name):
        return self.columns[name].title

    def is_required(self, name):
        # a missing boolean is the same as an unchecked one
        column = self.columns[name]
        return column.required and not IBool.providedBy(column)

    def get_converter(self, name):
        return queryMultiAdapter(
            (self.columns[name], self.resolver), IFieldConverter)

    def get_lines(self, obj):
        return [self.complete(line) for line in self.field.get(obj) or []]

    def get_new_line(self):
        return self.complete({})

    def complete(self, line):
        """Returns a copy of the line with a value for each column
        """
        values = dict((name, self.get_default(column))
                      for name, column in self.columns.items())
        values.update(line)
        return values

    def get_default(self, column):
        if column.default is None and IBool.providedBy(column):
            return False
        return column.default

    def validate_cell(self, obj, name, value):
        try:
            self.columns[name].bind(obj).validate(value)
        except Invalid as exc:
            raise ValueError(get_validation_message(exc))

    def prepare(self, obj, lines):
        return map(dict, lines)

    def get_submitted(self, lines):
        return [self.normalize(line) for line in lines]

    def validate(self, obj, lines):
        try:
            self.field.bind(obj).validate(self.get_submitted(lines))
        except Invalid as exc:
            raise ValueError(get_validation_message(exc))

    def normalize(self, line):
        """Returns the line as the form would submit it

        The stored values might be encoded or have another type, and some
        setters replace missing values by empty strings.
        """
        values = dict(line)
        for name, column in self.columns.items():
            value = values.get(name)
            if value == "" and not column.required:
                values[name] = column.missing_value
            elif IBool.providedBy(column):
                values[name] = bool(value)
            elif IText.providedBy(column) and value is not None:
                values[name] = to_text(value)
        return values


@implementer(ITableField)
@adapter(RecordsField, IReferenceResolver)
class ATTableField(object):
    """Table stored in an Archetypes records field
    """

    def __init__(self, field, resolver):
        self.field = field
        self.resolver = resolver

    def get_columns(self):
        return list(self.field.getSubfields())

    def get_title(self, name):
        return self.field.getSubfieldLabel(name)

    def is_required(self, name):
        return self.field.isRequired(name)

    def get_converter(self, name):
        if self.field.getSubfieldType(name) in UNSUPPORTED_SUBFIELD_TYPES:
            return None
        if self.field.getSubfieldType(name) == "boolean":
            return ATSubfieldBooleanConverter(self.field, self.resolver)
        if self.field.isSelection(name):
            return ATSubfieldOptionConverter(self.field, self.resolver, name)
        return FieldConverter(self.field, self.resolver)

    def get_lines(self, obj):
        # skip the getters of the subclasses: some of them add values that are
        # not stored, and those would be stored together with the changes
        return map(dict, RecordsField.get(self.field, obj) or [])

    def get_new_line(self):
        # like the form does with the empty inputs
        return dict((name, "") for name in self.get_columns())

    def prepare(self, obj, lines):
        return map(dict, lines)

    def validate_cell(self, obj, name, value):
        # the validators need the whole table
        pass

    def get_submitted(self, lines):
        return lines

    def validate(self, obj, lines):
        # the validators need the whole record
        pass


@adapter(ResultsRangesField, IReferenceResolver)
class ATResultsRangesTableField(ATTableField):
    """Table with the ranges of a specification

    Like the form does, the lines contain the UID of the service. The core
    searches it by the keyword otherwise, which fails if there are characters
    other than ASCII.
    """

    def prepare(self, obj, lines):
        lines = super(ATResultsRangesTableField, self).prepare(obj, lines)
        known = set(line.get("uid") for line in lines)
        for line in lines:
            if api.is_uid(line.get("uid")) and line["uid"] != "0":
                continue
            uids = self.resolver.find_by_conditions(
                ("AnalysisService", ),
                [("Keyword", to_texts(line.get("keyword")))])
            if uids & known:
                # the line contains a former keyword of the service
                raise ValueError(t(_(
                    u"bulkimport_error_service_duplicated",
                    default=u"The table has another line for the service "
                            u"'${keyword}'",
                    mapping={"keyword": to_text(line.get("keyword"))})))
            if len(uids) == 1:
                line["uid"] = uids.pop()
                service = api.get_object_by_uid(line["uid"])
                line["keyword"] = service.getKeyword()
        return lines


class ATSubfieldBooleanConverter(BooleanConverter):
    """Archetypes tables store the value submitted by the checkbox
    """

    def to_cell(self, context, value):
        return to_text(value).lower() in TRUE_VALUES + ("on", )

    def to_value(self, context, cell):
        checked = super(ATSubfieldBooleanConverter, self).to_value(
            context, cell)
        return "on" if checked else ""


class ATSubfieldOptionConverter(FieldConverter):
    """Converter for subfields limited to some options
    """

    def __init__(self, field, resolver, name):
        super(ATSubfieldOptionConverter, self).__init__(field, resolver)
        self.name = name

    def to_value(self, context, cell):
        options = self.field.getVocabularyFor(self.name, context).items()
        return find_option(options, cell)
