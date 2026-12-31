# -*- coding: utf-8 -*-

from contextlib import contextmanager

import six
from bika.lims import api
from Products.Archetypes.interfaces.field import ITextField
from senaite.core.i18n import translate as t


def encode(value):
    """Encodes the unicode strings of the value as UTF-8
    """
    if isinstance(value, dict):
        return dict((key, encode(val)) for key, val in value.items())
    if isinstance(value, list):
        return map(encode, value)
    if isinstance(value, six.text_type):
        return api.to_utf8(value)
    return value


def get_validation_message(exc):
    """Returns the message of a validation error

    The error of a table contains those of its lines, and these the ones of
    each column.
    """
    contained = exc.args[0] if exc.args else None
    if isinstance(contained, (list, tuple)):
        messages = []
        for error in contained:
            if not isinstance(error, Exception):
                continue
            message = get_validation_message(error)
            name = getattr(getattr(error, "field", None), "__name__", None)
            if name:
                message = u"{}: {}".format(name, message)
            if message not in messages:
                messages.append(message)
        if messages:
            return u", ".join(messages)
    doc = getattr(exc, "doc", None)
    if doc:
        return api.safe_unicode(t(doc()))
    # rules that are defined by a function give the message themselves
    return api.safe_unicode(t(contained) if contained else type(exc).__name__)


@contextmanager
def submitted_form(form):
    """Runs the code as if the form was submitted with the given data

    Some validators read the values from the request, and also remember there
    that they were called already. The request is restored at the end.
    """
    request = api.get_request()
    backups = [(data, dict(data)) for data in (request.form, request.other)]
    request.form.update(form)
    # values that were looked up before have priority over the form
    for key in form:
        request.other.pop(key, None)
    try:
        yield request
    finally:
        for data, backup in backups:
            data.clear()
            data.update(backup)


def get_raw_value(obj, field):
    """Returns the stored value, with UIDs instead of objects for references
    """
    if hasattr(field, "get_raw"):
        return field.get_raw(obj)
    if hasattr(field, "relationship") and hasattr(field, "getRaw"):
        return field.getRaw(obj)
    if ITextField.providedBy(field):
        # the getter converts the text to HTML, e.g. `<` to `&lt;`
        return field.getRaw(obj)
    return field.get(obj)


def get_field_value(obj, name):
    """Returns the stored value of the field of the object
    """
    fields = api.get_fields(obj)
    if name not in fields:
        raise KeyError(u"{} has no field '{}'".format(
            api.get_portal_type(obj), name))
    return get_raw_value(obj, fields[name])
