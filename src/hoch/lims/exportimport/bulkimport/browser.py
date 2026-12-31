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
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportType
from hoch.lims.exportimport.bulkimport.references import ReferenceResolver
from hoch.lims.exportimport.bulkimport.workbook import create_report
from hoch.lims.exportimport.bulkimport.workbook import create_template
from hoch.lims.exportimport.bulkimport.workbook import read_workbook
from hoch.lims.exportimport.bulkimport.workbook import XLSX_MIMETYPE
from plone.app.layout.viewlets import ViewletBase
from Products.Five.browser.pagetemplatefile import ViewPageTemplateFile
from senaite.core.browser.form.adapters import EditFormAdapterBase
from senaite.core.decorators import readonly_transaction
from senaite.core.permissions import ManageBika
from zope.component import getAdapters
from zope.component import queryAdapter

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
        """Returns the supported portal types, sorted by title
        """
        portal_types = api.get_tool("portal_types")
        types = []
        for name, adapter in getAdapters((self.context, ), IBulkImportType):
            title = self.context.translate(
                portal_types.getTypeInfo(name).Title())
            types.append({"name": name, "title": title})
        return sorted(types, key=lambda item: item["title"])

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
    """Download of the spreadsheet for a portal type
    """

    @readonly_transaction
    def __call__(self):
        name = self.request.form.get("portal_type", "")
        import_type = queryAdapter(self.context, IBulkImportType, name=name)
        if import_type is None:
            self.request.response.setStatus(404)
            return ""
        with_data = bool(self.request.form.get("with_data"))
        data = create_template(
            import_type, ReferenceResolver(self.context), with_data)
        response = self.request.response
        response.setHeader("Content-Type", XLSX_MIMETYPE)
        response.setHeader(
            "Content-Disposition",
            "attachment; filename={}.xlsx".format(import_type.portal_type))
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
