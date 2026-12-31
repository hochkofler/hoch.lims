# -*- coding: utf-8 -*-

from bika.lims import api
from hoch.lims.exportimport.bulkimport.converters import to_texts


class TableLines(object):
    """Finds the lines of a table in all the records that contain it

    The lines are read once and shared with the importer of the table, so the
    changes of the previous rows are found before they are stored.
    """

    def __init__(self, table, resolver):
        self.table = table
        self.resolver = resolver
        self.table_field = table.get_table_field(resolver)
        self.columns = self.table_field.get_columns()
        self.converters = table.get_converters(resolver)
        # UID of the record -> lines
        self._lines = {}
        # column name -> text -> UIDs of the records with such a line. Values
        # that were replaced are kept, because the lines are always checked
        self._indexes = {}

    def get_lines(self, obj):
        """Returns the lines of the record, including the pending changes
        """
        uid = api.get_uid(obj)
        if uid not in self._lines:
            self._lines[uid] = self.table_field.get_lines(obj)
        return self._lines[uid]

    def update(self, obj):
        """Reads the lines of a record that was created or modified again
        """
        self._lines.pop(api.get_uid(obj), None)
        for line in self.get_lines(obj) if self._indexes else []:
            self.add(obj, line)

    def add(self, obj, line):
        """Makes a line that was added or modified available
        """
        for name, index in self._indexes.items():
            for text in self.get_texts(line, name):
                index.setdefault(text, set()).add(api.get_uid(obj))

    def get_texts(self, line, name):
        """Returns the texts of the stored value of the column
        """
        if name not in self.columns:
            raise KeyError(u"{} has no column '{}'".format(
                self.table.field_name, name))
        return to_texts(line.get(name))

    def get_cell(self, uid, line, name):
        """Returns the value of the column as it would be exported
        """
        converter = self.converters.get(name)
        if converter is None:
            return u"\n".join(sorted(self.get_texts(line, name)))
        return converter.to_cell(api.get_object_by_uid(uid), line.get(name))

    def get_index(self, name):
        """Returns a mapping of text -> UIDs of the records for the column
        """
        if name not in self._indexes:
            self._indexes[name] = {}
            for item in self.resolver.get_items(self.table.portal_type):
                obj = api.get_object(item)
                for line in self.get_lines(obj):
                    self.add(obj, line)
        return self._indexes[name]

    def find(self, conditions, uids=None):
        """Generates the lines that fulfil all the conditions

        :param conditions: list of (column name, texts). At least one of the
            texts must be a value of the column
        :param uids: UIDs of the records to search in, None for all of them
        :returns: generator of (UID of the record, line)
        """
        if uids is None or len(uids) > 1:
            for name, texts in conditions:
                index = self.get_index(name)
                found = set().union(*[index.get(text, ()) for text in texts])
                uids = found if uids is None else uids & found
        for uid in sorted(uids or ()):
            for line in self.get_lines(api.get_object_by_uid(uid)):
                if all(self.get_texts(line, name) & texts
                       for name, texts in conditions):
                    yield uid, line
