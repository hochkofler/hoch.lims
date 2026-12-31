# -*- coding: utf-8 -*-

from collections import namedtuple
from functools import partial

from bika.lims import api
from hoch.lims import logger
from hoch.lims.exportimport.bulkimport.types import is_editable_at_field
from hoch.lims.exportimport.bulkimport.utils import decode
from hoch.lims.exportimport.bulkimport.utils import encode
from hoch.lims.exportimport.bulkimport.utils import FormData
from hoch.lims.exportimport.bulkimport.utils import get_message
from hoch.lims.exportimport.bulkimport.utils import get_raw_value
from hoch.lims.exportimport.bulkimport.utils import get_validation_message
from hoch.lims.exportimport.bulkimport.utils import submitted_form
from hoch.lims.exportimport.bulkimport.utils import translate as t
from plone.dexterity.utils import iterSchemataForType
from z3c.form.error import MultipleErrors
from z3c.form.interfaces import IManagerValidator
from z3c.form.interfaces import IValidator
from z3c.form.validator import Data
from z3c.form.validator import InvariantsValidator
from z3c.form.validator import NoInputData
from z3c.form.validator import SimpleFieldValidator
from zope.component import getMultiAdapter
from zope.interface import Invalid
from zope.schema import getFieldsInOrder

# `field` is None if the error does not belong to a single field. `used` are
# the names of the values the outcome depends on
ValidationError = namedtuple("ValidationError", ["field", "message", "used"])


def validate_record(obj, portal_type, values, form=None):
    """Returns the errors of the record if it had the given values

    The values are validated together before any of them is stored, like when
    the edit form is submitted. Some of them are only valid in combination
    with others, e.g. the limits of an analysis service.

    Errors that do not depend on any of the values are left out. The record
    had them before, so they must not prevent the update.

    :param obj: record, or the context to validate a new one against. See
        `BulkImportType.get_blank`
    :param values: new values by field name
    :param form: further form data the validators might look for
    :returns: list of `ValidationError`
    """
    if api.is_at_content(obj):
        errors = get_at_errors(obj, values, form)
    else:
        errors = get_dx_errors(obj, portal_type, values)
    names = set(values).union(form or ())
    return [error for error in errors if names & error.used]


def get_at_errors(obj, values, form=None):
    """Returns the errors of an Archetypes record with the new values
    """
    fields = [field for field in obj.Schema().fields()
              if is_editable_at_field(obj, field)]
    # the validators expect encoded strings, like the ones from the form
    values = encode(values)
    data = dict((field.getName(), get_raw_value(obj, field))
                for field in fields)
    data.update(values)
    data.update(encode(form or {}))
    # missing values are not submitted
    data = FormData(item for item in data.items() if item[1] is not None)
    errors = []
    with submitted_form(data) as request:
        for field in fields:
            name = field.getName()
            if name in values:
                value = values[name]
            else:
                accessor = field.getEditAccessor(obj) or \
                    field.getAccessor(obj)
                value = accessor() if accessor else field.get(obj)
            data.used = set([name])
            error = validate_at_field(field, value, obj, request)
            if error:
                errors.append(ValidationError(name, t(error), data.used))
    return errors


def validate_at_field(field, value, obj, request):
    """Returns the error of the value, None if it is valid
    """
    try:
        return field.validate(value, obj, errors={}, REQUEST=request)
    except UnicodeError as exc:
        # some validators fail to build their own message
        logger.warning("Bulk import: validator of %r failed: %r",
                       field.getName(), exc)
        return get_message(exc)


class RecordData(Data):
    """Values of a Dexterity record that remembers which ones were read
    """

    def __init__(self, schema, data, context):
        self._used = set()
        super(RecordData, self).__init__(schema, data, context)

    def __getattr__(self, name):
        value = super(RecordData, self).__getattr__(name)
        self._used.add(name)
        if value is None and self._Data_schema___[name].required:
            # the form does not submit missing values. They are reported by
            # the field itself
            raise NoInputData(name)
        return value


def get_dx_errors(obj, portal_type, values):
    """Returns the errors of a Dexterity record with the new values

    These are the ones of the rules between the fields and of the validators
    that are registered for the edit form. Each value is validated by its own
    field before.
    """
    is_new = api.get_portal_type(obj) != portal_type
    schemata = list(iterSchemataForType(portal_type))
    data = {}
    for schema in schemata:
        for name, field in getFieldsInOrder(schema):
            if name in values:
                data[name] = values[name]
            elif is_new:
                data[name] = field.bind(obj).default
            else:
                data[name] = get_dx_value(obj, field)
    # the rules compare the values with the ones of the context, if any
    context = None if is_new else obj
    errors = []
    for schema in schemata:
        for name, field in getFieldsInOrder(schema):
            if name in values:
                message = validate_dx_field(field, values[name], obj)
                if message:
                    errors.append(
                        ValidationError(name, message, set([name])))
        for rule in get_rules(schema, obj):
            record = RecordData(schema, data, context)
            for exc in rule(record):
                errors.append(ValidationError(
                    None, get_validation_message(exc), record._used))
    return errors


def get_form_validator(provided, obj, field_or_schema, default):
    """Returns the validator that is registered for the edit form

    :param default: class of the validator used if there is no other
    :returns: None for the default validator
    """
    # there is neither a form nor a widget
    validator = getMultiAdapter(
        (obj, api.get_request(), None, field_or_schema, None), provided)
    return None if type(validator) is default else validator


def validate_dx_field(field, value, obj):
    """Returns the error of the validator of the edit form, None if valid
    """
    validator = get_form_validator(
        IValidator, obj, field, SimpleFieldValidator)
    if validator is None:
        return None
    try:
        validator.validate(value)
    except (Invalid, MultipleErrors) as exc:
        return get_validation_message(exc)
    except UnicodeError as exc:
        return get_message(exc)


def get_rules(schema, obj):
    """Returns the functions that return the errors between the fields
    """
    validator = get_form_validator(
        IManagerValidator, obj, schema, InvariantsValidator)
    if validator is not None:
        # validates the invariants as well
        return [validator.validateObject]
    return [partial(get_invariant_errors, rule)
            for rule in get_invariants(schema)]


def get_invariant_errors(rule, record):
    try:
        rule(record)
    except NoInputData:
        return []
    except Invalid as exc:
        return [exc]
    return []


def get_invariants(schema):
    """Returns the rules between the fields of the schema
    """
    return [rule for iface in schema.__iro__
            for rule in iface.queryDirectTaggedValue("invariants", ())]


def get_dx_value(obj, field):
    try:
        return get_raw_value(obj, field)
    except AttributeError:
        # fields of a behavior that were never stored
        return field.default


def is_valid_dx_value(obj, field):
    """Returns whether the stored value is valid once its strings are decoded

    Default values and setters might store encoded strings, that the field
    does not accept, but the edit form submits them decoded.
    """
    if api.is_at_content(obj):
        return False
    try:
        field.bind(obj).validate(decode(get_dx_value(obj, field)))
    except Invalid:
        return False
    return True
