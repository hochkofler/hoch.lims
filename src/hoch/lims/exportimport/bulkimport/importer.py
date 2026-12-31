# -*- coding: utf-8 -*-

import hashlib
import json
from collections import OrderedDict

import six
import transaction
from bika.lims import api
from hoch.lims import logger
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport import MATCH_CODE
from hoch.lims.exportimport.bulkimport import MODE_CREATE
from hoch.lims.exportimport.bulkimport import MODE_UPDATE
from hoch.lims.exportimport.bulkimport import MODE_UPSERT
from hoch.lims.exportimport.bulkimport import UID_COLUMN
from hoch.lims.exportimport.bulkimport.converters import to_text
from hoch.lims.exportimport.bulkimport.references import ReferenceResolver
from hoch.lims.exportimport.bulkimport.types import get_raw_value
from Products.Archetypes.event import ObjectEditedEvent
from senaite.core.i18n import translate as t
from ZODB.POSException import ConflictError
from zope.event import notify
from zope.lifecycleevent import ObjectModifiedEvent
from zope.schema.interfaces import ValidationError

ACTION_CREATE = "create"
ACTION_UPDATE = "update"
ACTION_UNCHANGED = "unchanged"
ACTION_ERROR = "error"


def encode(value):
    """Encodes the unicode strings of the value as UTF-8
    """
    if isinstance(value, list):
        return map(encode, value)
    if isinstance(value, six.text_type):
        return api.to_utf8(value)
    return value


class RowReport(object):
    """Outcome of a single row of the workbook
    """

    def __init__(self, sheet, number, name=u""):
        self.sheet = sheet
        self.number = number
        self.name = name
        self.action = ACTION_UNCHANGED
        # list of (field name, old value, new value)
        self.changes = []
        self.errors = []

    def add_error(self, message, field=None):
        message = api.safe_unicode(message)
        if field:
            message = u"{}: {}".format(field, message)
        self.errors.append(message)
        self.action = ACTION_ERROR


class ImportReport(object):
    """Outcome of the bulk import
    """

    def __init__(self):
        self.rows = []
        # names of the sheets that are not supported
        self.ignored = []
        # whether the changes were kept
        self.applied = False
        # whether the outcome differs from the one the user has confirmed
        self.outdated = False

    def count(self, action):
        return len([row for row in self.rows if row.action == action])

    @property
    def has_errors(self):
        return self.count(ACTION_ERROR) > 0

    @property
    def has_changes(self):
        return self.count(ACTION_CREATE) + self.count(ACTION_UPDATE) > 0

    @property
    def digest(self):
        """Fingerprint to check that two runs have the same outcome
        """
        rows = [vars(row) for row in self.rows]
        return hashlib.sha256(json.dumps(rows, sort_keys=True)).hexdigest()


class BulkImporter(object):
    """Creates and updates records with the rows of a workbook

    The preview does exactly the same as the import, but the transaction is
    aborted at the end. The same happens if there is any error: either all the
    rows are imported or none of them.
    """

    def __init__(self, context, mode=MODE_UPSERT, match_by=MATCH_CODE):
        self.context = context
        self.mode = mode
        self.match_by = match_by
        self.resolver = ReferenceResolver(context)

    def preview(self, sheets):
        """Returns the outcome of the import without keeping the changes
        """
        report = self.process(sheets)
        transaction.abort()
        return report

    def apply(self, sheets, digest=None):
        """Imports the sheets, unless there are errors

        :param digest: digest of the report the user has confirmed
        """
        report = self.process(sheets)
        report.outdated = digest is not None and digest != report.digest
        if report.has_errors or report.outdated:
            transaction.abort()
            return report
        report.applied = True
        return report

    def process(self, sheets):
        report = ImportReport()
        for sheet in sheets:
            import_type = self.resolver.get_import_type(sheet.name)
            if import_type is None:
                report.ignored.append(sheet.name)
                continue
            importer = SheetImporter(self, import_type, sheet)
            report.rows.extend(importer.process())
        return report


class SheetImporter(object):
    """Creates and updates the records of a single portal type
    """

    def __init__(self, importer, import_type, sheet):
        self.importer = importer
        self.mode = importer.mode
        self.resolver = importer.resolver
        self.import_type = import_type
        self.sheet = sheet
        self.fields = import_type.get_fields()
        self.converters = import_type.get_converters(self.resolver)
        self.match_field = import_type.get_match_field(importer.match_by)
        self.blank = import_type.get_blank()
        self.objects = OrderedDict()
        self.values = {}
        self.processed = set()

    def process(self):
        """Processes the rows of the sheet

        :returns: list of `RowReport`
        """
        errors = self.check_columns()
        if errors:
            row_report = RowReport(self.sheet.name, 1)
            map(row_report.add_error, errors)
            return [row_report]

        self.load_objects()
        return map(self.process_row, self.sheet.rows)

    def check_columns(self):
        """Returns the errors found in the header of the sheet
        """
        errors = []
        columns = self.sheet.columns
        used = set()
        for row in self.sheet.rows:
            used.update(row.values)

        for column in sorted(set(columns)):
            if not column:
                if column in used:
                    errors.append(t(_(
                        u"bulkimport_error_column_unnamed",
                        default=u"There are values in a column without name")))
            elif columns.count(column) > 1:
                errors.append(t(_(
                    u"bulkimport_error_column_duplicated",
                    default=u"The column '${name}' is duplicated",
                    mapping={"name": column})))
            elif column != UID_COLUMN and column not in self.converters:
                errors.append(t(_(
                    u"bulkimport_error_column_unknown",
                    default=u"The column '${name}' is not supported",
                    mapping={"name": column})))

        if UID_COLUMN not in columns and self.match_field not in columns:
            errors.append(t(_(
                u"bulkimport_error_column_missing",
                default=u"The column '${name}' is missing",
                mapping={"name": self.match_field})))
        return errors

    def load_objects(self):
        """Loads the existing records and the values that must be unique
        """
        names = set(self.import_type.unique_fields)
        names.add(self.match_field)
        self.values = dict((name, {}) for name in names)
        for obj in self.import_type.get_objects():
            self.remember(obj)

    def remember(self, obj):
        """Keeps track of the values used to identify the record
        """
        uid = api.get_uid(obj)
        self.objects[uid] = obj
        for name, values in self.values.items():
            for uids in values.values():
                uids.discard(uid)
            text = to_text(get_raw_value(obj, self.fields[name]))
            if text:
                values.setdefault(text, set()).add(uid)
        self.resolver.update(obj)

    def process_row(self, row):
        """Creates or updates the record of the row
        """
        name = to_text(row.values.get(self.match_field))
        report = RowReport(self.sheet.name, row.number, name)
        map(report.add_error, row.errors)
        if row.errors:
            return report
        try:
            obj = self.find_object(row)
            if obj is None:
                self.create(row, report)
            else:
                self.update(obj, row, report)
        except ConflictError:
            raise
        except ValueError as exc:
            report.add_error(get_message(exc))
        except Exception as exc:
            logger.exception("Bulk import of {} failed in row {}".format(
                self.sheet.name, row.number))
            report.add_error(u"{}: {}".format(
                type(exc).__name__, get_message(exc)))
        return report

    def find_object(self, row):
        """Returns the existing record of the row or None

        :raises ValueError: when the record does not fit to the mode
        """
        uid = to_text(row.values.get(UID_COLUMN))
        name = to_text(row.values.get(self.match_field))
        if uid:
            uids = set([uid]) & set(self.objects)
            if not uids:
                raise ValueError(t(_(
                    u"bulkimport_error_uid_not_found",
                    default=u"There is no record with this UID")))
        elif name:
            uids = self.values[self.match_field].get(name, set())
        else:
            raise ValueError(t(_(
                u"bulkimport_error_name_missing",
                default=u"The value of '${name}' is missing",
                mapping={"name": self.match_field})))

        if len(uids) > 1:
            raise ValueError(t(_(
                u"bulkimport_error_name_ambiguous",
                default=u"There is more than one record with this value, "
                        u"use the UID instead")))
        if not uids:
            if self.mode == MODE_UPDATE:
                raise ValueError(t(_(
                    u"bulkimport_error_not_found",
                    default=u"The record does not exist")))
            return None

        uid = list(uids)[0]
        if uid in self.processed:
            raise ValueError(t(_(
                u"bulkimport_error_row_duplicated",
                default=u"The record is already in a previous row")))
        if self.mode == MODE_CREATE:
            raise ValueError(t(_(
                u"bulkimport_error_exists",
                default=u"The record exists already")))
        self.processed.add(uid)
        return self.objects[uid]

    def get_values(self, context, row, report, obj=None):
        """Converts and validates the cells of the row

        :param context: object to validate the values against
        :param obj: existing record, None if it has to be created
        :returns: the values that change by field name
        """
        values = OrderedDict()
        for name, converter in self.converters.items():
            if name not in row.values:
                # empty cells never change the record
                continue
            cell = row.values[name]
            old = u""
            if obj is not None:
                old = self.get_cell(obj, name)
                if to_text(cell) == to_text(old):
                    continue
            try:
                value = converter.to_value(context, cell)
                new = converter.to_cell(context, value)
                if obj is not None and new == old:
                    continue
                self.check_unique(name, new, obj)
                self.validate(context, self.fields[name], value)
            except ValueError as exc:
                report.add_error(get_message(exc), field=name)
                continue
            values[name] = value
            report.changes.append((name, to_text(old), to_text(new)))
        return values

    def get_cell(self, obj, name):
        """Returns the value of the field of the record, as shown in a cell
        """
        value = get_raw_value(obj, self.fields[name])
        return self.converters[name].to_cell(obj, value)

    def check_unique(self, name, value, obj=None):
        """Checks that no other record has the same value

        :raises ValueError: when the value is in use
        """
        if name not in self.import_type.unique_fields:
            return
        uids = set(self.values[name].get(to_text(value), ()))
        if obj is not None:
            uids.discard(api.get_uid(obj))
        if uids:
            raise ValueError(t(_(
                u"bulkimport_error_not_unique",
                default=u"'${value}' is used by another record",
                mapping={"value": to_text(value)})))

    def validate(self, context, field, value):
        """Validates the value with the validators of the field

        :raises ValueError: when the value is not valid
        """
        if api.is_at_content(context):
            # validators expect encoded strings, like the ones from the form
            error = field.validate(
                encode(value), context, errors={}, REQUEST=api.get_request())
            if error:
                raise ValueError(t(error))
            return
        try:
            field.bind(context).validate(value)
        except ValidationError as exc:
            raise ValueError(exc.doc() or type(exc).__name__)

    def create(self, row, report):
        """Creates the record
        """
        report.action = ACTION_CREATE
        if not self.import_type.can_create():
            report.add_error(t(_(
                u"bulkimport_error_not_allowed",
                default=u"You are not allowed to create this record")))
            return
        values = self.get_values(self.blank, row, report)
        if report.errors:
            return
        obj = api.create(self.import_type.get_container(),
                         self.import_type.portal_type, **values)
        self.check_object(obj, report)
        self.processed.add(api.get_uid(obj))
        self.remember(obj)

    def update(self, obj, row, report):
        """Updates the fields of the record that change
        """
        if not report.name:
            report.name = to_text(self.get_cell(obj, self.match_field))
        values = self.get_values(obj, row, report, obj=obj)
        if report.errors or not values:
            return
        report.action = ACTION_UPDATE
        for name, value in values.items():
            api.edit(obj, **{name: value})
        self.check_stored(obj, report)
        self.check_object(obj, report, fields=values)
        obj.reindexObject()
        # same event as when the edit form is saved: takes the snapshot for
        # the audit log
        if api.is_at_content(obj):
            notify(ObjectEditedEvent(obj))
        else:
            notify(ObjectModifiedEvent(obj))
        self.remember(obj)

    def check_stored(self, obj, report):
        """Reports the values that were stored, which might not be the given
        """
        changes = []
        for name, old, new in report.changes:
            stored = to_text(self.get_cell(obj, name))
            if stored == old:
                report.add_error(t(_(
                    u"bulkimport_error_not_stored",
                    default=u"The value '${value}' is not accepted",
                    mapping={"value": new})), field=name)
            changes.append((name, old, stored))
        report.changes = changes

    def check_object(self, obj, report, fields=None):
        """Reports the validation errors of the whole record

        :param fields: names of the modified fields. The errors the other
            fields had before are not reported
        """
        if fields is not None and api.is_at_content(obj):
            # the modified fields have been validated already
            return
        for name, error in (api.validate(obj) or {}).items():
            if fields is None or name in fields or name not in self.fields:
                report.add_error(t(error), field=name)


def get_message(exc):
    """Returns the message of the exception
    """
    return u" ".join(map(api.safe_unicode, map(to_text, exc.args)))
