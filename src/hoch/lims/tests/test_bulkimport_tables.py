# -*- coding: utf-8 -*-

import unicodedata
from collections import OrderedDict

import six
import transaction
import unittest2 as unittest
from bika.lims import api
from hoch.lims.exportimport.bulkimport.importer import sort_importers
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportTable
from hoch.lims.exportimport.bulkimport.interfaces import IBulkImportType
from hoch.lims.exportimport.bulkimport.links import Column
from hoch.lims.exportimport.bulkimport.links import LineLink
from hoch.lims.exportimport.bulkimport.links import Link
from hoch.lims.exportimport.bulkimport.links import RecordField
from hoch.lims.exportimport.bulkimport.links import Value
from hoch.lims.exportimport.bulkimport.references import ReferenceResolver
from hoch.lims.exportimport.bulkimport.tables import BulkImportTable
from hoch.lims.exportimport.bulkimport.types import AnalysisServices
from hoch.lims.exportimport.bulkimport.types import BulkImportType
from hoch.lims.exportimport.bulkimport.types import SampleTypes
from hoch.lims.exportimport.bulkimport.workbook import create_table_template
from hoch.lims.exportimport.bulkimport.workbook import create_template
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


class Calculations(BulkImportType):
    """Dexterity type with validators for its edit form
    """
    portal_type = "Calculation"

    def get_container(self):
        return api.get_senaite_setup().calculations


class Imports(BulkImportTable):
    """Another table of the same type
    """
    portal_type = "Calculation"
    field_name = "imports"
    key_columns = ("module", "function")


class ResultOptions(BulkImportTable):
    """Archetypes table that other fields of the record depend on
    """
    portal_type = "AnalysisService"
    field_name = "ResultOptions"
    key_columns = ("ResultValue", )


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


class LinkedRanges(SpecRanges):
    """Table filled from the lines of other records of the same type
    """
    links = (
        Link("keyword", ["AnalysisService"], value="Keyword"),
        LineLink("copy_from", SpecRanges, title=u"Copy from",
                 lines={"keyword": Column("keyword")},
                 conditions={"SampleType": RecordField("SampleType")},
                 fill={"min": "min", "max": "max",
                       "rangecomment": lambda line: u"Like {}".format(
                           line["keyword"])}), )


class ServicesFromInterims(AnalysisServices):
    """Records filled from a line of the table of another type
    """
    links = (
        LineLink("source", Interims,
                 lines={"keyword": Column("ProtocolID")},
                 fill={"Unit": "unit", "ScientificName": "report"}), )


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
            setup.calculations, "Calculation", title=u"Cálculo", formula=u"1",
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

    def test_validators_of_the_edit_form(self):
        self.register(IBulkImportType, "Calculation", Calculations)
        self.register(IBulkImportTable, "Imports", Imports)
        interim = {"record": u"Cálculo", "keyword": "W3", "title": "New"}
        for values, text in (
                ({"title": "Blank"}, "duplicates found"),
                ({"keyword": "PH"}, "duplicate found for a Analysis Service"),
                ({"keyword": u"Ñ *"}, "invalid characters"),
                ({"choices": "nonsense"}, "choices")):
            report = self.apply(self.make(
                "Calculation.interims", dict(interim, **values)))
            self.assertError(report, "interim_fields: ")
            self.assertError(report, text)
        self.assertError(self.apply(self.make("Imports", {
            "record": u"Cálculo", "module": "os", "function": "system"})),
            "imports: ")
        self.assertActions(self.apply(self.make("Imports", {
            "record": u"Cálculo", "module": "math", "function": "trunc"})),
            "create")
        for record in ({"title": u"Cálculo"}, {"title": u"Más"}):
            self.assertError(self.apply(self.make("Calculation", dict(
                record, formula="[NOPE] * 2"))), "NOPE")
        self.assertActions(self.apply(self.make("Calculation", {
            "title": u"Cálculo", "formula": "[W1] * 2"})), "update")
        # the formula needs a line of the other sheet
        formula = {
            "title": u"Más", "formula": "[W9] * 2", "test_result": "0"}
        line = dict(interim, record=u"Más", keyword="W9", title="W9")
        self.assertActions(self.apply(self.make_workbook(
            ("Calculation", [formula]), ("Calculation.interims", [line]))),
            "create", "create")
        transaction.commit()
        report = self.apply(self.make_workbook(
            ("Calculation", [dict(formula, formula="[W8]")]),
            ("Calculation.interims", [dict(line, unit="mg")])))
        self.assertError(report, "W8")

    def test_former_errors_of_the_edit_form(self):
        self.register(IBulkImportType, "Calculation", Calculations)
        self.calculation.setFormula(u"[NOPE]")
        transaction.commit()
        self.assertActions(self.apply(self.make("Calculation", {
            "title": u"Cálculo", "description": u"Ñ"})), "update")
        self.assertError(self.apply(self.make("Calculation.interims", {
            "record": u"Cálculo", "keyword": "W1", "unit": "g"})), "NOPE")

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

    def test_errors_of_the_validators_tell_the_column(self):
        # the validator fails to build its own message
        report = self.apply(self.make("Service conditions", {
            "record": "VAL", "title": "Flow", "default": u"Ñ"}))
        self.assertError(report, "Conditions: The value is not valid")

    def test_keys_written_in_another_way_do_not_change(self):
        name = unicodedata.normalize("NFD", u"Presión")
        self.service.setConditions([{"title": "Presión", "type": "text"}])
        transaction.commit()
        report = self.apply(self.make("Service conditions", {
            "record": "VAL", "title": name, "default": "5"}))
        self.assertActions(report, "update")
        self.assertEqual([("default", u"", u"5")], report.rows[0].changes)
        self.assertEqual("Presión", self.service.getConditions()[0]["title"])

    def test_options_and_default_result(self):
        self.register(IBulkImportTable, "Result options", ResultOptions)
        options = [
            {"record": "PH", "ResultValue": "1", "ResultText": u"Sí"},
            {"record": "PH", "ResultValue": "2", "ResultText": "No"}]
        row = {"Keyword": "PH", "ResultType": "select", "DefaultResult": "2"}
        # the default result has to be one of the options of the other sheet
        self.assertActions(self.apply(self.make_workbook(
            ("AnalysisService", [row]), ("Result options", options))),
            "update", "create", "create")
        self.assertEqual("2", self.ph.getDefaultResult())
        transaction.commit()
        new = dict(row, Keyword="NEW", title="New", Category=u"Química")
        options = [dict(option, record="NEW") for option in options]
        self.assertActions(self.apply(self.make_workbook(
            ("Result options", options), ("AnalysisService", [new]))),
            "create", "create", "create")
        transaction.commit()
        report = self.apply(self.make_workbook(
            ("AnalysisService", [
                dict(row, DefaultResult="4"),
                dict(new, Keyword="NEW2", title="New 2", DefaultResult="4")]),
            ("Result options", [
                dict(options[0], record="PH", ResultValue="3",
                     ResultText="c"),
                dict(options[0], record="NEW2")])))
        self.assertActions(report, "error", "error", "error", "error")
        for item in report.rows:
            self.assertEqual(1, len(item.errors))
            self.assertIn("DefaultResult: ", item.errors[0])
        # and with the stored ones if there is no such sheet
        self.assertError(self.apply(self.make(
            "AnalysisService", dict(row, DefaultResult="4"))),
            "DefaultResult: ")

    def test_former_errors_do_not_depend_on_the_message(self):
        self.register(IBulkImportTable, "Result options", ResultOptions)
        self.ph.setResultType("select")
        self.ph.setResultOptions([
            {"ResultValue": "1", "ResultText": "a"},
            {"ResultValue": "2", "ResultText": "b"}])
        self.ph.setDefaultResult("5")
        transaction.commit()
        # the default result is still not valid, like when the form is saved
        for value, text in (("3", "c"), ("1", "z")):
            self.assertError(self.apply(self.make("Result options", {
                "record": "PH", "ResultValue": value, "ResultText": text})),
                "DefaultResult: ")
        self.assertActions(self.apply(self.make("Result options", {
            "record": "PH", "ResultValue": "5", "ResultText": "e"})),
            "create")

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

    def test_services_with_special_characters_in_the_keyword(self):
        # the form does not allow them, but the setup data import does
        self.ph.getField("Keyword").set(self.ph, "TAMAÑO")
        self.ph.reindexObject()
        transaction.commit()
        # catalogs with unicode values cannot be searched by encoded ones
        catalog = api.get_tool("senaite_catalog_setup")
        index = catalog._catalog.getIndex("getKeyword")
        rid = catalog.getrid(api.get_path(self.ph))
        index.unindex_object(rid)
        index.insertForwardIndexEntry(u"TAMAÑO", rid)
        index._unindex[rid] = u"TAMAÑO"
        self.assertRaises(UnicodeDecodeError, catalog, getKeyword="TAMAÑO")
        transaction.commit()
        report = self.apply(self.make(
            "Specification ranges",
            {"record": "Spec", "keyword": u"TAMAÑO", "min": 6}))
        self.assertActions(report, "create")
        line = self.get_ranges()[1]
        self.assertEqual("TAMAÑO", line["keyword"])
        self.assertEqual(self.ph.UID(), line["uid"])
        self.assertActions(self.preview(self.make(
            "Specification ranges",
            {"record": "Spec", "keyword": u"TAMAÑO", "min": 6})), "unchanged")

    def test_lines_of_a_record_whose_code_changes(self):
        for keyword in ("ASSAY", "VAL"):
            report = self.apply(self.make_workbook(
                ("AnalysisService", [
                    {"uid": self.service.UID(), "Keyword": "ASSAY"}]),
                ("Specification ranges", [
                    {"record": "Spec", "keyword": keyword, "max": 105}])))
            self.assertActions(report, "update", "update")
            line, = self.get_ranges()
            self.assertEqual(
                (keyword, "90", "105", self.service.UID()), tuple(
                    str(line[name]) for name in (
                        "keyword", "min", "max", "uid")))
            # the link did not change, so nothing is filled
            self.assertNotIn("rangecomment", line)
            transaction.abort()

    def test_lines_with_a_former_code(self):
        # the code was changed before
        self.service.getField("Keyword").set(self.service, "ASSAY")
        self.service.reindexObject()
        transaction.commit()
        self.assertError(self.apply(self.make("Specification ranges", {
            "record": "Spec", "keyword": "ASSAY", "max": 105})),
            "another line for the service 'ASSAY'")
        self.assertActions(self.apply(self.make("Specification ranges", {
            "record": "Spec", "keyword": "VAL", "max": 105})), "update")

    def test_ranges_without_a_link(self):
        class Ranges(SpecRanges):
            links = ()

        self.register(IBulkImportTable, "Specification ranges", Ranges)
        field = self.ph.getField("Keyword")
        field.set(self.ph, "TAMAÑO")
        self.ph.reindexObject()
        transaction.commit()
        report = self.apply(self.make("Specification ranges", {
            "record": "Spec",
            "keyword": unicodedata.normalize("NFD", u"TAMAÑO"), "min": 6}))
        self.assertActions(report, "create")
        line = self.get_ranges()[1]
        # the keyword is the one of the service
        self.assertEqual(
            ("TAMAÑO", self.ph.UID()), (line["keyword"], line["uid"]))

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

    def test_values_that_are_not_texts_are_filled(self):
        class Services(AnalysisServices):
            links = (Link("like", ["AnalysisService"], fill={
                "MaxTimeAllowed": "MaxTimeAllowed",
                "Accredited": "Accredited", "Price": "Price"}), )

        class Types(SampleTypes):
            links = (Link("like", ["SampleType"], fill={
                "retention_period": "retention_period",
                "min_volume": "min_volume"}), )

        self.register(IBulkImportType, "AnalysisService", Services)
        self.register(IBulkImportType, "SampleType", Types)
        self.service.setAccredited(True)
        transaction.commit()
        self.assertActions(self.apply(self.make_workbook(
            ("AnalysisService", [{"Keyword": "PH", "like": "VAL"}]),
            ("SampleType", [
                {"title": "C", "prefix": "C", "like": "TAB"}]))),
            "update", "create")
        self.assertEqual(
            {"days": 1, "hours": 2, "minutes": 0}, dict(
                (key, int(value)) for key, value
                in self.ph.getMaxTimeAllowed().items()))
        self.assertEqual(
            (True, "10.00"), (self.ph.getAccredited(), self.ph.getPrice()))
        self.assertEqual(
            30, self.get("SampleType", "C").getRetentionPeriod()["days"])

    def test_conditions_with_default_values(self):
        class Services(LinkedServices):
            defaults = {"ProtocolID": "P-1", "Unit": "g"}
            links = LinkedServices.links

        self.register(IBulkImportType, "AnalysisService", Services)
        row = {"title": "New", "Keyword": "NEW", "Category": u"Química"}
        for values in ({"ProtocolID": "P-1"}, {}):
            self.assertError(self.apply(self.make("AnalysisService", dict(
                row, Method="HPLC", **values))), "not fulfil the conditions")
        # the linked values have priority over the default ones
        self.service.setAccredited(True)
        self.service.setUnit("mg")
        transaction.commit()
        self.assertActions(self.apply(self.make(
            "AnalysisService", dict(row, template="VAL"))), "create")
        service = self.get("AnalysisService", "New")
        self.assertEqual(
            ("mg", "P-1"), (service.getUnit(), service.getProtocolID()))

    def test_unknown_columns_of_the_conditions(self):
        class Services(AnalysisServices):
            links = (Link("like", ["AnalysisService"], fill={"Unit": "Unit"},
                          conditions={"ProtocolID": Column("ProtocoID")}), )

        self.register(IBulkImportType, "AnalysisService", Services)
        self.assertError(self.apply(self.make(
            "AnalysisService", {"Keyword": "PH", "like": "VAL"})),
            "There is no column 'ProtocoID'")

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


class TestBulkImportLineLinks(BulkImportTablesTestCase):

    def setUp(self):
        super(TestBulkImportLineLinks, self).setUp()
        self.register(IBulkImportTable, "Specification ranges", LinkedRanges)
        self.register(
            IBulkImportType, "AnalysisService", ServicesFromInterims)
        self.other = self.create_spec("Other", self.sampletype)
        transaction.commit()

    def create_spec(self, title, sampletype, *ranges):
        return api.create(
            api.get_setup().bika_analysisspecs, "AnalysisSpec",
            title=title, SampleType=sampletype, ResultsRange=list(ranges))

    def get_line(self, spec, index=0):
        field = spec.getField("ResultsRange")
        line = field.getStorage(spec).get("ResultsRange", spec)[index]
        return tuple(str(line.get(name, "")) for name in (
            "keyword", "min", "max", "rangecomment"))

    def make_ranges(self, *records):
        return self.make("Specification ranges", *records)

    def test_line_of_the_given_record(self):
        # the values are compared, no matter how they are written in the cell
        report = self.apply(self.make_ranges({
            "record": "Other", "keyword": u"Valoración",
            "copy_from": "Spec", "max": 105}))
        self.assertActions(report, "create")
        # the values of the sheet have priority
        self.assertEqual(
            ("VAL", "90", "105", "Like VAL"), self.get_line(self.other))
        self.assertNotIn("copy_from", [
            name for name, old, new in report.rows[0].changes])

    def test_missing_values_to_find_the_line(self):
        self.register(
            IBulkImportType, "AnalysisService", ServicesFromInterims)
        self.calculation.setInterimFields([
            self.interim(keyword=u"W1", title=u"Año", unit=u"mg")])
        transaction.commit()
        # the only line of the record is not the one of the row
        self.assertError(self.apply(self.make("AnalysisService", {
            "Keyword": "PH", "source": u"Cálculo"})),
            "source: The value to find the line is missing (keyword)")

    def test_functions_receive_decoded_lines(self):
        class Ranges(LinkedRanges):
            links = (LinkedRanges.links[0], LineLink(
                "copy_from", SpecRanges, lines={"keyword": Column("keyword")},
                fill={"rangecomment": lambda line: u"→ {}".format(
                    line["rangecomment"])}))

        self.register(IBulkImportTable, "Specification ranges", Ranges)
        self.create_spec("Third", self.sampletype, {
            "keyword": "VAL", "min": "1", "rangecomment": "Ñandú"})
        transaction.commit()
        self.assertActions(self.apply(self.make_ranges({
            "record": "Other", "keyword": "VAL", "copy_from": "Third"})),
            "create")
        spec = self.get("AnalysisSpec", "Other")
        self.assertEqual(
            "→ Ñandú", spec.getResultsRange()[0]["rangecomment"])

    def test_only_line_that_fulfils_the_conditions(self):
        capsule = api.create(
            api.get_senaite_setup().sampletypes, "SampleType",
            title="Capsule", prefix="CAP")
        capsules = self.create_spec("Capsules", capsule)
        transaction.commit()
        report = self.apply(self.make_ranges(
            {"record": "Other", "keyword": "VAL"},
            {"record": "Capsules", "keyword": "VAL"},
            {"record": "Other", "keyword": "PH"}))
        self.assertActions(report, "create", "create", "create")
        self.assertEqual(
            ("VAL", "90", "110", "Like VAL"), self.get_line(self.other))
        self.assertEqual(("PH", "", "", ""), self.get_line(self.other, 1))
        # the only line belongs to another sample type
        self.assertEqual(("VAL", "", "", ""), self.get_line(capsules))

    def test_existing_lines_are_only_filled_explicitly(self):
        self.other.setResultsRange([
            {"keyword": "VAL", "min": "1", "max": "2"}])
        transaction.commit()
        row = {"record": "Other", "keyword": "VAL", "max": 3}
        self.assertActions(self.preview(self.make_ranges(row)), "update")
        report = self.apply(self.make_ranges(dict(row, copy_from="Spec")))
        self.assertActions(report, "update")
        self.assertEqual(
            ("VAL", "90", "3", "Like VAL"), self.get_line(self.other))

    def test_missing_and_ambiguous_lines(self):
        report = self.apply(self.make_ranges({
            "record": "Other", "keyword": "PH", "copy_from": "Spec"}))
        self.assertError(report, "'Spec' has no line")
        self.create_spec(
            "Third", self.sampletype, {"keyword": "VAL", "min": "1"})
        transaction.commit()
        row = {"record": "Other", "keyword": "VAL"}
        self.assertError(
            self.apply(self.make_ranges(row)), "more than one line to link")
        self.assertActions(self.preview(
            self.make_ranges(dict(row, copy_from="Third"))), "create")

    def test_lines_of_previous_rows(self):
        report = self.apply(self.make_ranges(
            {"record": "Spec", "keyword": "VAL", "min": 95},
            {"record": "Other", "keyword": "VAL"},
            {"record": "Spec", "keyword": "PH", "min": 6, "max": 8},
            {"record": "Other", "keyword": "PH"}))
        self.assertActions(report, "update", "create", "create", "create")
        self.assertEqual(
            ("VAL", "95", "110", "Like VAL"), self.get_line(self.other))
        self.assertEqual(
            ("PH", "6", "8", "Like PH"), self.get_line(self.other, 1))

    def test_records_filled_from_a_line(self):
        # the order of the sheets does not matter
        report = self.apply(self.make_workbook(
            ("AnalysisService", [
                {"title": "New", "Keyword": "NEW", "Category": u"Química",
                 "ProtocolID": "W3"},
                {"title": "Year", "Keyword": "YEAR", "Category": u"Química",
                 "ProtocolID": "W1", "source": u"Cálculo"}]),
            ("Calculation.interims", [
                {"record": u"Cálculo", "keyword": "W3", "title": "Volume",
                 "unit": "ml"}])))
        self.assertActions(report, "create", "create", "create")
        self.assertEqual("ml", self.get("AnalysisService", "New").getUnit())
        self.assertEqual("mg", self.get("AnalysisService", "Year").getUnit())

    def test_values_are_converted_between_tables(self):
        # Archetypes tables store "on" instead of a boolean
        class LinkedInterims(Interims):
            links = (LineLink(
                "condition", Conditions, lines={"title": Column("title")},
                fill={"report": "required", "value": "default"}), )

        self.register(
            IBulkImportTable, "Calculation.interims", LinkedInterims)
        self.assertActions(self.apply(self.make("Calculation.interims", {
            "record": u"Cálculo", "keyword": "W3", "title": "Flow"})),
            "create")
        interim = self.calculation.getInterimFields()[2]
        self.assertEqual(
            (True, "1.0"), (interim["report"], interim["value"]))

    def test_unknown_columns_of_the_table(self):
        class Wrong(SpecRanges):
            links = (LineLink("copy_from", SpecRanges,
                              lines={"nope": Value("VAL")}), )

        self.register(IBulkImportTable, "Specification ranges", Wrong)
        self.assertError(self.apply(self.make_ranges({
            "record": "Other", "keyword": "VAL", "copy_from": "Spec"})),
            "no column 'nope'")

        class WrongFill(SpecRanges):
            links = (LineLink("copy_from", SpecRanges,
                              lines={"keyword": Value("VAL")},
                              fill={"nope": "min"}), )

        self.register(IBulkImportTable, "Specification ranges", WrongFill)
        self.assertError(self.apply(self.make_ranges({
            "record": "Other", "keyword": "VAL", "copy_from": "Spec"})),
            "no column 'nope' to fill")

    def test_order_of_the_sheets(self):
        class Importer(object):
            def __init__(self, key, *required):
                self.key = key
                self.is_table = isinstance(key, tuple)
                self.required = set(required)

            def get_required_keys(self):
                return self.required

        def get_order(*importers):
            return [item.key for item in sort_importers(importers)]

        table = Importer(("B", "table"), "B")
        self.assertEqual(
            ["B", ("B", "table"), "A"],
            get_order(table, Importer("A", ("B", "table")), Importer("B")))
        # the records go before their tables, even if they refer to each other
        self.assertEqual(
            ["A", "B", ("B", "table")],
            get_order(table, Importer("A", "B"), Importer("B", "A")))


class TestBulkImportWithTables(BulkImportTablesTestCase):

    def setUp(self):
        super(TestBulkImportWithTables, self).setUp()
        self.register(IBulkImportType, "AnalysisSpec", Specs)

    def get_records(self):
        resolver = ReferenceResolver(self.portal)
        data = create_template(
            resolver.get_import_type("AnalysisSpec"), resolver,
            with_data=True, with_tables=True)
        return OrderedDict(
            (sheet.name, [dict(row.values) for row in sheet.rows])
            for sheet in read_workbook(data))

    def test_exported_records_have_no_changes(self):
        records = self.get_records()
        self.assertEqual(
            ["AnalysisSpec", "Specification ranges"], records.keys())
        report = self.preview(self.make_workbook(*records.items()))
        self.assertActions(report, "unchanged", "unchanged")

    def test_lines_refer_to_the_former_name(self):
        records = self.get_records()
        records["AnalysisSpec"][0]["title"] = "Renamed"
        records["Specification ranges"][0]["max"] = 105
        report = self.apply(self.make_workbook(*records.items()))
        self.assertActions(report, "update", "update")
        self.assertEqual("Renamed", api.get_title(self.spec))
        self.assertEqual("105", str(self.get_ranges()[0]["max"]))

    def test_former_names_in_use_are_ambiguous(self):
        # the lines must not be stored in the record that took over the name
        api.create(
            api.get_setup().bika_analysisspecs, "AnalysisSpec",
            title="Other", SampleType=self.sampletype)
        transaction.commit()
        records = self.get_records()
        records["AnalysisSpec"].sort(
            key=lambda record: record["title"], reverse=True)
        for record in records["AnalysisSpec"]:
            names = {"Spec": "Old", "Other": "Spec"}
            record["title"] = names[record["title"]]
        records["Specification ranges"][0]["max"] = 105
        self.assertError(self.apply(
            self.make_workbook(*records.items())), "more than one record")


class TestBulkImportTableViews(BulkImportTablesTestCase):

    def test_titles_and_names_with_accents(self):
        self.translate()
        name = u"Límites ñ"
        self.register(IBulkImportTable, name, SpecRanges)
        browser = self.getBrowser()
        browser.open(self.portal_url + "/bulk_import")
        form = browser.getForm(name="bulkimport_template")
        control = form.getControl(name="portal_type")
        self.assertIn("AnalysisProfile: ñ Profile Analyses",
                      map(api.to_utf8, control.displayOptions))
        control.value = [api.to_utf8(name)]
        form.submit()
        sheet, = read_workbook(browser.contents)
        self.assertEqual(name, sheet.name)
        self.assertEqual("VAL", sheet.rows[0].values["keyword"])
        for portal_type in ("AnalysisService", "SampleType", "Instrument"):
            browser.open("{}/bulk_import_template?portal_type={}&with_data=1"
                         "&with_tables=1".format(self.portal_url, portal_type))
            self.assertTrue(read_workbook(browser.contents)[0].rows)

    def test_download_with_tables(self):
        browser = self.getBrowser()
        browser.open(self.portal_url + "/bulk_import")
        form = browser.getForm(name="bulkimport_template")
        form.getControl(name="portal_type").value = ["AnalysisService"]
        form.getControl(name="with_tables").value = ["1"]
        form.submit()
        sheets = read_workbook(browser.contents)
        self.assertEqual(
            ["AnalysisService", "Service conditions"],
            [sheet.name for sheet in sheets])
        self.assertEqual("Flow", sheets[1].rows[0].values["title"])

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
            "Profile%20services.xlsx",
            browser.headers["Content-Disposition"])
        sheet = read_workbook(browser.contents)[0]
        self.assertEqual("Profile services", sheet.name)
        self.assertEqual("VAL", sheet.rows[0].values["uid"])


def test_suite():
    suite = unittest.TestSuite()
    suite.addTest(unittest.makeSuite(TestBulkImportTables))
    suite.addTest(unittest.makeSuite(TestBulkImportLinks))
    suite.addTest(unittest.makeSuite(TestBulkImportLineLinks))
    suite.addTest(unittest.makeSuite(TestBulkImportWithTables))
    suite.addTest(unittest.makeSuite(TestBulkImportTableViews))
    return suite
