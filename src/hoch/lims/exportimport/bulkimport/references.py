# -*- coding: utf-8 -*-

from bika.lims import api
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportType
from hoch.lims.exportimport.bulkimport.interfaces import IReferenceResolver
from senaite.core.i18n import translate as t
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

    def get_import_type(self, portal_type):
        """Returns the bulk import type of the portal type, if any
        """
        return queryAdapter(self.context, IBulkImportType, name=portal_type)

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
            names = [api.safe_unicode(api.get_title(brain_or_object)).strip()]
        self.discard(portal_type, brain_or_object)
        uid = api.get_uid(brain_or_object)
        names = [name for name in names if name]
        self._uids[uid] = (portal_type, names)
        for name in names:
            self._names[portal_type].setdefault(name, set()).add(uid)

    def discard(self, portal_type, brain_or_object):
        """Forgets the names of the object
        """
        uid = api.get_uid(brain_or_object)
        portal_type, names = self._uids.pop(uid, (portal_type, []))
        for name in names:
            self._names[portal_type].get(name, set()).discard(uid)

    def update(self, obj):
        """Refreshes the names of an object that was created or modified
        """
        portal_type = api.get_portal_type(obj)
        if portal_type in self._names:
            self.add(portal_type, obj)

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
        uids = set()
        for portal_type in portal_types:
            uids.update(self.get_names(portal_type).get(name, ()))
        return uids

    def resolve(self, name, portal_types):
        """Returns the UID of the object with the given UID, code or title

        :raises ValueError: when there is not exactly one such object
        """
        uids = self.find(name, portal_types)
        if not uids and self._uids.get(name, (None, ))[0] in portal_types:
            uids = set([str(name)])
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
