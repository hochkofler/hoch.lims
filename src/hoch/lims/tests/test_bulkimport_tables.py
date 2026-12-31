# -*- coding: utf-8 -*-

import six
import transaction
import unittest2 as unittest
from bika.lims import api
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportTable
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportType
from hoch.lims.exportimport.bulkimport.links import Column
from hoch.lims.exportimport.bulkimport.links import Link
from hoch.lims.exportimport.bulkimport.links import RecordField
from hoch.lims.exportimport.bulkimport.links import Value
from hoch.lims.exportimport.bulkimport.references import ReferenceResolver
from hoch.lims.exportimport.bulkimport.tables import BulkImportTable
from hoch.lims.exportimport.bulkimport.types import AnalysisServices
from hoch.lims.exportimport.bulkimport.types import BulkImportType
from hoch.lims.exportimport.bulkimport.workbook import create_table_template
from hoch.lims.exportimport.bulkimport.workbook import read_workbook
from hoch.lims.tests.test_bulkimport import BulkImportTestCase
from openpyxl import load_workbook
from Products.CMFPlone.interfaces import IPloneSiteRoot
from senaite.core.api.snapshot import get_snapshot_count
from zope.component import getGlobalSiteManager


class Interims(BulkImportTable):
    """Dexterity table without links
    """
    portal_type = "Calculation"
    field_name = "interim_fields"
    key_columns = ("keyword", )


class Conditions(BulkImportTable):
    """Archetypes table with checkboxes and options
    """
    portal_type = "AnalysisService"
    field_name = "Conditions"
    key_columns = ("title", )


class ProfileServices(BulkImportTable):
    """Dexterity table whose lines are identified by a link
    """
    portal_type = "AnalysisProfile"
    field_name = "services"
    key_columns = ("uid", )
    links = (Link("uid", ["AnalysisService"]), )


class SpecRanges(BulkImportTable):
    """Archetypes table with a link that stores the code of the record
    """
    portal_type = "AnalysisSpec"
    field_name = "ResultsRange"
    key_columns = ("keyword", )
    defaults = {"min_operator": "geq", "max_operator": "leq"}
    links = (Link("keyword", ["AnalysisService"], value="Keyword",
                  fill={"rangecomment": "description"}), )


class Specs(BulkImportType):
    portal_type = "AnalysisSpec"

    def get_container(self):
        return api.get_setup().bika_analysisspecs


class LinkedServices(AnalysisServices):
    """Records with a conditional link and a column that is not stored
    """
    links = (
        Link("template", ["AnalysisService"], title=u"Copy from",
             conditions={"Accredited": Value(True)},
             fill={"Unit": "Unit", "Category": "Category",
                   "description": lambda obj: u"Like " + api.safe_unicode(
                       obj.Title())}),
        Link("Method", ["Method"],
             conditions={"title": Column("ProtocolID")}),
    )


class BulkImportTablesTestCase(BulkImportTestCase):

    def setUp(self):
        super(BulkImportTablesTestCase, self).setUp()
        self.register(IBulkImportTable, "Calculation.interims", Interims)
        self.register(IBulkImportTable, "Service conditions", Conditions)
        self.register(IBulkImportTable, "Profile services", ProfileServices)
        self.register(IBulkImportTable, "Specification ranges", SpecRanges)
        setup = api.get_senaite_setup()
        self.ph = self.get("AnalysisService", "pH")
        self.calculation = api.create(
            setup.calculations, "Calculation", title=u"Cálculo",
            interim_fields=[
                self.interim(keyword=u"W1", title=u"Año", unit=u"mg",
                             report=True),
                self.interim(keyword=u"W2", title=u"Blank", value=u"0.5"),
            ])
        self.profile = api.create(
            setup.analysisprofiles, "AnalysisProfile", title="Profile",
            services=[{"uid": self.service.UID(), "hidden": True}])
        self.spec = api.create(
            api.get_setup().bika_analysisspecs, "AnalysisSpec",
            title="Spec", SampleType=self.sampletype, ResultsRange=[
                {"keyword": "VAL", "uid": self.service.UID(),
                 "min": "90", "max": "110"},
            ])
        self.service.setConditions([
            {"title": "Flow", "type": "number", "default": "1.0",
             "required": "on"},
        ])
        transaction.commit()

    def register(self, provided, name, factory):
        """Registers the adapter until the end of the test
        """
        manager = getGlobalSiteManager()
        required = (IPloneSiteRoot, )
        previous = manager.adapters.registered(required, provided, name)
        manager.registerAdapter(factory, required, provided, name)
        if previous is None:
            self.addCleanup(manager.unregisterAdapter,
                            factory, required, provided, name)
        else:
            self.addCleanup(manager.registerAdapter,
                            previous, required, provided, name)

    def interim(self, **values):
        interim = dict.fromkeys(
            ("title", "keyword", "value", "choices", "unit"), u"")
        interim.update(dict.fromkeys(
            ("allow_empty", "report", "hidden", "apply_wide"), False))
        interim["result_type"] = None
        interim.update(values)
        return interim

    def get_template(self, name):
        resolver = ReferenceResolver(self.portal)
        return create_table_template(
            name, resolver.get_table(name), resolver, with_data=True)

    def get_ranges(self):
        # without the values that are added by the getter
        field = self.spec.getField("ResultsRange")
        return field.getStorage(self.spec).get("ResultsRange", self.spec)


class TestBulkImportTables(BulkImportTablesTestCase):

    def test_exported_lines_have_no_changes(self):
        for name, count in (
                ("Calculation.interims", 2), ("Service conditions", 1),
                ("Profile services", 1), ("Specification ranges", 1)):
            report = self.preview(self.get_template(name))
            self.assertActions(report, *["unchanged"] * count)

    def test_template_layout(self):
        data = self.get_template("Profile services")
        rows = load_workbook(six.BytesIO(data)).active.iter_rows(
            values_only=True)
        rows = list(rows)
        self.assertEqual(("record", "uid", "hidden"), rows[0])
        self.assertEqual(("Profile", "VAL", True), rows[3])

    def test_dexterity_lines(self):
        count = get_snapshot_count(self.calculation)
        report = self.apply(self.make(
            "Calculation.interims",
            {"record": u"Cálculo", "keyword": "W1", "title": u"Tamaño (1)",
             "report": False},
            {"record": u"Cálculo", "keyword": "W3", "title": u"Ñandú",
             "value": 0.00001, "hidden": True}))
        self.assertActions(report, "update", "create")
        self.assertEqual([
            ("title", u"Año", u"Tamaño (1)"),
            ("report", u"True", u"False"),
        ], report.rows[0].changes)
        first, second, third = self.calculation.getInterimFields()
        self.assertEqual(
            (u"Tamaño (1)", u"mg", False),
            (first["title"], first["unit"], first["report"]))
        # lines that are not in the sheet are kept
        self.assertEqual(
            (u"W2", u"0.5"), (second["keyword"], second["value"]))
        self.assertEqual(
            (u"W3", u"Ñandú", u"0.00001", True),
            tuple(third[key] for key in (
                "keyword", "title", "value", "hidden")))
        # all the lines of a record are a single modification
        self.assertEqual(count + 1, get_snapshot_count(self.calculation))

    def test_stored_values_with_other_types(self):
        # the edit form accepts them as well
        self.calculation.setInterimFields([
            self.interim(keyword=u"W1", title=u"Factor", value=1),
            self.interim(keyword=u"W2", title=u"Blank", report=None)])
        report = self.apply(self.make("Calculation.interims", {
            "record": u"Cálculo", "keyword": "W2", "unit": "mg"}))
        self.assertActions(report, "update")
        self.assertEqual(1, self.calculation.getInterimFields()[0]["value"])

    def test_errors_tell_the_column(self):
        self.calculation.setInterimFields([
            self.interim(keyword=u"W1", title=u"Old", result_type=u"nope"),
            self.interim(keyword=u"W2", title=u"Blank")])
        self.assertError(self.apply(self.make("Calculation.interims", {
            "record": u"Cálculo", "keyword": "W2", "unit": "mg"})),
            "result_type: ")

    def test_archetypes_lines(self):
        report = self.apply(self.make(
            "Service conditions",
            {"record": "VAL", "title": "Flow", "default": 1.5,
             "required": False},
            {"record": "VAL", "title": u"Tamaño (2)", "type": "select",
             "choices": u"Año|Día", "report": True}))
        self.assertActions(report, "update", "create")
        flow, size = self.service.getConditions()
        self.assertEqual(
            ("number", "1.5"), (flow["type"], flow["default"]))
        self.assertFalse(flow["required"])
        self.assertEqual("Tamaño (2)", size["title"])
        self.assertEqual("on", size["report"])

    def test_validators_of_the_whole_table(self):
        report = self.apply(self.make("Service conditions", {
            "record": "VAL", "title": "Column", "type": "select"}))
        self.assertError(report, "Choices")
        self.assertEqual(1, len(self.service.getConditions()))
        # the validators leave no traces in the request
        self.assertNotIn("Conditions", self.request.form)
        report = self.apply(self.make("Service conditions", {
            "record": "VAL", "title": "Column", "type": "select",
            "choices": "C8|C18"}))
        self.assertActions(report, "create")

    def test_lines_identified_by_a_link(self):
        # by title and by code
        report = self.apply(self.make(
            "Profile services",
            {"record": "Profile", "uid": u"Valoración", "hidden": False},
            {"record": "Profile", "uid": "PH"}))
        self.assertActions(report, "update", "create")
        self.assertEqual([
            {"uid": self.service.UID(), "hidden": False},
            {"uid": self.ph.UID(), "hidden": False},
        ], self.profile.getRawServices())

    def test_links_fill_other_columns(self):
        self.ph.setDescription("Like a pH")
        report = self.apply(self.make(
            "Specification ranges",
            {"record": "Spec", "keyword": u"Valoración", "max": 105.5},
            {"record": "Spec", "keyword": "PH", "min": 6, "max": 8}))
        self.assertActions(report, "update", "create")
        val, ph = self.get_ranges()
        self.assertEqual(
            ("90", "105.5"), (str(val["min"]), str(val["max"])))
        # values calculated by the getter are not stored
        self.assertNotIn("warn_min", val)
        self.assertNotIn("rangecomment", val)
        self.assertEqual(
            ("PH", "geq", "Like a pH"),
            (ph["keyword"], ph["min_operator"], ph["rangecomment"]))
        self.assertEqual(self.ph.UID(), ph["uid"])

    def test_lines_of_new_records(self):
        self.register(IBulkImportType, "AnalysisSpec", Specs)
        # the order of the sheets does not matter
        report = self.apply(self.make_workbook(
            ("Specification ranges", [
                {"record": "New spec", "keyword": "NEW", "min": 1,
                 "max": 2}]),
            ("AnalysisSpec", [
                {"title": "New spec", "SampleType": "CAP"}]),
            ("SampleType", [
                {"title": u"Cápsula", "prefix": "CAP",
                 "min_volume": "5 g", "retention_period": "10d"}]),
            ("AnalysisService", [
                {"title": "New", "Keyword": "NEW",
                 "Category": u"Química"}])))
        self.assertActions(report, "create", "create", "create", "create")
        self.assertEqual(
            ["Specification ranges", "AnalysisSpec", "SampleType",
             "AnalysisService"], [row.sheet for row in report.rows])
        spec = self.get("AnalysisSpec", "New spec")
        self.assertEqual("NEW", spec.getResultsRange()[0]["keyword"])
        self.assertEqual("CAP", spec.getSampleType().getPrefix())

    def test_modes(self):
        new = self.make("Calculation.interims", {
            "record": u"Cálculo", "keyword": "W3", "title": "New"})
        old = self.make("Calculation.interims", {
            "record": u"Cálculo", "keyword": "W1", "title": "New"})
        self.assertError(self.preview(new, mode="update"), "does not exist")
        self.assertError(self.preview(old, mode="create"), "exists already")
        self.assertActions(self.preview(new, mode="create"), "create")
        self.assertActions(self.preview(old, mode="update"), "update")

    def test_lines_are_identified_unambiguously(self):
        record = {"record": u"Cálculo", "keyword": "W1", "title": "New"}
        self.assertError(self.preview(self.make(
            "Calculation.interims", record, record)), "previous row")
        self.calculation.setInterimFields(
            self.calculation.getInterimFields() + [
                self.interim(keyword=u"W1", title=u"Other")])
        self.assertError(self.apply(self.make(
            "Calculation.interims", record)), "more than one line")

    def test_nothing_is_imported_if_there_are_errors(self):
        report = self.apply(self.make(
            "Calculation.interims",
            {"record": u"Cálculo", "keyword": "W1", "title": "New"},
            {"record": u"Cálculo", "keyword": "W2", "hidden": "maybe"}))
        self.assertActions(report, "update", "error")
        self.assertFalse(report.applied)
        interims = self.calculation.getInterimFields()
        self.assertEqual(u"Año", interims[0]["title"])

    def test_missing_values_and_columns(self):
        self.assertError(self.apply(self.make("Calculation.interims", {
            "record": u"Cálculo", "keyword": "W3"})), "'title' is missing")
        self.assertError(self.apply(self.make("Calculation.interims", {
            "record": u"Cálculo", "title": "X"})), "'keyword' is missing")
        self.assertError(self.apply(self.make("Calculation.interims", {
            "record": "Nope", "keyword": "W1"})), "'Nope' does not exist")
        self.assertError(self.apply(self.make("Calculation.interims", {
            "record": u"Cálculo", "keyword": "W1", "nope": 1})), "'nope'")

    def test_preview_keeps_nothing(self):
        report = self.preview(self.make("Profile services", {
            "record": "Profile", "uid": "PH"}))
        self.assertActions(report, "create")
        self.assertEqual(1, len(self.profile.getRawServices()))


class TestBulkImportLinks(BulkImportTablesTestCase):

    def setUp(self):
        super(TestBulkImportLinks, self).setUp()
        self.register(IBulkImportType, "AnalysisService", LinkedServices)
        self.service.setUnit("mg")
        self.service.setAccredited(True)
        transaction.commit()

    def test_column_that_only_fills_the_others(self):
        report = self.apply(self.make("AnalysisService", {
            "Keyword": "NEW", "title": "New", "template": "VAL",
            "Unit": "g"}))
        self.assertActions(report, "create")
        service = self.get("AnalysisService", "New")
        # the values of the sheet have priority
        self.assertEqual("g", service.getUnit())
        self.assertEqual(self.category, service.getCategory())
        self.assertEqual("Like Valoración", service.Description())

    def test_existing_records_are_filled(self):
        report = self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "template": "VAL"}))
        self.assertActions(report, "update")
        self.assertIn(("Unit", u"", u"mg"), report.rows[0].changes)
        self.assertEqual("mg", self.ph.getUnit())

    def test_conditions_are_checked(self):
        self.assertError(self.apply(self.make("AnalysisService", {
            "Keyword": "VAL", "template": "PH"})), "Accredited")

    def test_conditions_link_new_rows(self):
        base = {"title": "New", "Keyword": "NEW", "Category": u"Química"}
        report = self.apply(self.make(
            "AnalysisService", dict(
                base, Methods="HPLC", ProtocolID="HPLC")))
        self.assertActions(report, "create")
        service = self.get("AnalysisService", "New")
        self.assertEqual(self.method, service.getMethod())
        # existing records are only linked explicitly
        report = self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "Methods": "HPLC", "ProtocolID": "HPLC"}))
        self.assertActions(report, "update")
        self.assertIsNone(self.ph.getMethod())

    def test_conditions_with_several_matches(self):
        self.ph.setAccredited(True)
        self.assertError(self.apply(self.make("AnalysisService", {
            "title": "New", "Keyword": "NEW", "Category": u"Química"})),
            "more than one record to link")

    def test_conditions_choose_between_records_with_the_same_name(self):
        # two profiles with the same name for different sample types
        setup = api.get_senaite_setup()
        capsule = api.create(
            setup.sampletypes, "SampleType", title="Capsule", prefix="CAP")
        profiles = [
            api.create(setup.analysisprofiles, "AnalysisProfile",
                       title="Release", sample_types=[sampletype],
                       services=[])
            for sampletype in (capsule, self.sampletype)]
        resolver = ReferenceResolver(self.portal)
        self.assertRaises(
            ValueError, resolver.resolve, u"Release", ["AnalysisProfile"])
        for sampletype, profile in zip(
                (capsule, self.sampletype), profiles):
            conditions = [("sample_types", set([sampletype.UID()]))]
            self.assertEqual(profile.UID(), resolver.resolve(
                u"Release", ["AnalysisProfile"], conditions))

    def test_conditions_with_a_field_of_the_record(self):
        class CategoryConditions(ProfileServices):
            links = (Link("uid", ["AnalysisService"], conditions={
                "Keyword": RecordField("commercial_id")}), )

        self.register(
            IBulkImportTable, "Profile services", CategoryConditions)
        self.profile.commercial_id = u"PH"
        self.assertError(self.preview(self.make("Profile services", {
            "record": "Profile", "uid": "VAL_NONE"})), "does not exist")
        self.profile.commercial_id = u"PH"
        self.assertActions(self.apply(self.make("Profile services", {
            "record": "Profile", "uid": "PH"})), "create")

    def test_unchanged_links_are_not_checked_again(self):
        # the service does not fulfil the condition anymore
        class Accredited(ProfileServices):
            links = (Link("uid", ["AnalysisService"], conditions={
                "Accredited": Value(True)}), )

        self.register(IBulkImportTable, "Profile services", Accredited)
        self.service.setAccredited(False)
        self.assertActions(self.apply(self.make("Profile services", {
            "record": "Profile", "uid": "VAL", "hidden": False})), "update")
        self.assertError(self.apply(self.make("Profile services", {
            "record": "Profile", "uid": "PH"})), "Accredited")


class TestBulkImportTableViews(BulkImportTablesTestCase):

    def test_select_and_download(self):
        browser = self.getBrowser()
        browser.open(self.portal_url + "/bulk_import")
        form = browser.getForm(name="bulkimport_template")
        control = form.getControl(name="portal_type")
        self.assertIn("Profile services", control.options)
        self.assertIn(
            "AnalysisProfile: Profile Analyses", control.displayOptions)
        control.value = ["Profile services"]
        form.submit()
        self.assertIn(
            '"Profile services.xlsx"',
            browser.headers["Content-Disposition"])
        sheet = read_workbook(browser.contents)[0]
        self.assertEqual("Profile services", sheet.name)
        self.assertEqual("VAL", sheet.rows[0].values["uid"])


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(unittest.makeSuite(TestBulkImportTables))
    suite.addTest(unittest.makeSuite(TestBulkImportLinks))
    suite.addTest(unittest.makeSuite(TestBulkImportTableViews))
    return suite
