# -*- coding: utf-8 -*-

from collections import OrderedDict

from bika.lims import api
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportType
from hoch.lims.exportimport.bulkimport.interfaces import IFieldConverter
from hoch.lims.exportimport.bulkimport.links import get_converters
from hoch.lims.exportimport.bulkimport.utils import get_raw_value
from plone.autoform.interfaces import OMITTED_KEY
from plone.supermodel.utils import mergedTaggedValueList
from Products.CMFCore.utils import getToolByName
from zope.component import queryMultiAdapter
from zope.interface import implementer


@implementer(IBulkImportType)
class BulkImportType(object):
    """Base class for the portal types supported by the bulk import
    """
    portal_type = None

    # field that identifies the record by code, None if the type has no codes
    code_field = None

    # field that identifies the record by title
    title_field = "title"

    # fields whose value must not be shared by two records of the type
    unique_fields = ()

    # fields that must not be offered as columns
    skip_fields = ()

    # list of `Link`: conditions and linked values of the reference fields
    links = ()

    # cells of the new records without a value in the sheet, by column name
    defaults = {}

    def __init__(self, context):
        self.context = context

    def get_container(self):
        raise NotImplementedError("Must be implemented by subclass")

    def get_match_field(self, match_by):
        """Returns the name of the field that identifies the records

        :param match_by: either `code` or `title`
        """
        if match_by == "code" and self.code_field:
            return self.code_field
        return self.title_field

    def get_names(self, obj):
        """Returns the names other records can use to refer to this object

        The preferred name goes first.
        """
        fields = api.get_fields(obj)
        names = []
        for name in (self.code_field, self.title_field):
            if name:
                value = get_raw_value(obj, fields[name])
                names.append(api.safe_unicode(value or u"").strip())
        return names

    def get_objects(self):
        """Returns all the objects of the type, active or not

        The objects are not searched in the catalog on purpose: a record that
        is missing there would be created again.
        """
        return [obj for obj in self.get_container().objectValues()
                if api.get_portal_type(obj) == self.portal_type]

    def get_type_info(self):
        return get_type_info(self.context, self.portal_type)

    def is_dexterity(self):
        return not self.get_type_info().product

    def can_create(self):
        """Returns whether the current user can create records of the type
        """
        return self.get_type_info().isConstructionAllowed(self.get_container())

    def get_blank(self):
        """Returns the context to validate the values of a new record against

        Archetypes needs an instance to get the fields added by schema
        extenders and to run the validators. This instance is never stored.
        """
        container = self.get_container()
        if self.is_dexterity():
            return container
        return create_blank(container, self.portal_type)

    def get_fields(self):
        """Returns the fields the user can edit in the form of the record
        """
        fields = self.get_schema_fields()
        return OrderedDict(
            (name, field) for name, field in fields.items()
            if name not in self.skip_fields)

    def get_schema_fields(self):
        if not self.is_dexterity():
            blank = self.get_blank()
            return OrderedDict(
                (field.getName(), field) for field in blank.Schema().fields()
                if is_editable_at_field(blank, field))
        fields = api.get_fields(self.portal_type)
        return OrderedDict(
            (name, field) for name, field in fields.items()
            if is_editable_dx_field(field))

    def get_converters(self, resolver):
        """Returns the converters of the supported fields by field name
        """
        fields = self.get_fields()
        return get_converters(
            fields, self.links, resolver,
            lambda name: queryMultiAdapter(
                (fields[name], resolver), IFieldConverter))


def get_type_info(context, portal_type):
    """Returns the factory type information of the portal type
    """
    return getToolByName(context, "portal_types").getTypeInfo(portal_type)


def create_blank(container, portal_type):
    """Returns an instance of an Archetypes type that is not stored
    """
    fti = get_type_info(container, portal_type)
    archetype_tool = getToolByName(container, "archetype_tool")
    info = archetype_tool.lookupType(fti.product, fti.content_meta_type)
    return info["klass"]("blank").__of__(container)


def is_editable_at_field(instance, field):
    """Returns whether the Archetypes field is editable in the edit form
    """
    if "w" not in field.mode:
        return False
    if field.isMetadata and field.getName() != "description":
        return False
    return field.widget.isVisible(instance, "edit") == "visible"


def is_editable_dx_field(field):
    """Returns whether the Dexterity field is editable in the edit form
    """
    if field.readonly:
        return False
    # items are tuples of (interface, field name, value)
    omitted = mergedTaggedValueList(field.interface, OMITTED_KEY)
    return not any(
        name == field.getName() and value != "false"
        for iface, name, value in omitted)


class AnalysisServices(BulkImportType):
    portal_type = "AnalysisService"
    code_field = "Keyword"
    unique_fields = ("Keyword", "title")

    def get_container(self):
        return api.get_setup().bika_analysisservices


class Instruments(BulkImportType):
    portal_type = "Instrument"
    code_field = "AssetNumber"
    unique_fields = ("AssetNumber", "title")

    def get_container(self):
        return api.get_setup().bika_instruments


class SampleTypes(BulkImportType):
    portal_type = "SampleType"
    code_field = "prefix"
    unique_fields = ("prefix", "title")

    def get_container(self):
        return api.get_senaite_setup().sampletypes
