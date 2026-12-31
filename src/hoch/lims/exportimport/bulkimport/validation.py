# -*- coding: utf-8 -*-

from bika.lims import api
from hoch.lims.exportimport.bulkimport.types import is_editable_at_field
from hoch.lims.exportimport.bulkimport.utils import encode
from hoch.lims.exportimport.bulkimport.utils import get_raw_value
from hoch.lims.exportimport.bulkimport.utils import get_validation_message
from hoch.lims.exportimport.bulkimport.utils import submitted_form
from plone.dexterity.utils import iterSchemataForType
from senaite.core.i18n import translate as t
from z3c.form.validator import Data
from zope.interface import Invalid
from zope.schema import getFieldsInOrder


def validate_record(obj, portal_type, values, form=None):
    """Returns the errors of the record if it had the given values

    The values are validated together before any of them is stored, like when
    the edit form is submitted. Some of them are only valid in combination
    with others, e.g. the limits of an analysis service.

    The errors other fields had before are left out, because they must not
    prevent the update of the record.

    :param obj: record, or the context to validate a new one against. See
        `BulkImportType.get_blank`
    :param values: new values by field name
    :param form: further form data the validators might look for
    :returns: list of (field name or None, message)
    """
    def get_errors(values, form=None):
        if api.is_at_content(obj):
            return get_at_errors(obj, values, form)
        return get_dx_errors(obj, portal_type, values)

    errors = get_errors(values, form)
    if all(name in values for name, message in errors):
        return errors
    known = get_errors({})
    return [error for error in errors
            if error[0] in values or error not in known]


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
    data = dict(item for item in data.items() if item[1] is not None)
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
            error = field.validate(value, obj, errors={}, REQUEST=request)
            if error:
                errors.append((name, t(error)))
    return errors


def get_dx_errors(obj, portal_type, values):
    """Returns the errors of the rules between the fields of a Dexterity
    record with the new values

    Each value is validated by its own field before.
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
        found = []
        try:
            schema.validateInvariants(Data(schema, data, context), found)
        except Invalid:
            # contains the errors that were found
            pass
        errors.extend((None, get_validation_message(exc)) for exc in found)
    return errors


def get_dx_value(obj, field):
    try:
        return get_raw_value(obj, field)
    except AttributeError:
        # fields of a behavior that were never stored
        return field.default
