# -*- coding: utf-8 -*-

import base64

from bika.lims import api
from bika.lims.browser import BrowserView
from hoch.lims import logger
from hoch.lims import messageFactory as _
from hoch.lims.exportimport.bulkimport import MATCH_CODE
from hoch.lims.exportimport.bulkimport import MATCH_TITLE
from hoch.lims.exportimport.bulkimport import MATCHES
from hoch.lims.exportimport.bulkimport import MODE_CREATE
from hoch.lims.exportimport.bulkimport import MODE_UPDATE
from hoch.lims.exportimport.bulkimport import MODE_UPSERT
from hoch.lims.exportimport.bulkimport import MODES
from hoch.lims.exportimport.bulkimport.importer import BulkImporter
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportTable
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportType
from hoch.lims.exportimport.bulkimport.references import ReferenceResolver
from hoch.lims.exportimport.bulkimport.types import get_type_info
from hoch.lims.exportimport.bulkimport.workbook import create_report
from hoch.lims.exportimport.bulkimport.workbook import create_table_template
from hoch.lims.exportimport.bulkimport.workbook import create_template
from hoch.lims.exportimport.bulkimport.workbook import get_field_title
from hoch.lims.exportimport.bulkimport.workbook import read_workbook
from hoch.lims.exportimport.bulkimport.workbook import XLSX_MIMETYPE
from plone.app.layout.viewlets import ViewletBase
from Products.Five.browser.pagetemplatefile import ViewPageTemplateFile
from senaite.core.browser.form.adapters import EditFormAdapterBase
from senaite.core.decorators import readonly_transaction
from senaite.core.permissions import ManageBika
from six.moves.urllib.parse import quote
from zope.component import getAdapters

# Maximum number of rows displayed on the page. The report that can be
# downloaded contains all of them.
MAX_ROWS = 200


class BulkImportView(BrowserView):
    """Form to create and update records from a spreadsheet
    """
    template = ViewPageTemplateFile("templates/bulkimport.pt")

    def __call__(self):
        self.request.set("disable_border", 1)
        return self.template()

    def get_types(self):
        """Returns the supported portal types and tables, sorted by title
        """
        types = []
        for name, adapter in getAdapters((self.context, ), IBulkImportType):
            types.append({"name": name, "title": self.get_type_title(name)})
        for name, table in getAdapters((self.context, ), IBulkImportTable):
            title = u"{}: {}".format(
                self.get_type_title(table.portal_type),
                get_field_title(table.get_field()))
            types.append({"name": name, "title": title})
        return sorted(types, key=lambda item: item["title"])

    def has_tables(self):
        """Returns whether there are tables that belong to a supported type
        """
        resolver = ReferenceResolver(self.context)
        return any(resolver.get_import_type(table.portal_type)
                   for name, table in getAdapters(
                       (self.context, ), IBulkImportTable))

    def get_type_title(self, portal_type):
        info = get_type_info(self.context, portal_type)
        return api.safe_unicode(self.context.translate(info.Title()))

    def get_modes(self):
        return [
            (MODE_UPDATE, _(u"bulkimport_mode_update", default=u"Update")),
            (MODE_CREATE, _(u"bulkimport_mode_create", default=u"Add")),
            (MODE_UPSERT, _(u"bulkimport_mode_upsert",
                            default=u"Add or update")),
        ]

    def get_matches(self):
        return [
            (MATCH_CODE, _(u"bulkimport_match_code", default=u"Code")),
            (MATCH_TITLE, _(u"bulkimport_match_title", default=u"Title")),
        ]


class BulkImportTemplateView(BrowserView):
    """Download of the spreadsheet for a portal type or a table
    """

    @readonly_transaction
    def __call__(self):
        name = api.safe_unicode(self.request.form.get("portal_type", ""))
        with_data = bool(self.request.form.get("with_data"))
        with_tables = bool(self.request.form.get("with_tables"))
        resolver = ReferenceResolver(self.context)
        import_type = resolver.get_import_type(name)
        table = resolver.get_table(name)
        if import_type is not None:
            data = create_template(
                import_type, resolver, with_data, with_tables)
        elif table is not None:
            data = create_table_template(name, table, resolver, with_data)
        else:
            self.request.response.setStatus(404)
            return ""
        response = self.request.response
        response.setHeader("Content-Type", XLSX_MIMETYPE)
        response.setHeader(
            "Content-Disposition",
            "attachment; filename*=UTF-8''{}.xlsx".format(
                quote(api.to_utf8(name))))
        return data


class BulkImportLinkViewlet(ViewletBase):
    """Link to the bulk import in the import view
    """
    index = ViewPageTemplateFile("templates/link.pt")


class EditForm(EditFormAdapterBase):
    """Edit form adapter for the bulk import
    """
    permission = ManageBika
    template = ViewPageTemplateFile("templates/report.pt")
    max_rows = MAX_ROWS

    def initialized(self, data):
        return self.data

    def modified(self, data):
        return self.data

    def submit(self, data):
        form = self.request.form
        mode = form.get("mode")
        match_by = form.get("match_by")
        upload = form.get("file")
        content = upload.read() if hasattr(upload, "read") else ""
        if mode not in MODES or match_by not in MATCHES or not content:
            return self.fail(_(u"bulkimport_message_no_file",
                               default=u"Please select a file"))
        try:
            sheets = read_workbook(content)
        except Exception as exc:
            # openpyxl has no common base class for its errors
            logger.warning("Bulk import: file not readable: %r", exc)
            return self.fail(_(u"bulkimport_message_not_readable",
                               default=u"The file is not a valid XLSX file"))

        importer = BulkImporter(self.context, mode=mode, match_by=match_by)
        if form.get("bulkimport_apply"):
            report = importer.apply(
                sheets, digest=form.get("bulkimport_digest", ""))
        else:
            report = importer.preview(sheets)

        return self.render(report=report)

    def fail(self, message):
        return self.render(error=message)

    def render(self, **options):
        """Displays the outcome below the form
        """
        self.add_inner_html("#bulkimport-report", self.template(**options))
        return self.data

    def get_report_url(self, report):
        """Returns the report as a data URL, because it is not stored
        """
        return "data:{};base64,{}".format(
            XLSX_MIMETYPE, base64.b64encode(create_report(report)))
