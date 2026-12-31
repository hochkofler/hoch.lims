# -*- coding: utf-8 -*-

from bika.lims import api
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport.converters import to_key
from hoch.lims.exportimport.bulkimport.converters import to_text
from hoch.lims.exportimport.bulkimport.converters import to_texts
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportTable
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportType
from hoch.lims.exportimport.bulkimport.interfaces import IReferenceResolver
from hoch.lims.exportimport.bulkimport.utils import get_field_value
from hoch.lims.exportimport.bulkimport.lines import TableLines
from hoch.lims.exportimport.bulkimport.utils import translate as t
from zope.component import getAdapters
from zope.component import queryAdapter
from zope.interface import implementer


@implementer(IReferenceResolver)
class ReferenceResolver(object):
    """Finds the referenced objects by UID, code or title

    The names of all the objects of a type are read once, because a sheet
    usually refers to the same few objects over and over again.
    """

    def __init__(self, context):
        self.context = context
        self._names = {}
        self._uids = {}
        # name -> UIDs of the objects that had it before they were modified
        self._former_names = {}
        # (portal type, field name) -> `TableLines`
        self._tables = {}
        # portal type -> field name -> text -> UIDs
        self._indexes = {}

    def get_import_type(self, portal_type):
        """Returns the bulk import type of the portal type, if any
        """
        return queryAdapter(self.context, IBulkImportType,
                            name=api.safe_unicode(portal_type))

    def get_table(self, name):
        """Returns the bulk import table with the name, if any
        """
        return queryAdapter(self.context, IBulkImportTable,
                            name=api.safe_unicode(name))

    def get_tables(self, portal_type):
        """Returns a list of (name, bulk import table) of the portal type
        """
        tables = getAdapters((self.context, ), IBulkImportTable)
        return sorted((item for item in tables
                       if item[1].portal_type == portal_type),
                      key=lambda item: item[0])

    def get_table_lines(self, table):
        """Returns the lines of the table in all the records

        :param table: bulk import table, or its class
        """
        key = (table.portal_type, table.field_name)
        if key not in self._tables:
            if isinstance(table, type):
                table = table(self.context)
            self._tables[key] = TableLines(table, self)
        return self._tables[key]

    def get_names(self, portal_type):
        """Returns a mapping of name -> set of UIDs for the portal type
        """
        if portal_type not in self._names:
            self._names[portal_type] = {}
            for item in self.get_items(portal_type):
                self.add(portal_type, item)
        return self._names[portal_type]

    def get_items(self, portal_type):
        """Returns all the brains or objects of the portal type
        """
        import_type = self.get_import_type(portal_type)
        if import_type:
            return import_type.get_objects()
        return api.search({"portal_type": portal_type})

    def add(self, portal_type, brain_or_object):
        """Makes the object available by its code and title
        """
        import_type = self.get_import_type(portal_type)
        if import_type:
            names = import_type.get_names(brain_or_object)
        else:
            names = [api.get_title(brain_or_object)]
        uid = api.get_uid(brain_or_object)
        names = filter(None, map(to_text, names))
        keys = map(to_key, names)
        for key in map(to_key, self.discard(portal_type, brain_or_object)):
            if key not in keys:
                self._former_names.setdefault(key, set()).add(uid)
        self._uids[uid] = (portal_type, names)
        for key in keys:
            self._names[portal_type].setdefault(key, set()).add(uid)

    def discard(self, portal_type, brain_or_object):
        """Forgets the names of the object

        :returns: the names it had
        """
        uid = api.get_uid(brain_or_object)
        portal_type, names = self._uids.pop(uid, (portal_type, []))
        for name in names:
            self._names[portal_type].get(to_key(name), set()).discard(uid)
        return names

    def update(self, obj):
        """Refreshes an object that was created or modified
        """
        portal_type = api.get_portal_type(obj)
        self._indexes.pop(portal_type, None)
        if portal_type in self._names:
            self.add(portal_type, obj)
        for key, lines in self._tables.items():
            if key[0] == portal_type:
                lines.update(obj)

    def get_name(self, uid, portal_types):
        """Returns the shortest way to refer to the object in a cell

        This is the code of the object, or its title when it has none. Falls
        back to the UID if the name is shared with other objects.
        """
        for portal_type in portal_types:
            # ensure the names of the type are loaded
            self.get_names(portal_type)
        names = self._uids.get(uid, (None, []))[1]
        for name in names:
            if self.find(name, portal_types) == set([uid]):
                return name
        return api.safe_unicode(uid)

    def find(self, name, portal_types):
        """Returns the UIDs of the objects with the given name
        """
        key = to_key(name)
        uids = set()
        for portal_type in portal_types:
            uids.update(self.get_names(portal_type).get(key, ()))
        return uids

    def find_former(self, name, portal_types):
        """Returns the UIDs of the objects that had the name before

        Other sheets of the workbook might still refer to a record by the name
        it had when the workbook was downloaded.
        """
        return set(uid for uid in self._former_names.get(to_key(name), ())
                   if self._uids[uid][0] in portal_types)

    def get_index(self, portal_type, field_name):
        """Returns a mapping of text -> set of UIDs with this field value
        """
        indexes = self._indexes.setdefault(portal_type, {})
        if field_name not in indexes:
            index = indexes[field_name] = {}
            for obj in map(api.get_object, self.get_items(portal_type)):
                for text in to_texts(get_field_value(obj, field_name)):
                    index.setdefault(text, set()).add(api.get_uid(obj))
        return indexes[field_name]

    def find_by_conditions(self, portal_types, conditions):
        """Returns the UIDs of the objects that fulfil all the conditions

        :param conditions: list of (field name, texts). At least one of the
            texts must be a value of the field
        """
        found = set()
        for portal_type in portal_types:
            matches = []
            for field_name, texts in conditions:
                index = self.get_index(portal_type, field_name)
                matches.append(set().union(
                    *[index.get(text, ()) for text in texts]))
            if matches:
                found.update(set.intersection(*matches))
        return found

    def resolve_conditions(self, portal_types, conditions):
        """Returns the UID of the only object that fulfils the conditions

        :returns: UID, or None if there is no such object
        :raises ValueError: when there is more than one
        """
        uids = self.find_by_conditions(portal_types, conditions)
        if len(uids) > 1:
            raise ValueError(t(_(
                u"bulkimport_error_link_ambiguous",
                default=u"There is more than one record to link, "
                        u"please give one")))
        return uids.pop() if uids else None

    def resolve(self, name, portal_types, conditions=()):
        """Returns the UID of the object with the given UID, code or title

        :param conditions: conditions the object has to fulfil, see
            `find_by_conditions`
        :raises ValueError: when there is not exactly one such object
        """
        uids = self.find(name, portal_types)
        uids.update(self.find_former(name, portal_types))
        if not uids and self._uids.get(name, (None, ))[0] in portal_types:
            uids = set([str(name)])
        if uids and conditions:
            uids = uids & self.find_by_conditions(portal_types, conditions)
            if not uids:
                raise ValueError(t(_(
                    u"bulkimport_error_link_conditions",
                    default=u"'${name}' cannot be linked, because it does "
                            u"not fulfil the conditions (${fields})",
                    mapping={
                        "name": name,
                        "fields": u", ".join(
                            api.safe_unicode(item[0])
                            for item in conditions),
                    })))
        if len(uids) == 1:
            return uids.pop()
        if uids:
            raise ValueError(t(_(
                u"bulkimport_error_reference_ambiguous",
                default=u"'${name}' matches more than one record, "
                        u"use the UID instead",
                mapping={"name": name})))
        raise ValueError(t(_(
            u"bulkimport_error_reference_not_found",
            default=u"'${name}' does not exist (${types})",
            mapping={"name": name, "types": u", ".join(portal_types)})))
