# -*- coding: utf-8 -*-

import unittest2 as unittest

from hoch.lims import loadsetupdata as L


class FakeField(object):
    def __init__(self):
        self.value = None
    def set(self, obj, value):
        self.value = value
    def get(self, obj):
        return self.value


class FakeObj(object):
    def __init__(self, title, fields=None):
        self._title = title
        self._fields = fields or {}
        self.reindexed = False
    def Title(self):
        return self._title
    def UID(self):
        return u"uid-" + self._title
    def getField(self, name):
        return self._fields.get(name)
    def reindexObject(self, *a, **kw):
        self.reindexed = True


class FakeWorkbook(object):
    def __init__(self, sheets):
        # {sheetname: [row dicts]}
        self._sheets = sheets
        self.sheetnames = list(sheets.keys())
    def __getitem__(self, name):
        return name


class DummyBase(object):
    """Enough of WorksheetImporter for the HPLC importers."""
    def __init__(self, sheets, objects):
        self.workbook = FakeWorkbook(sheets)
        self.context = object()
        self._objects = objects  # {(type, title): obj}
    def get_rows(self, start, worksheet=None):
        return list(self.workbook._sheets.get(worksheet, []))
    def get_object(self, bsc, portal_type, title=None, **kw):
        return self._objects.get((portal_type, title))
    def to_bool(self, value):
        return str(value).strip().lower() in ("1", "true", "yes", "y", "si", "sí")


class CalcModelImporter(DummyBase, L.Calculation_HPLC_Model):
    pass


class MatrixParamsImporter(DummyBase, L.Sample_Matrix_HPLC_Parameters):
    pass


class TestCalculationHPLCModel(unittest.TestCase):

    def setUp(self):
        self._gtbn = L.getToolByName
        L.getToolByName = lambda ctx, name: None

    def tearDown(self):
        L.getToolByName = self._gtbn

    def test_model_and_derived_are_set(self):
        calc = FakeObj(u"HPLC Val")
        sheets = {
            "Calculation HPLC Model": [{
                "Calculation_title": u"HPLC Val",
                "standard": u"W_st * ref.concentration/100",
                "amount": u"C_u * V_mue / 1000",
                "result": u"cantidad / LC * 100 * F_PM",
                "injections_per_unit": 2,
                "standard_injections_per_prep": 3,
                "standard_from_instrument": u"si",
                "standard_factor": 1000,
                "standard_tolerance": 0.1,
                "aggregate": u"dissolution",
                "Q": 70,
            }],
            "Calculation HPLC Derived": [
                {"Calculation_title": u"HPLC Val", "name": u"F_PM",
                 "expression": u"si(usa_PM, n_PM * PM_decl / PM_st, 1)"},
            ],
        }
        imp = CalcModelImporter(sheets, {("Calculation", u"HPLC Val"): calc})
        imp.Import()
        self.assertEqual(calc.hplc_standard, u"W_st * ref.concentration/100")
        self.assertEqual(calc.hplc_aggregate, u"dissolution")
        self.assertEqual(calc.hplc_injections_per_unit, 2)
        self.assertIsInstance(calc.hplc_injections_per_unit, int)
        self.assertEqual(calc.hplc_standard_injections_per_prep, 3)
        self.assertTrue(calc.hplc_standard_from_instrument)
        self.assertEqual(calc.hplc_standard_factor, 1000.0)
        self.assertEqual(calc.hplc_standard_tolerance, 0.1)
        self.assertEqual(calc.hplc_Q, 70.0)
        self.assertEqual(calc.hplc_derived,
                         u"F_PM = si(usa_PM, n_PM * PM_decl / PM_st, 1)")
        self.assertTrue(calc.reindexed)

    def test_missing_calculation_is_skipped(self):
        sheets = {"Calculation HPLC Model": [{
            "Calculation_title": u"Nope", "standard": u"x"}]}
        imp = CalcModelImporter(sheets, {})
        imp.Import()  # must not raise

    def test_no_sheet_is_a_noop(self):
        imp = CalcModelImporter({}, {})
        imp.Import()


class TestSampleMatrixHPLCParameters(unittest.TestCase):

    def setUp(self):
        self._gtbn = L.getToolByName
        self._uid = L.api.get_uid
        L.getToolByName = lambda ctx, name: None
        L.api.get_uid = lambda obj: obj.UID()

    def tearDown(self):
        L.getToolByName = self._gtbn
        L.api.get_uid = self._uid

    def test_parameters_grouped_per_matrix(self):
        matrix = FakeObj(u"NN-55237")
        service = FakeObj(u"Valoración Rosuvastatina")
        sheets = {"Sample Matrix HPLC Parameters": [
            {"samplematrix_title": u"NN-55237", "service_title": u"",
             "name": u"LC", "value": u"20", "unit": u"mg"},
            {"samplematrix_title": u"NN-55237",
             "service_title": u"Valoración Rosuvastatina",
             "name": u"V_st", "value": u"50", "unit": u"mL"},
            {"samplematrix_title": u"NN-55237", "service_title": u"",
             "name": u"", "value": u"", "unit": u""},  # skipped
        ]}
        objs = {("SampleMatrix", u"NN-55237"): matrix,
                ("AnalysisService", u"Valoración Rosuvastatina"): service}
        imp = MatrixParamsImporter(sheets, objs)
        imp.Import()
        rows = matrix.hplc_parameters
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0], {"service": None, "name": u"LC",
                                   "value": 20.0, "unit": u"mg"})
        self.assertEqual(rows[1]["service"], u"uid-Valoración Rosuvastatina")
        self.assertEqual(rows[1]["value"], 50.0)
        self.assertTrue(matrix.reindexed)

    def test_unknown_service_row_skipped(self):
        matrix = FakeObj(u"NN-55237")
        sheets = {"Sample Matrix HPLC Parameters": [
            {"samplematrix_title": u"NN-55237", "service_title": u"Ghost",
             "name": u"LC", "value": u"20", "unit": u"mg"}]}
        imp = MatrixParamsImporter(sheets, {("SampleMatrix", u"NN-55237"): matrix})
        imp.Import()
        self.assertEqual(getattr(matrix, "hplc_parameters", None), None)


def test_suite():
    suite = unittest.TestSuite()
    for t in (TestCalculationHPLCModel, TestSampleMatrixHPLCParameters):
        suite.addTest(unittest.defaultTestLoader.loadTestsFromTestCase(t))
    return suite
