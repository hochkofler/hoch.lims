# -*- coding: utf-8 -*-

import json
import re
import unicodedata
import zipfile
from collections import OrderedDict
from datetime import datetime
from datetime import timedelta

import six
import transaction
import unittest2 as unittest
from bika.lims import api
from bika.lims.api.security import check_permission
from hoch.lims.exportimport.bulkimport import converters
from hoch.lims.exportimport.bulkimport.importer import BulkImporter
from hoch.lims.exportimport.bulkimport.importer import RowReport
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportType
from hoch.lims.exportimport.bulkimport.references import ReferenceResolver
from hoch.lims.exportimport.bulkimport.types import BulkImportType
from hoch.lims.exportimport.bulkimport.utils import get_message
from hoch.lims.exportimport.bulkimport.utils import get_raw_value
from hoch.lims.exportimport.bulkimport.workbook import create_report
from hoch.lims.exportimport.bulkimport.workbook import create_template
from hoch.lims.exportimport.bulkimport.workbook import escape
from hoch.lims.exportimport.bulkimport.workbook import read_workbook
from hoch.lims.exportimport.bulkimport.workbook import save_workbook
from hoch.lims.exportimport.bulkimport.workbook import Sheet
from hoch.lims.tests.base import SIMPLE_FIXTURE
from hoch.lims.tests.base import SimpleTestCase
from openpyxl import load_workbook
from openpyxl import Workbook
from plone.app.testing import FunctionalTesting
from plone.app.testing import PloneSandboxLayer
from plone.app.testing import setRoles
from plone.app.testing import TEST_USER_ID
from Products.CMFPlone.interfaces import IPloneSiteRoot
from senaite.core import i18n
from senaite.core.api.snapshot import get_snapshot_count
from senaite.core.interfaces import IAjaxEditForm
from zope.component import getAdapter
from zope.component import getGlobalSiteManager
from zope.component import getMultiAdapter


class BulkImportLayer(PloneSandboxLayer):
    """Layer with one record of each type
    """
    defaultBases = (SIMPLE_FIXTURE, )

    def setUpPloneSite(self, portal):
        setRoles(portal, TEST_USER_ID, ["LabManager", "Manager"])
        setup = api.get_senaite_setup()
        bika_setup = api.get_setup()
        category = api.create(
            setup.analysiscategories, "AnalysisCategory", title=u"Química")
        api.create(
            setup.analysiscategories, "AnalysisCategory",
            title="Microbiology")
        api.create(setup.methods, "Method", title="HPLC", MethodID="M-1")
        services = bika_setup.bika_analysisservices
        api.create(
            services, "AnalysisService",
            title=u"Valoración", Keyword="VAL", Category=category,
            Price="10.00", LowerDetectionLimit="0.00001",
            description="=1+1",
            MaxTimeAllowed={"days": "1", "hours": 2, "minutes": 0})
        api.create(
            services, "AnalysisService",
            title="pH", Keyword="PH", Category=category)
        api.create(
            setup.sampletypes, "SampleType",
            title="Tablet", prefix="TAB", min_volume="10 g",
            retention_period=timedelta(days=30))
        api.create(
            bika_setup.bika_instruments, "Instrument",
            title="Nexera", AssetNumber="0012",
            InstrumentType=api.create(
                setup.instrumenttypes, "InstrumentType", title="HPLC"),
            Manufacturer=api.create(
                setup.manufacturers, "Manufacturer", title="Shimadzu"),
            Supplier=api.create(
                setup.suppliers, "Supplier", title="Supplier"))
        authorization = api.create(
            portal.MarketingAuthorizations, "MarketingAuthorization",
            registration_number=u"NN-1", trade_name=u"Brand",
            generic_name=u"Generic", concentrations=u"10 mg",
            issuing_organization=u"AGEMED", dosage_form=u"tablet",
            dosage_unit=u"tablet", registered_presentations=u"Box",
            therapeutic_actions=[u"analgesic", u"antiviral"],
            sale_condition=u"rx", storage_conditions=u"room_temp",
            administration_route=u"oral", shelf_life=24,
            issue_date=datetime(2026, 1, 31),
            expiration_date=datetime(2031, 1, 31))
        api.create(
            portal.PharmaceuticalProducts, "PharmaceuticalProduct",
            code=u"1001", name=u"Brand 10 mg", presentation=u"Box of 10",
            primary_presentation=u"blister",
            dosage_unit_per_primary_presentation=10,
            secundary_presentation=u"case",
            dosage_unit_per_secundary_presentation=1,
            marketingauthorization=authorization)
        # the preview aborts the transaction
        transaction.commit()


BULK_IMPORT_TESTING = FunctionalTesting(
    bases=(BulkImportLayer(), ), name="hoch.lims:BulkImportTesting")


class BulkImportTestCase(SimpleTestCase):
    layer = BULK_IMPORT_TESTING

    def setUp(self):
        super(BulkImportTestCase, self).setUp()
        self.service = self.get("AnalysisService", "Valoración")
        self.category = self.get("AnalysisCategory", "Química")
        self.microbiology = self.get("AnalysisCategory", "Microbiology")
        self.method = self.get("Method", "HPLC")
        self.sampletype = self.get("SampleType", "Tablet")
        self.product = self.get("PharmaceuticalProduct", "1001")
        transaction.commit()

    def get(self, portal_type, title):
        for brain in api.search({"portal_type": portal_type}):
            obj = api.get_object(brain)
            if api.to_utf8(api.get_title(obj)) == title:
                return obj

    def make(self, portal_type, *records):
        """Creates the content of a workbook with a single sheet
        """
        return self.make_workbook((portal_type, records))

    def make_workbook(self, *sheets):
        workbook = Workbook()
        workbook.remove(workbook.active)
        for name, records in sheets:
            worksheet = workbook.create_sheet(name)
            columns = list(OrderedDict.fromkeys(
                name for record in records for name in record))
            worksheet.append(columns)
            worksheet.append([])
            worksheet.append([])
            for index, record in enumerate(records):
                for column, name in enumerate(columns):
                    value = record.get(name)
                    if isinstance(value, six.text_type):
                        # like a spreadsheet application does
                        value = escape(value)
                    cell = worksheet.cell(row=index + 4, column=column + 1)
                    if isinstance(value, six.string_types) and \
                            value.startswith("="):
                        # a text, not a formula
                        cell.set_explicit_value(value)
                        continue
                    cell.value = value
        return save_workbook(workbook)

    def make_file(self, portal_type, columns, cells, strings=()):
        """Creates a workbook with the XML of the cells in the fourth row
        """
        rows = "".join('<row r="{}">{}</row>'.format(number, content)
                       for number, content in (
            (1, "".join('<c t="inlineStr"><is><t>{}</t></is></c>'.format(name)
                        for name in columns)), (4, cells)))
        main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
        workbook = Workbook()
        workbook.active.title = portal_type
        source = zipfile.ZipFile(six.BytesIO(save_workbook(workbook)))
        output = six.BytesIO()
        with zipfile.ZipFile(output, "w") as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    content = (
                        '<worksheet xmlns="{}"><sheetData>{}</sheetData>'
                        '</worksheet>').format(main, rows)
                elif name == "[Content_Types].xml":
                    content = content.replace("</Types>", (
                        '<Override PartName="/xl/sharedStrings.xml" '
                        'ContentType="application/vnd.openxmlformats-'
                        'officedocument.spreadsheetml.sharedStrings+xml"/>'
                        '</Types>'))
                target.writestr(name, content)
            target.writestr(
                "xl/sharedStrings.xml", '<sst xmlns="{}">{}</sst>'.format(
                    main, "".join("<si><t>{}</t></si>".format(text)
                                  for text in strings)))
        return output.getvalue()

    def translate(self):
        """Adds an accent to all the translations until the end of the test
        """
        original = i18n.translate

        def translate(msgid, to_utf8=True, **kw):
            text = u"ñ " + original(msgid, to_utf8=False, **kw)
            return api.to_utf8(text) if to_utf8 else text

        i18n.translate = translate
        self.addCleanup(setattr, i18n, "translate", original)

    def apply(self, data, **kw):
        return BulkImporter(self.portal, **kw).apply(read_workbook(data))

    def preview(self, data, **kw):
        return BulkImporter(self.portal, **kw).preview(read_workbook(data))

    def assertActions(self, report, *actions):
        errors = [error for row in report.rows for error in row.errors]
        self.assertEqual(
            list(actions), [row.action for row in report.rows], errors)

    def assertError(self, report, text):
        errors = [error for row in report.rows for error in row.errors]
        self.assertTrue(any(text in error for error in errors), errors)
        self.assertFalse(report.applied)


class TestBulkImport(BulkImportTestCase):

    def test_update_by_code_changes_only_the_given_fields(self):
        report = self.apply(self.make("AnalysisService", {
            "Keyword": "VAL", "Price": 12.5, "Category": "Microbiology",
            "Accredited": True, "ProtocolID": None}), mode="update")
        self.assertActions(report, "update")
        self.assertTrue(report.applied)
        self.assertEqual([
            ("Accredited", u"False", u"True"),
            ("Category", u"Química", u"Microbiology"),
            ("Price", u"10", u"12.5"),
        ], sorted(report.rows[0].changes))
        self.assertEqual("12.50", self.service.getPrice())
        self.assertEqual(self.microbiology, self.service.getCategory())
        self.assertTrue(self.service.getAccredited())
        self.assertEqual(
            u"Valoración", api.safe_unicode(self.service.Title()))

    def test_update_by_title_can_change_the_code(self):
        report = self.apply(self.make("AnalysisService", {
            "title": u"Valoración", "Keyword": "VAL_2"}),
            mode="update", match_by="title")
        self.assertActions(report, "update")
        self.assertEqual("VAL_2", self.service.getKeyword())
        brains = api.search({
            "portal_type": "AnalysisService", "getKeyword": "VAL_2"})
        self.assertEqual([self.service.UID()], [b.UID for b in brains])

    def test_update_by_uid_can_change_code_and_title(self):
        report = self.apply(self.make("AnalysisService", {
            "uid": self.service.UID(), "Keyword": "NEW", "title": "New"}))
        self.assertActions(report, "update")
        self.assertEqual("NEW", self.service.getKeyword())
        self.assertEqual("New", self.service.Title())

    def test_create(self):
        report = self.apply(self.make("AnalysisService", {
            "Keyword": "DIS", "title": u"Disolución",
            "Category": u"Química", "Methods": "HPLC"}))
        self.assertActions(report, "create")
        services = self.service.aq_parent.objectValues()
        service = [s for s in services if s.getKeyword() == "DIS"][0]
        self.assertEqual(self.category, service.getCategory())
        self.assertEqual([self.method], service.getMethods())
        self.assertTrue(service.getId().startswith("analysisservice-"))

    def test_create_dexterity(self):
        report = self.apply(self.make("SampleType", {
            "title": u"Cápsula", "prefix": "CAP", "min_volume": "5 g",
            "retention_period": "15d"}))
        self.assertActions(report, "create")
        brains = api.search({
            "portal_type": "SampleType", "title": u"Cápsula"})
        self.assertEqual(1, len(brains))
        self.assertEqual(timedelta(days=15),
                         api.get_object(brains[0]).retention_period)

    def test_create_requires_the_mandatory_fields(self):
        self.assertError(self.apply(self.make(
            "SampleType", {"title": "X", "prefix": "X"})), "min_volume")
        self.assertError(self.apply(self.make(
            "AnalysisService", {"title": "X", "Keyword": "X"})), "Category")

    def test_references_to_records_of_the_same_workbook(self):
        values = dict(
            trade_name="New", generic_name="New", concentrations="1 mg",
            issuing_organization="AGEMED", dosage_form="Tablet",
            dosage_unit="tablet", registered_presentations="Box",
            therapeutic_actions="analgesic\nAntifungal", sale_condition="rx",
            storage_conditions="room_temp", administration_route="oral",
            shelf_life=36, issue_date=datetime(2026, 5, 1),
            expiration_date="2031-05-01")
        report = self.apply(self.make_workbook(
            ("MarketingAuthorization",
             [dict(values, registration_number="NN-2")]),
            ("PharmaceuticalProduct", [
                {"code": 1001, "marketingauthorization": "NN-2"},
                {"code": 1002, "name": "New", "presentation": "Box",
                 "marketingauthorization": "NN-2",
                 "primary_presentation": "blister",
                 "secundary_presentation": "case",
                 "dosage_unit_per_primary_presentation": 10,
                 "dosage_unit_per_secundary_presentation": 1}])))
        self.assertActions(report, "create", "update", "create")
        authorization = self.product.getMarketingAuthorization()
        self.assertEqual("NN-2", authorization.getRegistrationNumber())
        self.assertEqual([u"analgesic", u"antifungal"],
                         authorization.therapeutic_actions)
        self.assertEqual("2026-05-01", str(authorization.getIssueDate()))

    def test_preview_keeps_nothing(self):
        data = self.make(
            "AnalysisService", {"Keyword": "VAL", "Price": 99},
            {"Keyword": "NEW", "title": "New", "Category": u"Química"})
        report = self.preview(data)
        self.assertActions(report, "update", "create")
        self.assertFalse(report.applied)
        self.assertEqual("10.00", self.service.getPrice())
        self.assertEqual(2, len(self.service.aq_parent.objectValues()))
        self.assertEqual(2, len(api.search({
            "portal_type": "AnalysisService"})))

    def test_nothing_is_imported_if_there_are_errors(self):
        report = self.apply(self.make(
            "AnalysisService", {"Keyword": "VAL", "Price": 99},
            {"Keyword": "PH", "Price": "expensive"}))
        self.assertActions(report, "update", "error")
        self.assertError(report, "Price: 'expensive' is not a number")
        self.assertEqual("10.00", self.service.getPrice())

    def test_apply_refuses_an_outdated_preview(self):
        data = self.make("AnalysisService", {"Keyword": "VAL", "Price": 99})
        digest = self.preview(data).digest
        self.service.setPrice("50.00")
        transaction.commit()
        importer = BulkImporter(self.portal)
        report = importer.apply(read_workbook(data), digest=digest)
        self.assertTrue(report.outdated)
        self.assertFalse(report.applied)
        self.assertEqual("50.00", self.service.getPrice())
        digest = self.preview(data).digest
        importer = BulkImporter(self.portal)
        report = importer.apply(read_workbook(data), digest=digest)
        self.assertTrue(report.applied)
        self.assertEqual("99.00", self.service.getPrice())

    def test_modes(self):
        existing = self.make("AnalysisService", {"Keyword": "VAL"})
        missing = self.make("AnalysisService", {"Keyword": "NOPE"})
        self.assertError(self.apply(existing, mode="create"), "exists already")
        self.assertError(self.apply(missing, mode="update"), "does not exist")

    def test_columns_are_checked(self):
        def check(record, text):
            data = self.make("AnalysisService", record)
            self.assertError(self.apply(data), text)
        check({"Keyword": "VAL", "Prize": 1}, "'Prize' is not supported")
        check({"Keyword": "VAL", "InterimFields": 1}, "not supported")
        check({"Price": 1}, "'Keyword' is missing")
        check({"Keyword": "VAL", None: 1}, "column without name")

        workbook = Workbook()
        workbook.active.title = "AnalysisService"
        workbook.active.append(["Keyword", "Price", "Price"])
        self.assertError(
            self.apply(save_workbook(workbook)), "'Price' is duplicated")

    def test_unsupported_sheets_are_reported(self):
        report = self.apply(self.make("Calculation", {"title": "X"}))
        self.assertEqual(["Calculation"], report.ignored)
        self.assertEqual([], report.rows)

    def test_records_are_identified_unambiguously(self):
        self.assertError(self.apply(self.make(
            "AnalysisService", {"Keyword": "VAL", "Price": 1},
            {"Keyword": "VAL", "Price": 2})), "in a previous row")
        self.assertError(self.apply(self.make(
            "AnalysisService", {"Keyword": None, "Price": 2})), "is missing")
        self.assertError(self.apply(self.make(
            "AnalysisService", {"uid": "0" * 32, "Price": 2})), "this UID")

        api.copy_object(self.product, code=u"1002")
        transaction.commit()
        report = self.apply(self.make("PharmaceuticalProduct", {
            "name": "Brand 10 mg", "presentation": "X"}), match_by="title")
        self.assertError(report, "more than one record")

    def test_unique_values(self):
        self.assertError(self.apply(self.make("AnalysisService", {
            "uid": self.service.UID(), "Keyword": "PH"})), "another record")
        self.assertError(self.apply(self.make("AnalysisService", {
            "Keyword": "NEW", "title": "pH", "Category": u"Química"})),
            "another record")

    def test_field_validators(self):
        self.assertError(self.apply(self.make("AnalysisService", {
            "uid": self.service.UID(), "Keyword": "not valid"})), "Keyword")
        self.assertError(self.apply(self.make("AnalysisService", {
            "title": "X", "Keyword": "not valid", "Category": u"Química"})),
            "Keyword")
        self.assertError(self.apply(self.make("SampleType", {
            "uid": self.sampletype.UID(), "prefix": "T B"})), "prefix")
        self.assertError(self.apply(self.make("MarketingAuthorization", {
            "registration_number": "NN-1", "shelf_life": 500})), "shelf_life")

    def test_field_validators_with_special_characters(self):
        # the parentheses make the validator to compare the title with the one
        # of each instrument
        instrument = self.get("Instrument", "Nexera")
        api.create(instrument.aq_parent, "Instrument", title=u"Año")
        report = self.apply(self.make("Instrument", {
            "AssetNumber": "0012", "title": u"Tamaño (2) nuevo"}))
        self.assertActions(report, "update")
        self.assertEqual(
            u"Tamaño (2) nuevo", api.safe_unicode(instrument.Title()))

    def test_values_are_validated_together(self):
        # each limit is only valid together with the others
        limits = ("LowerDetectionLimit", "LowerLimitOfQuantification",
                  "UpperLimitOfQuantification", "UpperDetectionLimit")

        def apply_limits(*values, **record):
            record.update(dict(zip(limits, values)))
            return self.apply(self.make("AnalysisService", record))

        report = apply_limits(1, 2, 10, 20, Keyword="NEW", title="New",
                              Category=u"Química")
        self.assertActions(report, "create")
        service = self.get("AnalysisService", "New")
        # all of them are above or below the stored ones
        for values in ((30, 40, 50, 60), (0.1, 0.2, 0.3, 0.4)):
            report = apply_limits(*values, Keyword="NEW")
            self.assertActions(report, "update")
            self.assertEqual(list(values), [
                float(service.getField(name).get(service))
                for name in limits])

    def test_values_are_validated_with_the_stored_ones(self):
        self.assertActions(self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "LowerDetectionLimit": 1,
            "LowerLimitOfQuantification": 2})), "update")
        # the validator belongs to the field that does not change
        report = self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "LowerLimitOfQuantification": 0.5}))
        self.assertError(report, "LowerDetectionLimit: ")
        report = self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "LowerDetectionLimit": 3}))
        self.assertError(report, "LowerDetectionLimit: ")

    def test_limits_are_numbers(self):
        for name in ("LowerDetectionLimit", "LowerLimitOfQuantification",
                     "UpperLimitOfQuantification", "UpperDetectionLimit"):
            self.assertError(self.apply(self.make("AnalysisService", {
                "Keyword": "PH", name: u"Ñ < 5"})),
                u"{}: 'Ñ < 5' is not a number".format(name))
        self.assertActions(self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "LowerDetectionLimit": "0.0010",
            "LowerLimitOfQuantification": "0.0100"})), "update")
        service = self.get("AnalysisService", "pH")
        field = service.getField("LowerDetectionLimit")
        self.assertEqual("0.0010", field.get(service))

    def test_values_the_validators_read_from_the_form(self):
        row = {"Keyword": "PH", "DefaultResult": "abc"}
        self.assertError(self.apply(
            self.make("AnalysisService", row)), "DefaultResult: ")
        self.assertActions(self.apply(self.make("AnalysisService", dict(
            row, ResultType="string"))), "update")
        # the default result does not fit to the new type
        self.assertError(self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "ResultType": "numeric"})), "DefaultResult: ")
        self.assertNotIn("DefaultResult", self.request.form)

    def test_errors_of_other_fields_do_not_prevent_the_update(self):
        ph = self.get("AnalysisService", "pH")
        ph.getField("LowerDetectionLimit").set(ph, "5")
        ph.getField("LowerLimitOfQuantification").set(ph, "1")
        transaction.commit()
        self.assertActions(self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "Price": 3})), "update")
        # the error is reported as long as one of its fields changes, no
        # matter which one of them has the validator
        for name, value in (("LowerDetectionLimit", 4),
                            ("LowerLimitOfQuantification", 3),
                            ("LowerLimitOfQuantification", 0.1)):
            self.assertError(self.apply(self.make("AnalysisService", {
                "Keyword": "PH", name: value})), "LowerDetectionLimit: ")
        self.assertActions(self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "LowerLimitOfQuantification": 6})), "update")

    def register_type(self, name, container):
        class Records(BulkImportType):
            portal_type = name

            def get_container(self):
                return api.get_senaite_setup()[container]

        manager = getGlobalSiteManager()
        required = (IPloneSiteRoot, )
        manager.registerAdapter(Records, required, IBulkImportType, name)
        self.addCleanup(manager.unregisterAdapter,
                        Records, required, IBulkImportType, name)

    def test_former_errors_of_dexterity_types(self):
        self.register_type("SampleContainer", "samplecontainers")
        container = api.create(
            api.get_senaite_setup().samplecontainers, "SampleContainer",
            title="Vial", capacity="10 ml", pre_preserved=False)
        container.pre_preserved = True
        transaction.commit()
        self.assertActions(self.apply(self.make("SampleContainer", {
            "title": "Vial", "description": u"Vacío"})), "update")
        self.assertEqual(
            u"Vacío", api.safe_unicode(container.Description()))
        for title in ("Vial", "New"):
            report = self.apply(self.make("SampleContainer", {
                "title": title, "capacity": "5 ml", "pre_preserved": True,
                "security_seal_intact": False}))
            if title == "Vial":
                # the rule does not depend on the values that change
                self.assertActions(report, "update")
                continue
            self.assertError(report, "preservation")
        # new records are validated as a whole, and the name of the schema
        # means nothing to the user
        importer = BulkImporter(self.portal).get_importer(
            Sheet("SampleContainer", [], []))
        report = RowReport("SampleContainer", 4)
        importer.check_object(container, report)
        self.assertIn("preservation", report.errors[0])
        self.assertNotIn("Schema", report.errors[0])

    def test_invariants_of_dexterity_types(self):
        self.register_type("Label", "labels")
        report = self.apply(self.make(
            "Label", {"title": u"Ñandú"}, {"title": u"Día"}))
        self.assertActions(report, "create", "create")
        label = self.get("Label", "Día")
        # the type does not declare that the title is unique
        self.assertActions(self.apply(self.make(
            "Label", {"title": "Urgent"})), "create")
        report = self.apply(self.make(
            "Label", {"uid": label.UID(), "title": "Urgent"}))
        self.assertError(report, "unique")
        self.assertEqual(u"Día", api.safe_unicode(label.Title()))

    def test_invalid_references_and_options(self):
        self.assertError(self.apply(self.make("AnalysisService", {
            "Keyword": "VAL", "Category": "Nope"})), "'Nope' does not exist")
        self.assertError(self.apply(self.make("AnalysisService", {
            "Keyword": "VAL", "PointOfCapture": "moon"})), "'moon' is not one")
        self.assertError(self.apply(self.make("PharmaceuticalProduct", {
            "code": "1001", "primary_presentation": "x"})), "'x' is not one")

    def test_spreadsheet_errors_are_not_imported(self):
        self.assertError(self.apply(self.make("AnalysisService", {
            "Keyword": "VAL", "description": "#N/A"})), "description: #N/A")

    def test_the_audit_log_is_updated(self):
        for obj, data in (
            (self.service, self.make(
                "AnalysisService", {"Keyword": "VAL", "Price": 1})),
            (self.sampletype, self.make(
                "SampleType", {"prefix": "TAB", "hazardous": "yes"})),
        ):
            count = get_snapshot_count(obj)
            self.assertTrue(self.apply(data).applied)
            self.assertEqual(count + 1, get_snapshot_count(obj))
            self.apply(data)
            self.assertEqual(count + 1, get_snapshot_count(obj))


# Texts of several scripts and symbols, together with characters that have a
# meaning in HTML, in formulas, in spreadsheets or in the queries of a catalog
SPECIAL_TEXTS = (
    u"ÁÉÍÓÚÜÑ áéíóúüñ ¿¡ºª",
    u"µg/mL ± 0,5 °C ≤ ≥ ≠ × ÷ √ ∞ ‰ € ½ m² H₂O",
    u"αβγδ Ω Σ – — … “comillas” «latinas» ‘simples’",
    u"5 < 10 & 10 > 5 &amp; <b>x \"doble\" 'simple' \\ / | ; : # % $ @",
    u"=1+1", u"+1", u"-1", u"@x", u"'1", u"_x0041_ {0} %s ${name} [VAL]",
    u"(a) and not (b) or * ? ~ ^ ` { } [ ]",
    u"Привет Ελληνικά 日本語 한국어 العربية עברית हिन्दी ไทย",
    u"😀 🧪 𝛼 👩‍🔬",
    u"n\u0303 e\u0301 a\u00a0b\u200bc\u2009d",
)


class TestBulkImportCharacters(BulkImportTestCase):
    """Any character that can be written in a spreadsheet can be imported
    """

    def get_text_fields(self, portal_type):
        """Returns the names of the fields that accept any text
        """
        resolver = ReferenceResolver(self.portal)
        import_type = resolver.get_import_type(portal_type)
        names = []
        for name, converter in import_type.get_converters(resolver).items():
            field = converter.field
            is_text = isinstance(converter, (
                converters.ATStringConverter, converters.ATTextConverter,
                converters.DXTextLineConverter, converters.DXTextConverter))
            if not is_text or isinstance(
                    converter, converters.ATLinesConverter):
                continue
            if getattr(field, "vocabulary", None) or name in (
                    # restricted by SENAITE to some characters
                    "Keyword", "prefix",
                    # numbers and other formats
                    "LowerDetectionLimit", "LowerLimitOfQuantification",
                    "UpperLimitOfQuantification", "UpperDetectionLimit",
                    "DefaultResult", "min_volume"):
                continue
            names.append(name)
        return names

    def check_texts(self, portal_type, record, obj):
        names = self.get_text_fields(portal_type)
        self.assertGreater(len(names), 1, names)
        fields = api.get_fields(obj)
        resolver = ReferenceResolver(self.portal)
        for text in SPECIAL_TEXTS:
            values = dict((name, text) for name in names
                          if name not in record)
            data = self.make(portal_type, dict(values, **record))
            report = self.apply(data)
            self.assertActions(report, "update")
            for name in values:
                stored = get_raw_value(obj, fields[name])
                self.assertEqual(
                    text, api.safe_unicode(stored), (name, text, stored))
            # neither the same file nor the exported one have changes
            self.assertActions(self.preview(data), "unchanged")
            template = create_template(
                resolver.get_import_type(portal_type), resolver, True)
            report = self.preview(template)
            self.assertEqual(
                set(["unchanged"]), set(row.action for row in report.rows),
                [(row.changes, row.errors) for row in report.rows])

    def test_services(self):
        self.check_texts("AnalysisService", {"Keyword": "VAL"}, self.service)

    def test_instruments(self):
        self.check_texts("Instrument", {"AssetNumber": "0012"},
                         self.get("Instrument", "Nexera"))

    def test_sample_types(self):
        self.check_texts("SampleType", {"prefix": "TAB"}, self.sampletype)

    def test_products(self):
        self.check_texts(
            "PharmaceuticalProduct", {"code": "1001"}, self.product)

    def test_authorizations(self):
        self.check_texts(
            "MarketingAuthorization", {"registration_number": "NN-1"},
            self.product.getMarketingAuthorization())

    def test_new_records_and_references(self):
        # the names are also used to find the records
        for index, text in enumerate(SPECIAL_TEXTS):
            keyword = "NEW_{}".format(index)
            report = self.apply(self.make_workbook(
                ("SampleType", [{
                    "title": text, "prefix": "P{}".format(index),
                    "min_volume": "1 g", "retention_period": "1d"}]),
                ("Instrument", [{
                    "title": text, "AssetNumber": text,
                    "InstrumentType": "HPLC", "Manufacturer": "Shimadzu",
                    "Supplier": "Supplier"}]),
                ("AnalysisService", [{
                    "title": text, "Keyword": keyword,
                    "Category": u"Química", "Instruments": text}])))
            self.assertActions(report, "create", "create", "create")
            service, = [
                obj for obj in self.service.aq_parent.objectValues()
                if obj.getKeyword() == keyword]
            self.assertEqual(text, api.safe_unicode(service.Title()))
            self.assertEqual([text], [
                api.safe_unicode(obj.Title())
                for obj in service.getInstruments()])
            # and to identify the row
            report = self.apply(self.make("AnalysisService", {
                "title": text, "Price": 5}), match_by="title")
            self.assertActions(report, "update")

    def test_same_text_written_in_another_way(self):
        # an accented letter as a letter followed by the accent
        name = unicodedata.normalize("NFD", u"Valoración")
        self.assertNotEqual(u"Valoración", name)
        report = self.apply(self.make("AnalysisService", {
            "title": name, "Category": unicodedata.normalize(
                "NFD", u"Química"), "Price": 5}), match_by="title")
        self.assertActions(report, "update")
        self.assertIn(("Price", u"10", u"5"), report.rows[0].changes)

    def test_names_written_in_another_way_do_not_change(self):
        name = unicodedata.normalize("NFD", u"Valoración")
        report = self.apply(self.make("AnalysisService", {
            "title": name, "Price": 5}), match_by="title")
        self.assertActions(report, "update")
        self.assertEqual([("Price", u"10", u"5")], report.rows[0].changes)
        self.assertEqual(
            u"Valoración", api.safe_unicode(self.service.Title()))
        # it is a change if the record is identified by its UID
        report = self.apply(self.make("AnalysisService", {
            "uid": self.service.UID(), "title": name}))
        self.assertActions(report, "update")

    def test_options_written_in_another_way(self):
        options = [(u"soft", u"Cápsula blanda"), (u"jabón", u"Jabón")]
        for text, value in ((u"Cápsula blanda", u"soft"),
                            (u"CÁPSULA BLANDA", u"soft"),
                            (u"jabón", u"jabón"), (u"JABÓN", u"jabón")):
            for form in ("NFC", "NFD"):
                self.assertEqual(value, converters.find_option(
                    options, unicodedata.normalize(form, text)))

    def test_escaped_characters(self):
        # the way spreadsheet applications write some characters
        texts = (
            ("A_x000D_\nB", u"A\nB"), ("a_x000B_b", u"ab"),
            ("_x005F_x0041_ x005F_", u"_x0041_ x005F_"),
            ("_x0041_", u"A"), ("x_x00d1_", u"xÑ"),
            ("_x1_ _xyzwv_", u"_x1_ _xyzwv_"))
        formula = '<c r="B4" t="str"><f>A1</f><v>{}</v></c>'
        for text, expected in texts:
            for cell in ('<c r="B4" t="s"><v>0</v></c>',
                         '<c r="B4" t="inlineStr"><is><t>{}</t></is></c>',
                         formula):
                data = self.make_file(
                    "AnalysisService", ("Keyword", "description"),
                    '<c r="A4" t="inlineStr"><is><t>VAL</t></is></c>' +
                    cell.format(text), strings=[text])
                values = read_workbook(data)[0].rows[0].values
                self.assertEqual(
                    expected, converters.to_text(values["description"]))
        # the exported texts are the same for any application
        text = u"_x0041_ _x005F_ x005F_ _x000D_"
        self.service.setDescription(text)
        transaction.commit()
        resolver = ReferenceResolver(self.portal)
        data = create_template(
            resolver.get_import_type("AnalysisService"), resolver, True)
        archive = zipfile.ZipFile(six.BytesIO(data))
        self.assertIn(
            "_x005F_x0041_ _x005F_x005F_ x005F_ _x005F_x000D_",
            archive.read("xl/worksheets/sheet1.xml"))
        self.assertActions(self.preview(data), "unchanged", "unchanged")

    def test_errors_of_code_that_does_not_support_them(self):
        for func in (lambda: u"ñ".encode("ascii"),
                     lambda: "\xb5".decode("utf-8")):
            with self.assertRaises(UnicodeError) as context:
                func()
            self.assertIn("not supported", get_message(context.exception))
        self.assertEqual(u"ñ 1", get_message(ValueError("ñ", 1)))

    def test_line_breaks(self):
        instrument = self.get("Instrument", "Nexera")
        self.assertError(self.apply(self.make("Instrument", {
            "AssetNumber": "0012", "title": u"Año\nDía"})),
            "title: The value cannot contain line breaks")
        self.assertActions(self.apply(self.make("Instrument", {
            "AssetNumber": "0012", "description": u"Año\nDía"})), "update")
        self.assertEqual("Año\nDía", instrument.Description())

    def test_texts_that_look_like_a_file(self):
        # the content type is guessed from the text, that has to be encoded
        report = self.apply(self.make("AnalysisService", {
            "Keyword": "VAL", "Remarks": u"%PDF-1.4 ñ"}))
        self.assertActions(report, "update")

    def test_messages_with_accents(self):
        self.translate()
        workbook = Workbook()
        workbook.active.title = "AnalysisService"
        for row in (["Keyword", "Price", "Unit"], [], [], ["VAL", 5, "=A1"]):
            workbook.active.append(row)
        self.assertError(
            self.apply(save_workbook(workbook)), u"Unit: ñ The formula")
        report = self.apply(self.make(
            "AnalysisService", {"Keyword": "VAL", "Price": u"Ñ"},
            {"Keyword": "VAL", "Category": u"Ñ"},
            {"Keyword": "PH", "LowerDetectionLimit": 5,
             "LowerLimitOfQuantification": 1}))
        self.assertActions(report, "error", "error", "error")
        for row in report.rows:
            self.assertIn(u"ñ ", row.errors[0])
        load_workbook(six.BytesIO(create_report(report)))
        self.assertError(self.apply(self.make("MarketingAuthorization", {
            "registration_number": "NN-1", "shelf_life": 500})), u"ñ ")

    def test_characters_that_are_not_text(self):
        # spreadsheets cannot contain them, but the records might
        self.service.setCommercialID("a\x0bb\x01c")
        transaction.commit()
        resolver = ReferenceResolver(self.portal)
        report = self.preview(create_template(
            resolver.get_import_type("AnalysisService"), resolver, True))
        self.assertActions(report, "unchanged", "unchanged")

    def test_texts_that_do_not_fit_into_a_cell(self):
        self.service.setDescription(u"Ñ" * 40000)
        transaction.commit()
        resolver = ReferenceResolver(self.portal)
        report = self.apply(create_template(
            resolver.get_import_type("AnalysisService"), resolver, True))
        self.assertActions(report, "unchanged", "unchanged")
        self.assertEqual(
            40000, len(api.safe_unicode(self.service.Description())))

    def test_restricted_characters_have_a_message(self):
        self.assertError(self.apply(self.make("AnalysisService", {
            "title": u"Año", "Keyword": u"AÑO", "Category": u"Química"})),
            "invalid characters")
        self.assertError(self.apply(self.make("SampleType", {
            "title": u"Año", "prefix": u"AÑO", "min_volume": "1 g",
            "retention_period": "1d"})), "ASCII")

    def test_markup_is_kept_or_refused(self):
        # SENAITE does not accept closing tags in some of the fields
        for name, value in (
                ("title", u"<b>ñ</b>"), ("Unit", u"m<sup>2</sup>")):
            report = self.apply(self.make(
                "AnalysisService", {"Keyword": "PH", name: value}))
            self.assertActions(report, "update")
            self.assertEqual([(name, value)], [
                (name, new) for name, old, new in report.rows[0].changes])
        self.assertError(self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "description": u"<b>ñ</b>"})), "description: ")

    def test_formulas_without_a_value(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "AnalysisService"
        for row in (["Keyword", "Price", "Unit"], [], [],
                    ["VAL", 5, '=CONCATENATE("m","g")']):
            worksheet.append(row)
        report = self.apply(save_workbook(workbook))
        self.assertError(report, "Unit: The formula has no value")
        self.assertEqual("10.00", self.service.getPrice())

    def test_formulas_with_an_empty_text(self):
        # saved by a spreadsheet application
        name = '<c r="A4" t="inlineStr"><is><t>VAL</t></is></c>'
        for cell in ('<c r="B4" t="str"><f>IF(A4="","x","")</f><v></v></c>',
                     '<c r="B4" t="str"><f>IF(A4="","x","")</f><v/></c>',
                     '<c r="B4" t="str"><f>IF(A4="","x","")</f></c>'):
            report = self.apply(self.make_file(
                "AnalysisService", ("Keyword", "Unit"), name + cell))
            self.assertActions(report, "unchanged")
            # formulas filled down below the records
            report = self.apply(self.make_file(
                "AnalysisService", ("Keyword", "Unit"), cell))
            self.assertActions(report)
        # an application would have written the value of the formula
        for cell in ('<c r="B4"><f>A4</f><v></v></c>',
                     '<c r="B4"><f>A4</f></c>'):
            self.assertError(self.apply(self.make_file(
                "AnalysisService", ("Keyword", "Unit"), name + cell)),
                "Unit: The formula has no value")

    def test_errors_and_report(self):
        for text in SPECIAL_TEXTS:
            report = self.preview(self.make(
                "AnalysisService", {"Keyword": "VAL", "Category": text},
                {"Keyword": text, "Price": text}))
            self.assertActions(report, "error", "error")
            self.assertError(report, text)
            load_workbook(six.BytesIO(create_report(report)))
            self.assertTrue(report.digest)

    def test_long_texts_are_cut_off_in_the_report(self):
        for text in (u"é" * 32760, u"😀" * 20000, u"_x0041_" * 4000):
            report = self.preview(self.make(
                "AnalysisService", {"Keyword": "VAL", "Price": text}))
            self.assertActions(report, "error")
            sheet = load_workbook(six.BytesIO(create_report(report))).active
            error = sheet["H2"].value
            self.assertIn(u"Price: '" + text[0], error)
            self.assertEqual(u"\u2026", error[-1])

    def test_texts_with_emojis_that_do_not_fit_into_a_cell(self):
        # spreadsheet applications count them twice
        self.service.setDescription(u"😀" * 20000)
        transaction.commit()
        resolver = ReferenceResolver(self.portal)
        data = create_template(
            resolver.get_import_type("AnalysisService"), resolver, True)
        rows = read_workbook(data)[0].rows
        self.assertNotIn("description", [
            row.values for row in rows
            if row.values["Keyword"] == "VAL"][0])


class TestBulkImportWorkbook(BulkImportTestCase):

    def get_template(self, portal_type, with_data=True):
        import_type = getAdapter(
            self.portal, IBulkImportType, name=portal_type)
        resolver = ReferenceResolver(self.portal)
        return create_template(import_type, resolver, with_data)

    def test_exported_records_have_no_changes(self):
        for portal_type, count in (
            ("AnalysisService", 2),
            ("Instrument", 1),
            ("MarketingAuthorization", 1),
            ("PharmaceuticalProduct", 1),
            ("SampleType", 1),
        ):
            report = self.preview(self.get_template(portal_type))
            self.assertActions(report, *["unchanged"] * count)

    def test_template_layout(self):
        data = self.get_template("AnalysisService", with_data=False)
        worksheet = load_workbook(six.BytesIO(data))["AnalysisService"]
        columns = [cell.value for cell in worksheet[1]]
        self.assertEqual(3, worksheet.max_row)
        self.assertEqual("uid", columns[0])
        for name in ("title", "description", "Keyword", "Category", "Price"):
            self.assertIn(name, columns)
        for name in ("id", "InterimFields", "creation_date", "effectiveDate"):
            self.assertNotIn(name, columns)

    def test_texts_and_codes_are_exported_as_text(self):
        data = self.get_template("AnalysisService")
        worksheet = load_workbook(six.BytesIO(data))["AnalysisService"]
        cells = [cell for cell in worksheet[4] if cell.value == "=1+1"]
        self.assertEqual(["s"], [cell.data_type for cell in cells])

        data = self.get_template("Instrument")
        worksheet = load_workbook(six.BytesIO(data))["Instrument"]
        self.assertIn("0012", [cell.value for cell in worksheet[4]])

    def test_report(self):
        report = self.preview(self.make("AnalysisService", {
            "Keyword": "VAL", "Price": 1}))
        worksheet = load_workbook(six.BytesIO(create_report(report))).active
        self.assertEqual(
            ["AnalysisService", 4, "VAL", "update", "Price", "10", "1",
             None], [cell.value or None for cell in worksheet[2]])


class TestBulkImportViews(BulkImportTestCase):

    def submit(self, browser, data, **fields):
        """Submits the form like the browser does with JavaScript
        """
        browser.open(self.portal_url + "/bulk_import")
        # the script gets the URL from the body tag
        view_url = re.search('data-view-url="([^"]+)"', browser.contents)
        view_url = view_url.group(1)
        form = browser.getForm(name="bulkimport")
        token = form.getControl(name="_authenticator").value
        fields.update({
            "_authenticator": token, "form_adapter_name": "bulk_import_form"})
        boundary = "----bulkimport"
        body = "".join(
            '--{}\r\nContent-Disposition: form-data; name="{}"\r\n\r\n{}\r\n'
            .format(boundary, name, value) for name, value in fields.items())
        body += (
            '--{}\r\nContent-Disposition: form-data; name="file"; '
            'filename="data.xlsx"\r\n'
            'Content-Type: application/octet-stream\r\n\r\n'
        ).format(boundary) + data + "\r\n--{}--\r\n".format(boundary)
        browser.post(view_url + "/ajax_form/submit", body,
                     "multipart/form-data; boundary=" + boundary)
        return json.loads(browser.contents)

    def test_preview_and_apply(self):
        browser = self.getBrowser()
        data = self.make("AnalysisService", {"Keyword": "VAL", "Price": 77})
        fields = {"mode": "update", "match_by": "code"}

        response = self.submit(browser, data, bulkimport_preview="1", **fields)
        html = response["html"][0]["html"]
        self.assertIn("<ins>77</ins>", html)
        transaction.begin()
        self.assertEqual("10.00", self.service.getPrice())

        digest = html.split('name="bulkimport_digest"')[1]
        digest = digest.split('value="')[1].split('"')[0]
        response = self.submit(
            browser, data, bulkimport_apply="1", bulkimport_digest=digest,
            **fields)
        html = response["html"][0]["html"]
        self.assertIn("alert-success", html)
        self.assertNotIn("bulkimport_apply", html)
        transaction.begin()
        self.assertEqual("77.00", self.service.getPrice())

    def test_apply_needs_a_preview(self):
        data = self.make("AnalysisService", {"Keyword": "VAL", "Price": 77})
        response = self.submit(
            self.getBrowser(), data, bulkimport_apply="1", mode="update",
            match_by="code")
        self.assertIn("alert-warning", response["html"][0]["html"])
        transaction.begin()
        self.assertEqual("10.00", self.service.getPrice())

    def test_file_that_is_not_a_workbook(self):
        response = self.submit(
            self.getBrowser(), "no workbook", mode="update", match_by="code")
        self.assertIn("alert-danger", response["html"][0]["html"])

    def test_download_and_link(self):
        browser = self.getBrowser()
        browser.open(self.portal_url + "/import")
        self.assertIn("/bulk_import", browser.contents)
        browser.open(self.portal_url + "/bulk_import_template"
                     "?portal_type=SampleType&with_data=1")
        self.assertIn(
            "SampleType.xlsx", browser.headers["Content-Disposition"])
        sheets = read_workbook(browser.contents)
        self.assertEqual("TAB", sheets[0].rows[0].values["prefix"])

    def test_only_lab_managers_have_access(self):
        browser = self.getBrowser()
        setRoles(self.portal, TEST_USER_ID, ["Analyst"])
        transaction.commit()
        adapter = getMultiAdapter(
            (self.portal, self.request), IAjaxEditForm,
            name="bulk_import_form")
        self.assertFalse(check_permission(adapter.permission, self.portal))
        for name in ("bulk_import", "bulk_import_template"):
            with self.assertRaises(Exception) as context:
                browser.open("{}/{}".format(self.portal_url, name))
            self.assertIn("Unauthorized", type(context.exception).__name__)


class TestConverters(SimpleTestCase):

    def test_to_text(self):
        for value, text in (
            (None, u""), (1001.0, u"1001"), (0.00001, u"0.00001"),
            (12.5, u"12.5"), (100.0, u"100"), (7, u"7"), (True, u"True"),
            (" a\r\nb ", u"a\nb"), (u"ñ".encode("utf-8"), u"ñ"),
        ):
            self.assertEqual(text, converters.to_text(value))

    def test_numbers(self):
        self.assertEqual(3, converters.to_integer(3.0))
        for value in (3.5, "x", "nan", "inf", u"\u0663", u"\uff15"):
            self.assertRaises(ValueError, converters.to_integer, value)

    def test_durations(self):
        for text, seconds in (
            ("1d 2h 30m", 95400), ("90m", 5400), ("0d", 0), ("5s", 5),
        ):
            self.assertEqual(seconds, converters.to_seconds(text))
        self.assertEqual(u"1h 30m", converters.format_seconds(5400))
        self.assertEqual(u"0d", converters.format_seconds(0))
        for text in ("", "5", "1w", "2h 1d"):
            self.assertRaises(ValueError, converters.to_seconds, text)

    def test_dates(self):
        day = datetime(2026, 1, 31)
        for value in (day, day.date(), "2026-01-31", "2026-01-31 00:00"):
            self.assertEqual(day, converters.to_datetime(value))
        self.assertEqual(u"2026-01-31", converters.format_datetime(day))
        for value in ("31/01/2026", "2026-02-31", 5):
            self.assertRaises(ValueError, converters.to_datetime, value)


def test_suite():
    suite = unittest.TestSuite()
    for case in (TestBulkImport, TestBulkImportCharacters,
                 TestBulkImportWorkbook, TestBulkImportViews,
                 TestConverters):
        suite.addTest(unittest.makeSuite(case))
    return suite
