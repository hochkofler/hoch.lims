# -*- coding: utf-8 -*-

import re
import unicodedata
from datetime import date
from datetime import datetime
from datetime import timedelta
from decimal import Decimal
from decimal import InvalidOperation

import six
from bika.lims import api
from bika.lims.browser.fields import DurationField as ATDurationField
from bika.lims.browser.widgets import DecimalWidget
from bika.lims.interfaces.field import IUIDReferenceField as IATReferenceField
from DateTime import DateTime
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport.interfaces import IFieldConverter
from hoch.lims.exportimport.bulkimport.interfaces import IReferenceResolver
from hoch.lims.exportimport.bulkimport.utils import translate as t
from Products.Archetypes.interfaces import field as atfield
from Products.Archetypes.Widget import StringWidget
from senaite.core.api import dtime
from senaite.core.schema.interfaces import IDatetimeField
from senaite.core.schema.interfaces import IDurationField
from senaite.core.schema.interfaces import IUIDReferenceField
from zope.component import adapter
from zope.interface import implementer
from zope.schema import interfaces as dxfield

TRUE_VALUES = ("true", "yes", "1")
FALSE_VALUES = ("false", "no", "0")

# Characters that cannot be stored in a spreadsheet, because they are not
# allowed in XML. All the others are kept
ILLEGAL_CHARACTERS = re.compile(
    u"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")

DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S")

DURATION_UNITS = ("d", "h", "m", "s")
DURATION_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
DURATION_REGEX = re.compile(r"^(\d+d)?\s*(\d+h)?\s*(\d+m)?\s*(\d+s)?$")


def to_text(value):
    """Converts the value of a cell or field to a stripped unicode

    Numbers keep the look they have in the spreadsheet: codes like `1001` are
    read as 1001.0 and small limits like `0.00001` as 1e-05.
    """
    if value is None:
        return u""
    if isinstance(value, bool):
        return six.text_type(value)
    if isinstance(value, float):
        value = format(Decimal(repr(value)), "f")
        if "." in value:
            value = value.rstrip("0").rstrip(".")
    if not isinstance(value, six.string_types):
        value = six.text_type(value)
    value = ILLEGAL_CHARACTERS.sub(u"", api.safe_unicode(value))
    return value.replace(u"\r\n", u"\n").strip()


def to_key(value):
    """Returns the text to compare a value with others

    The same character can be written in several ways, e.g. an accented letter
    is a single character or a letter followed by the accent, depending on the
    system that was used. They look the same, so they have to be equal.
    """
    return unicodedata.normalize("NFC", to_text(value))


def to_texts(value):
    """Returns the set of texts to compare a value, that might be a list
    """
    if not isinstance(value, (list, tuple, set)):
        value = [value]
    return set(filter(None, map(to_key, value)))


def to_lines(cell):
    """Splits the value of a cell with several values, one per line
    """
    return filter(None, map(to_text, to_text(cell).split(u"\n")))


def to_decimal(cell):
    """Converts the value of a cell to a decimal number
    """
    try:
        # digits of other scripts are not supported by the validators
        value = Decimal(to_text(cell).encode("ascii"))
    except (InvalidOperation, UnicodeError):
        value = None
    if value is None or not value.is_finite():
        raise ValueError(t(_(
            u"bulkimport_error_number",
            default=u"'${value}' is not a number",
            mapping={"value": to_text(cell)})))
    return value


def to_integer(cell):
    """Converts the value of a cell to an integer
    """
    value = to_decimal(cell)
    if value != value.to_integral_value():
        raise ValueError(t(_(
            u"bulkimport_error_integer",
            default=u"'${value}' is not a whole number",
            mapping={"value": to_text(cell)})))
    return int(value)


def to_datetime(cell):
    """Converts the value of a cell to a naive datetime
    """
    if isinstance(cell, datetime):
        return cell
    if isinstance(cell, date):
        return datetime(cell.year, cell.month, cell.day)
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(to_text(cell), fmt)
        except ValueError:
            continue
    raise ValueError(t(_(
        u"bulkimport_error_date",
        default=u"'${value}' is not a date with the format YYYY-MM-DD",
        mapping={"value": to_text(cell)})))


def format_datetime(value):
    """Formats a datetime, without the time if it is midnight
    """
    if (value.hour, value.minute, value.second) == (0, 0, 0):
        return api.safe_unicode(value.strftime(DATE_FORMATS[0]))
    if value.second == 0:
        return api.safe_unicode(value.strftime(DATE_FORMATS[1]))
    return api.safe_unicode(value.strftime(DATE_FORMATS[2]))


def to_seconds(cell):
    """Converts a duration like `1d 2h 30m` to seconds
    """
    text = to_text(cell).lower()
    match = DURATION_REGEX.match(text)
    if not text or not match:
        raise ValueError(t(_(
            u"bulkimport_error_duration",
            default=u"'${value}' is not a duration like '1d 2h 30m'",
            mapping={"value": to_text(cell)})))
    return sum(int(part[:-1]) * DURATION_SECONDS[part[-1]]
               for part in match.groups() if part)


def split_seconds(seconds):
    """Splits the seconds into a list of (unit, amount)
    """
    parts = []
    for unit in DURATION_UNITS:
        amount, seconds = divmod(seconds, DURATION_SECONDS[unit])
        parts.append((unit, amount))
    return parts


def format_seconds(seconds):
    """Formats the seconds as a duration like `1d 2h 30m`
    """
    parts = [u"{}{}".format(amount, unit)
             for unit, amount in split_seconds(seconds) if amount]
    return u" ".join(parts) or u"0d"


def find_option(options, cell):
    """Returns the value of the option selected by the cell

    An option can be selected by its value or by its title.

    :param options: list of (value, title)
    """
    text = to_key(cell)
    for value, title in options:
        if to_key(value) == text:
            return value
    matches = [value for value, title in options
               if to_key(title).lower() == text.lower()]
    if len(matches) == 1:
        return matches[0]
    raise ValueError(t(_(
        u"bulkimport_error_option",
        default=u"'${value}' is not one of the available options",
        mapping={"value": to_text(cell)})))


@implementer(IFieldConverter)
class FieldConverter(object):
    """Base class for the converters, suitable for text fields
    """

    def __init__(self, field, resolver):
        self.field = field
        self.resolver = resolver

    def to_cell(self, context, value):
        return to_text(value)

    def to_value(self, context, cell):
        return to_text(cell)


class BooleanConverter(FieldConverter):
    """Converter for Archetypes and Dexterity boolean fields
    """

    def to_cell(self, context, value):
        return bool(value)

    def to_value(self, context, cell):
        text = to_text(cell).lower()
        if text in TRUE_VALUES:
            return True
        if text in FALSE_VALUES:
            return False
        raise ValueError(t(_(
            u"bulkimport_error_boolean",
            default=u"'${value}' is neither TRUE nor FALSE",
            mapping={"value": to_text(cell)})))


@adapter(atfield.IBooleanField, IReferenceResolver)
class ATBooleanConverter(BooleanConverter):
    pass


@adapter(dxfield.IBool, IReferenceResolver)
class DXBooleanConverter(BooleanConverter):
    pass


class IntegerConverter(FieldConverter):
    """Converter for Archetypes and Dexterity integer fields
    """

    def to_cell(self, context, value):
        return u"" if value in (None, "") else int(value)

    def to_value(self, context, cell):
        return to_integer(cell)


@adapter(atfield.IIntegerField, IReferenceResolver)
class ATIntegerConverter(IntegerConverter):
    """Archetypes integer fields may be limited to some options
    """

    def to_value(self, context, cell):
        if self.field.vocabulary:
            options = self.field.Vocabulary(context).items()
            return int(find_option(options, cell))
        return to_integer(cell)


@adapter(dxfield.IInt, IReferenceResolver)
class DXIntegerConverter(IntegerConverter):
    pass


class FloatConverter(FieldConverter):
    """Converter for Archetypes and Dexterity float fields
    """

    def to_cell(self, context, value):
        return u"" if value in (None, "") else float(value)

    def to_value(self, context, cell):
        return float(to_decimal(cell))


@adapter(atfield.IFloatField, IReferenceResolver)
class ATFloatConverter(FloatConverter):
    pass


@adapter(dxfield.IFloat, IReferenceResolver)
class DXFloatConverter(FloatConverter):
    pass


@adapter(dxfield.IDecimal, IReferenceResolver)
class DXDecimalConverter(FloatConverter):

    def to_value(self, context, cell):
        return to_decimal(cell)


@adapter(atfield.IFixedPointField, IReferenceResolver)
class ATFixedPointConverter(FloatConverter):
    """Fixed point fields expect a string and cut the remaining decimals off
    """

    def to_value(self, context, cell):
        value = to_decimal(cell)
        precision = self.field.precision
        if value != value.quantize(Decimal(10) ** -precision):
            raise ValueError(t(_(
                u"bulkimport_error_decimals",
                default=u"'${value}' has more than ${precision} decimals",
                mapping={"value": to_text(cell), "precision": precision})))
        return "{:.{}f}".format(value, precision)


@adapter(dxfield.ITextLine, IReferenceResolver)
class DXTextLineConverter(FieldConverter):
    pass


@adapter(dxfield.IText, IReferenceResolver)
class DXTextConverter(FieldConverter):
    pass


@adapter(atfield.ITextField, IReferenceResolver)
class ATTextConverter(FieldConverter):
    pass


@adapter(atfield.IStringField, IReferenceResolver)
class ATStringConverter(FieldConverter):
    """Archetypes string fields may be limited to one or several options, or
    to numbers like the limits of a service
    """

    def is_multi_valued(self):
        return bool(self.field.multiValued)

    def to_cell(self, context, value):
        if self.is_multi_valued():
            if isinstance(value, six.string_types):
                value = [value]
            return u"\n".join(filter(None, map(to_text, value or [])))
        return to_text(value)

    def to_value(self, context, cell):
        lines = [to_text(cell)]
        if self.is_multi_valued():
            lines = to_lines(cell)
        if self.field.vocabulary:
            options = self.field.Vocabulary(context).items()
            lines = [find_option(options, line) for line in lines]
        if isinstance(self.field.widget, DecimalWidget):
            # the widget does not allow anything else to be typed. The text is
            # kept as it is, because the number of decimals matters
            for line in lines:
                to_decimal(line)
        elif isinstance(self.field.widget, StringWidget):
            # the same for the line breaks
            for line in lines:
                self.check_single_line(line)
        if self.is_multi_valued():
            return lines
        return lines[0]

    def check_single_line(self, text):
        if u"\n" in text or u"\r" in text:
            raise ValueError(t(_(
                u"bulkimport_error_single_line",
                default=u"The value cannot contain line breaks")))


@adapter(atfield.ILinesField, IReferenceResolver)
class ATLinesConverter(ATStringConverter):

    def is_multi_valued(self):
        return True


@adapter(dxfield.IChoice, IReferenceResolver)
class DXChoiceConverter(FieldConverter):

    def get_options(self, context):
        field = self.field.bind(context)
        return [(term.value, term.title or term.token)
                for term in field.vocabulary]

    def to_value(self, context, cell):
        return find_option(self.get_options(context), cell)


class DXChoicesConverter(DXChoiceConverter):
    """Converter for lists of choices, with one choice per line
    """

    def get_options(self, context):
        field = self.field.value_type.bind(context)
        return [(term.value, term.title or term.token)
                for term in field.vocabulary]

    def to_cell(self, context, value):
        return u"\n".join(map(to_text, value or []))

    def to_value(self, context, cell):
        options = self.get_options(context)
        return [find_option(options, line) for line in to_lines(cell)]


@implementer(IFieldConverter)
@adapter(dxfield.IList, IReferenceResolver)
def dx_list_converter(field, resolver):
    """Only the lists of choices are supported

    Lists of records, like the interim fields, do not fit into a cell.
    """
    if dxfield.IChoice.providedBy(field.value_type):
        return DXChoicesConverter(field, resolver)
    return None


class ReferenceConverter(FieldConverter):
    """Converter for UID reference fields, with one reference per line
    """

    def is_multi_valued(self):
        raise NotImplementedError("Must be implemented by subclass")

    def get_allowed_types(self):
        allowed_types = self.field.allowed_types or ()
        if isinstance(allowed_types, six.string_types):
            allowed_types = (allowed_types, )
        return tuple(allowed_types)

    def to_cell(self, context, value):
        if isinstance(value, six.string_types):
            value = [value]
        portal_types = self.get_allowed_types()
        return u"\n".join(
            self.resolver.get_name(uid, portal_types)
            for uid in filter(None, value or []))

    def to_uids(self, cell):
        names = [to_text(cell)]
        if self.is_multi_valued():
            names = to_lines(cell)
        portal_types = self.get_allowed_types()
        return [self.resolver.resolve(name, portal_types) for name in names]


@adapter(IATReferenceField, IReferenceResolver)
class ATReferenceConverter(ReferenceConverter):

    def is_multi_valued(self):
        return bool(self.field.multiValued)

    def to_value(self, context, cell):
        uids = self.to_uids(cell)
        return uids if self.is_multi_valued() else uids[0]


@adapter(IUIDReferenceField, IReferenceResolver)
class DXReferenceConverter(ReferenceConverter):

    def is_multi_valued(self):
        return bool(self.field.multi_valued)

    def to_value(self, context, cell):
        return self.to_uids(cell)


@adapter(IDatetimeField, IReferenceResolver)
class DXDatetimeConverter(FieldConverter):

    def to_cell(self, context, value):
        value = dtime.to_dt(value) if value else None
        return format_datetime(value) if value else u""

    def to_value(self, context, cell):
        return to_datetime(cell)


@adapter(atfield.IDateTimeField, IReferenceResolver)
class ATDateTimeConverter(DXDatetimeConverter):

    def to_value(self, context, cell):
        return DateTime(to_datetime(cell).strftime("%Y/%m/%d %H:%M:%S"))


@adapter(IDurationField, IReferenceResolver)
class DXDurationConverter(FieldConverter):

    def to_cell(self, context, value):
        return format_seconds(int((value or timedelta()).total_seconds()))

    def to_value(self, context, cell):
        return timedelta(seconds=to_seconds(cell))


@adapter(ATDurationField, IReferenceResolver)
class ATDurationConverter(FieldConverter):
    """Archetypes duration fields store a record of days, hours and minutes
    """
    subfields = (("days", "d"), ("hours", "h"), ("minutes", "m"))

    def to_cell(self, context, value):
        value = value or {}
        return format_seconds(sum(
            api.to_int(value.get(name), 0) * DURATION_SECONDS[unit]
            for name, unit in self.subfields))

    def to_value(self, context, cell):
        amounts = dict(split_seconds(to_seconds(cell)))
        return dict((name, amounts[unit]) for name, unit in self.subfields)
