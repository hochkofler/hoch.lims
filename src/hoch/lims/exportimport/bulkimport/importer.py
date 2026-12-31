# -*- coding: utf-8 -*-

import hashlib
import json
from collections import OrderedDict
from contextlib import contextmanager

import transaction
from bika.lims import api
from hoch.lims import logger
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport import MATCH_CODE
from hoch.lims.exportimport.bulkimport import MODE_CREATE
from hoch.lims.exportimport.bulkimport import MODE_UPDATE
from hoch.lims.exportimport.bulkimport import MODE_UPSERT
from hoch.lims.exportimport.bulkimport import RECORD_COLUMN
from hoch.lims.exportimport.bulkimport import UID_COLUMN
from hoch.lims.exportimport.bulkimport.converters import ReferenceConverter
from hoch.lims.exportimport.bulkimport.converters import to_key
from hoch.lims.exportimport.bulkimport.converters import to_text
from hoch.lims.exportimport.bulkimport.links import LinkResolver
from hoch.lims.exportimport.bulkimport.links import RowData
from hoch.lims.exportimport.bulkimport.references import ReferenceResolver
from hoch.lims.exportimport.bulkimport.utils import encode
from hoch.lims.exportimport.bulkimport.utils import get_message
from hoch.lims.exportimport.bulkimport.utils import get_raw_value
from hoch.lims.exportimport.bulkimport.utils import get_validation_message
from hoch.lims.exportimport.bulkimport.utils import translate as t
from hoch.lims.exportimport.bulkimport.validation import is_valid_dx_value
from hoch.lims.exportimport.bulkimport.validation import validate_record
from Products.Archetypes.event import ObjectEditedEvent
from ZODB.POSException import ConflictError
from zope.event import notify
from zope.interface import Invalid
from zope.lifecycleevent import ObjectModifiedEvent

ACTION_CREATE = "create"
ACTION_UPDATE = "update"
ACTION_UNCHANGED = "unchanged"
ACTION_ERROR = "error"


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
        importers = []
        for sheet in sheets:
            importer = self.get_importer(sheet)
            if importer is None:
                report.ignored.append(sheet.name)
                continue
            importers.append(importer)
        for importer in importers:
            importer.table_fields = set(
                other.table.field_name for other in importers
                if other.is_table and
                other.portal_type == importer.portal_type)
        rows = {}
        sorted_importers = sort_importers(importers)
        for importer in sorted_importers:
            rows[importer] = importer.process()
        for importer in sorted_importers:
            importer.finish()
        for importer in importers:
            report.rows.extend(rows[importer])
        return report

    def get_importer(self, sheet):
        """Returns the importer for the sheet, None if it is not supported
        """
        import_type = self.resolver.get_import_type(sheet.name)
        if import_type is not None:
            return SheetImporter(self, import_type, sheet)
        table = self.resolver.get_table(sheet.name)
        if table is not None:
            return TableImporter(self, table, sheet)
        return None


def sort_importers(importers):
    """Sorts the importers, so linked records are created before they are used

    The order of the sheets is kept as far as possible, also when there are
    records that refer to each other.
    """
    # the types go first, because the tables belong to records
    pending = sorted(importers, key=lambda importer: importer.is_table)
    result = []
    while pending:
        for importer in pending:
            others = set(other.key for other in pending
                         if other is not importer)
            if not others & importer.get_required_keys():
                break
        else:
            importer = pending[0]
        pending.remove(importer)
        result.append(importer)
    return result


class BaseImporter(object):
    """Base class for the importers of a sheet
    """
    is_table = False

    def __init__(self, importer, source, sheet):
        """
        :param source: `IBulkImportType` or `IBulkImportTable`
        """
        self.mode = importer.mode
        self.resolver = importer.resolver
        self.sheet = sheet
        self.portal_type = source.portal_type
        # identifies what the sheet creates and updates
        self.key = self.portal_type
        self.defaults = source.defaults
        self.converters = source.get_converters(self.resolver)
        self.links = LinkResolver(
            source.links, self.converters, self.resolver)
        # names of the fields whose lines are in other sheets of the workbook
        self.table_fields = set()
        # list of (record, values, form, report) whose errors might depend on
        # those lines
        self.pending = []

    def get_required_keys(self):
        """Returns the keys of the importers that have to be processed before
        """
        keys = set()
        for link in self.links.links:
            keys.update(link.get_required_keys())
        for converter in self.converters.values():
            if isinstance(converter, ReferenceConverter):
                keys.update(converter.get_allowed_types())
        keys.discard(self.key)
        return keys

    def get_values(self, row, report):
        """Links, converts and validates the cells of the row

        :param row: `RowData`
        :returns: the values that change by column name
        """
        for name, exc in self.links.apply(row):
            # do not try to convert the value again
            row.cells.pop(name, None)
            report.add_error(get_message(exc), field=name)
        for name, cell in row.defaults.items():
            row.cells.setdefault(name, cell)

        values = OrderedDict()
        for name, converter in self.converters.items():
            old = row.get_cell(name)
            try:
                if name not in row.cells:
                    # empty cells never change the stored value
                    if row.is_new and self.is_required(name):
                        self.check_required(row.cells, name)
                    continue
                cell = row.cells[name]
                if not row.is_new and to_text(cell) == to_text(old):
                    continue
                value = converter.to_value(row.context, cell)
                new = converter.to_cell(row.context, value)
                if not row.is_new and new == old:
                    continue
                self.check_value(row, name, value, new)
            except ValueError as exc:
                report.add_error(get_message(exc), field=name)
                continue
            values[name] = value
            report.changes.append((name, to_text(old), to_text(new)))
        return values

    def is_required(self, name):
        """Returns whether new rows need a value for the column
        """
        # the whole record is validated afterwards
        return False

    def check_value(self, row, name, value, cell):
        """Validates a single value

        :raises ValueError: when the value is not valid
        """
        raise NotImplementedError("Must be implemented by subclass")

    def check_record(self, obj, values, report, form=None, skip=()):
        """Reports the errors the record would have with the values

        :param obj: record, or the context to validate a new one against
        :param form: further form data the validators might look for
        :param skip: names of the fields whose value is not known yet
        :returns: whether there are errors that depend on the skipped fields
        """
        is_pending = False
        for error in validate_record(obj, self.portal_type, values, form):
            if error.used.intersection(skip):
                is_pending = True
                continue
            report.add_error(error.message, field=error.field)
        return is_pending

    def edit(self, obj, values):
        """Stores the values in the record
        """
        if api.is_at_content(obj):
            # the same type of strings as when the form is submitted
            values = encode(values)
        for name, value in values.items():
            api.edit(obj, **{name: value})

    def discard_keys(self, row, names):
        """Removes the cells the row was found by

        They might be encoded in another way than the stored values, but this
        is not a change.
        """
        for name in names:
            if to_key(row.cells.get(name)) == to_key(row.get_cell(name)):
                row.cells.pop(name, None)

    def check_required(self, cells, name):
        """Checks that the cell is not empty

        :raises ValueError: when the cell is empty
        """
        if not to_text(cells.get(name)):
            raise ValueError(t(_(
                u"bulkimport_error_name_missing",
                default=u"The value of '${name}' is missing",
                mapping={"name": name})))

    def select(self, found, processed):
        """Returns the item the row belongs to, None if it has to be created

        :param found: the items that match with the row
        :param processed: set with the items of the previous rows
        :raises ValueError: when the item does not fit to the mode
        """
        if len(found) > 1:
            raise ValueError(self.get_ambiguous_message())
        if not found:
            if self.mode == MODE_UPDATE:
                raise ValueError(t(_(
                    u"bulkimport_error_not_found",
                    default=u"The record does not exist")))
            return None
        item = list(found)[0]
        if item in processed:
            raise ValueError(t(_(
                u"bulkimport_error_row_duplicated",
                default=u"The record is already in a previous row")))
        if self.mode == MODE_CREATE:
            raise ValueError(t(_(
                u"bulkimport_error_exists",
                default=u"The record exists already")))
        processed.add(item)
        return item

    def get_ambiguous_message(self):
        return t(_(
            u"bulkimport_error_name_ambiguous",
            default=u"There is more than one record with this value, "
                    u"use the UID instead"))

    def check_stored(self, row, report):
        """Reports the values that were stored, which might not be the given

        :param row: `RowData` with the stored values
        """
        changes = []
        for name, old, new in report.changes:
            stored = to_text(row.get_cell(name))
            if stored == old:
                report.add_error(t(_(
                    u"bulkimport_error_not_stored",
                    default=u"The value '${value}' is not accepted",
                    mapping={"value": new})), field=name)
            changes.append((name, old, stored))
        report.changes = changes

    def process(self):
        """Processes the rows of the sheet

        :returns: list of `RowReport`
        """
        errors = self.check_columns()
        if errors:
            row_report = RowReport(self.sheet.name, 1)
            map(row_report.add_error, errors)
            return [row_report]
        return self.process_rows()

    def process_rows(self):
        raise NotImplementedError("Must be implemented by subclass")

    def finish(self):
        """Validates the records once all their tables have been stored
        """
        for obj, values, form, report in self.pending:
            with self.collect_errors(report):
                self.check_record(obj, values, report, form=form)

    def get_id_columns(self):
        """Returns the columns that are not values of the record
        """
        raise NotImplementedError("Must be implemented by subclass")

    def get_missing_columns(self):
        """Returns the columns that are needed but not in the sheet
        """
        raise NotImplementedError("Must be implemented by subclass")

    def check_columns(self):
        """Returns the errors found in the header of the sheet
        """
        errors = []
        columns = self.sheet.columns
        used = set()
        for row in self.sheet.rows:
            used.update(row.values)

        supported = set(self.converters).union(
            self.get_id_columns(), self.links.get_extra_columns())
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
            elif column not in supported:
                errors.append(t(_(
                    u"bulkimport_error_column_unknown",
                    default=u"The column '${name}' is not supported",
                    mapping={"name": column})))

        for column in self.get_missing_columns():
            errors.append(t(_(
                u"bulkimport_error_column_missing",
                default=u"The column '${name}' is missing",
                mapping={"name": column})))
        return errors

    @contextmanager
    def collect_errors(self, report):
        """Adds the exceptions raised by the code to the report of the row
        """
        try:
            yield
        except ConflictError:
            raise
        except Exception as exc:
            message = get_message(exc)
            if type(exc) is not ValueError:
                logger.exception("Bulk import of %r failed in row %s",
                                 self.sheet.name, report.number)
                message = u"{}: {}".format(type(exc).__name__, message)
            report.add_error(message)

    def notify_modified(self, obj):
        """Reindexes the record and takes the snapshot for the audit log

        Sends the same event as when the edit form is saved.
        """
        obj.reindexObject()
        if api.is_at_content(obj):
            notify(ObjectEditedEvent(obj))
        else:
            notify(ObjectModifiedEvent(obj))


class SheetImporter(BaseImporter):
    """Creates and updates the records of a single portal type
    """

    def __init__(self, importer, import_type, sheet):
        super(SheetImporter, self).__init__(importer, import_type, sheet)
        self.import_type = import_type
        self.fields = import_type.get_fields()
        self.match_field = import_type.get_match_field(importer.match_by)
        self.blank = import_type.get_blank()
        self.objects = OrderedDict()
        self.values = {}
        self.processed = set()
        # list of (record, report) of the new records
        self.created = []

    def process_rows(self):
        self.load_objects()
        return map(self.process_row, self.sheet.rows)

    def get_id_columns(self):
        return [UID_COLUMN]

    def get_missing_columns(self):
        if set([UID_COLUMN, self.match_field]) & set(self.sheet.columns):
            return []
        return [self.match_field]

    def load_objects(self):
        """Loads the existing records and the values that must be unique
        """
        names = set(self.import_type.unique_fields)
        names.add(self.match_field)
        self.values = dict((name, {}) for name in names)
        # keep track of the names that change
        self.resolver.get_names(self.portal_type)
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
            text = to_key(get_raw_value(obj, self.fields[name]))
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
        with self.collect_errors(report):
            obj = self.find_object(row)
            if obj is None:
                self.create(row, report)
            else:
                self.update(obj, row, report)
        return report

    def find_object(self, row):
        """Returns the existing record of the row or None

        :raises ValueError: when the record does not fit to the mode
        """
        uid = to_text(row.values.get(UID_COLUMN))
        name = to_key(row.values.get(self.match_field))
        if uid:
            uids = set([uid]) & set(self.objects)
            if not uids:
                raise ValueError(t(_(
                    u"bulkimport_error_uid_not_found",
                    default=u"There is no record with this UID")))
        else:
            self.check_required(row.values, self.match_field)
            uids = self.values[self.match_field].get(name, set())
        uid = self.select(uids, self.processed)
        return self.objects[uid] if uid else None

    def get_row(self, obj, cells=()):
        """Returns the row data of an existing record
        """
        return RowData(
            obj, cells, self.converters,
            lambda name: get_raw_value(obj, self.fields[name]))

    def check_value(self, row, name, value, cell):
        self.check_unique(name, cell, None if row.is_new else row.context)
        if api.is_at_content(row.context):
            # the validators need all the values of the record
            return
        try:
            self.fields[name].bind(row.context).validate(value)
        except Invalid as exc:
            raise ValueError(get_validation_message(exc))

    def check_unique(self, name, value, obj=None):
        """Checks that no other record has the same value

        :raises ValueError: when the value is in use
        """
        if name not in self.import_type.unique_fields:
            return
        uids = set(self.values[name].get(to_key(value), ()))
        if obj is not None:
            uids.discard(api.get_uid(obj))
        if uids:
            raise ValueError(t(_(
                u"bulkimport_error_not_unique",
                default=u"'${value}' is used by another record",
                mapping={"value": to_text(value)})))

    def create(self, row, report):
        """Creates the record
        """
        report.action = ACTION_CREATE
        if not self.import_type.can_create():
            report.add_error(t(_(
                u"bulkimport_error_not_allowed",
                default=u"You are not allowed to create this record")))
            return
        values = self.get_values(
            RowData(self.blank, row.values, self.converters,
                    defaults=self.defaults), report)
        is_pending = not report.errors and self.check_record(
            self.blank, values, report, skip=self.table_fields)
        if report.errors:
            return
        if api.is_at_content(self.blank):
            values = encode(values)
        obj = api.create(self.import_type.get_container(),
                         self.portal_type, **values)
        self.check_stored(self.get_row(obj), report)
        self.created.append((obj, report))
        if is_pending:
            self.pending.append((obj, values, None, report))
        self.processed.add(api.get_uid(obj))
        self.remember(obj)

    def update(self, obj, row, report):
        """Updates the fields of the record that change
        """
        data = self.get_row(obj, row.values)
        if not report.name:
            report.name = to_text(data.get_cell(self.match_field))
        if not to_text(row.values.get(UID_COLUMN)):
            self.discard_keys(data, [self.match_field])
        values = self.get_values(data, report)
        is_pending = values and not report.errors and self.check_record(
            obj, values, report, skip=self.table_fields)
        if report.errors or not values:
            return
        report.action = ACTION_UPDATE
        if is_pending:
            self.pending.append((obj, values, None, report))
        self.edit(obj, values)
        self.check_stored(self.get_row(obj), report)
        self.notify_modified(obj)
        self.remember(obj)

    def finish(self):
        super(SheetImporter, self).finish()
        for obj, report in self.created:
            with self.collect_errors(report):
                self.check_object(obj, report)

    def check_object(self, obj, report):
        """Reports the validation errors of a new record
        """
        fields = api.get_fields(obj)
        for name, error in (api.validate(obj) or {}).items():
            if name in fields and is_valid_dx_value(obj, fields[name]):
                continue
            # the errors of the rules between fields have the name of the
            # schema, which means nothing to the user
            report.add_error(t(error), field=name if name in fields else None)


class TableImporter(BaseImporter):
    """Adds and updates the lines of the tables of a portal type

    Each row of the sheet is a line of the table of a record. Lines that are
    not in the sheet are kept as they are.
    """
    is_table = True

    def __init__(self, importer, table, sheet):
        super(TableImporter, self).__init__(importer, table, sheet)
        self.table = table
        self.key = (table.portal_type, table.field_name)
        self.table_field = table.get_table_field(self.resolver)
        self.table_lines = self.resolver.get_table_lines(table)
        # changes by UID of the record
        self.changes = OrderedDict()

    def get_required_keys(self):
        keys = super(TableImporter, self).get_required_keys()
        keys.add(self.portal_type)
        return keys

    def get_id_columns(self):
        return [RECORD_COLUMN]

    def get_missing_columns(self):
        columns = [RECORD_COLUMN] + list(self.table.key_columns)
        return [name for name in columns if name not in self.sheet.columns]

    def process_rows(self):
        reports = map(self.process_row, self.sheet.rows)
        for changes in self.changes.values():
            if changes.has_errors or not changes.lines:
                continue
            # the errors of the table are displayed in its first modified row
            report = changes.lines[0][1]
            with self.collect_errors(report):
                self.store(changes, report)
        return reports

    def process_row(self, row):
        """Adds or updates a line, but does not store it yet
        """
        names = (RECORD_COLUMN, ) + tuple(self.table.key_columns)
        name = u" / ".join(to_text(row.values.get(name)) for name in names)
        report = RowReport(self.sheet.name, row.number, name)
        map(report.add_error, row.errors)
        changes = None
        with self.collect_errors(report):
            changes = self.get_changes(row)
            if not report.errors:
                self.update_line(changes, row, report)
        if changes and report.errors:
            changes.has_errors = True
        return report

    def get_changes(self, row):
        """Returns the changes of the table the row belongs to
        """
        self.check_required(row.values, RECORD_COLUMN)
        uid = self.resolver.resolve(
            to_text(row.values[RECORD_COLUMN]), (self.portal_type, ))
        if uid not in self.changes:
            obj = api.get_object_by_uid(uid)
            lines = self.table_lines.get_lines(obj)
            self.changes[uid] = TableChanges(obj, lines)
        return self.changes[uid]

    def is_required(self, name):
        return self.table_field.is_required(name)

    def check_value(self, row, name, value, cell):
        self.table_field.validate_cell(row.context, name, value)

    def get_row(self, obj, line, cells=()):
        """Returns the row data of an existing line
        """
        return RowData(obj, cells, self.converters, line.get)

    def update_line(self, changes, row, report):
        """Sets the values of the row to the line, that is added if missing
        """
        obj = changes.obj
        index = self.find_line(changes, row)
        if index is None:
            line = self.table_field.get_new_line()
            data = RowData(obj, row.values, self.converters,
                           defaults=self.defaults)
        else:
            line = changes.table[index]
            data = self.get_row(obj, line, row.values)
            self.discard_keys(data, self.table.key_columns)

        values = self.get_values(data, report)
        if report.errors or not values:
            return
        report.action = ACTION_UPDATE
        if data.is_new:
            report.action = ACTION_CREATE
            index = len(changes.table)
            changes.table.append(line)
            changes.processed.add(index)
        line.update(values)
        self.table_lines.add(obj, line)
        changes.lines.append((index, report))

    def find_line(self, changes, row):
        """Returns the position of the line in the table, None if missing

        :raises ValueError: when the line does not fit to the mode
        """
        names = self.table.key_columns
        for name in names:
            self.check_required(row.values, name)
        cells = [to_key(row.values[name]) for name in names]
        keys = []
        for line in changes.table:
            data = self.get_row(changes.obj, line)
            keys.append([to_key(data.get_cell(name)) for name in names])
        if cells not in keys:
            # the cells might contain another name for the same value
            data = RowData(changes.obj, row.values, self.converters)
            cells = [self.links.normalize(data, name) for name in names]
        found = [index for index, key in enumerate(keys) if key == cells]
        if not found:
            # the code of the linked record might have changed
            found = [index for index, key in enumerate(keys) if all(
                cell == text or self.links.is_same(name, cell, text)
                for name, cell, text in zip(names, cells, key))]
        return self.select(found, changes.processed)

    def get_ambiguous_message(self):
        return t(_(
            u"bulkimport_error_line_ambiguous",
            default=u"The table has more than one line with this value"))

    def store(self, changes, report):
        """Stores the table in the record
        """
        obj = changes.obj
        field_name = self.table.field_name
        lines = self.table_field.prepare(obj, changes.table)
        self.table_field.validate(obj, lines)
        values = {field_name: self.table_field.get_submitted(lines)}
        form = self.table.get_form(obj, lines)
        is_pending = self.check_record(
            obj, values, report, form=form,
            skip=self.table_fields - set([field_name]))
        if report.errors:
            return
        if is_pending:
            self.pending.append((obj, values, form, report))
        self.edit(obj, {field_name: lines})
        self.check_table(changes)
        self.notify_modified(obj)
        self.resolver.update(obj)

    def check_table(self, changes):
        """Checks that the stored lines are the expected ones
        """
        lines = self.table_field.get_lines(changes.obj)
        if len(lines) != len(changes.table):
            raise ValueError(t(_(
                u"bulkimport_error_lines_not_stored",
                default=u"Some lines of the table are not accepted")))
        for index, report in changes.lines:
            self.check_stored(
                self.get_row(changes.obj, lines[index]), report)


class TableChanges(object):
    """Changes to the table of a record
    """

    def __init__(self, obj, table):
        self.obj = obj
        self.table = table
        # positions of the lines that were in a previous row
        self.processed = set()
        # list of (position, report) of the modified lines
        self.lines = []
        self.has_errors = False
