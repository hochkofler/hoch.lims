# -*- coding: utf-8 -*-

from contextlib import contextmanager

import six
from bika.lims import api
from hoch.lims import messageFactory as _
from Products.Archetypes.interfaces.field import ITextField
from senaite.core import i18n
from z3c.form.error import MultipleErrors


def translate(message):
    """Returns the translation of the message as unicode

    The core returns encoded strings, that cannot be inserted into others as
    soon as the translation contains an accent.
    """
    return i18n.translate(message, to_utf8=False)


def convert_strings(value, func):
    """Returns a copy of the value with the function applied to its strings
    """
    if isinstance(value, dict):
        return dict((key, convert_strings(val, func))
                    for key, val in value.items())
    if isinstance(value, list):
        return [convert_strings(val, func) for val in value]
    if isinstance(value, six.string_types):
        return func(value)
    return value


def encode(value):
    """Encodes the unicode strings of the value as UTF-8
    """
    return convert_strings(value, api.to_utf8)


def decode(value):
    """Decodes the UTF-8 strings of the value
    """
    return convert_strings(value, api.safe_unicode)


def get_message(exc):
    """Returns the message of the exception
    """
    if isinstance(exc, UnicodeError):
        # raised by code that does not expect some characters. The arguments
        # mean nothing to the user
        return translate(_(
            u"bulkimport_error_characters",
            default=u"The value is not valid or contains characters that are "
                    u"not supported"))
    return u" ".join(
        api.safe_unicode(arg) if isinstance(arg, six.string_types)
        else six.text_type(arg) for arg in exc.args)


def get_validation_message(exc):
    """Returns the message of a validation error

    The error of a table contains those of its lines, and these the ones of
    each column.
    """
    if isinstance(exc, MultipleErrors):
        # list of (number of the line, name, message)
        return u", ".join(u"{}: {}".format(
            error[0], api.safe_unicode(error[-1])) for error in exc.errors)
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
        return translate(doc())
    # rules that are defined by a function give the message themselves
    return translate(contained or type(exc).__name__)


class FormData(dict):
    """Form data that remembers which values were read
    """

    def __init__(self, *args, **kw):
        super(FormData, self).__init__(*args, **kw)
        self.used = set()

    def __getitem__(self, name):
        self.used.add(name)
        return super(FormData, self).__getitem__(name)

    def get(self, name, default=None):
        self.used.add(name)
        return super(FormData, self).get(name, default)

    def __contains__(self, name):
        self.used.add(name)
        return super(FormData, self).__contains__(name)

    has_key = __contains__


@contextmanager
def submitted_form(form):
    """Runs the code as if the form was submitted with the given data

    Some validators read the values from the request, and also remember there
    that they were called already. The request is restored at the end.

    :param form: `FormData`
    """
    request = api.get_request()
    former = request.form
    other = dict(request.other)
    for name, value in former.items():
        form.setdefault(name, value)
    request.form = form
    # values that were looked up before have priority over the form
    for name in form:
        request.other.pop(name, None)
    try:
        yield request
    finally:
        request.form = former
        request.other.clear()
        request.other.update(other)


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
