# -*- coding: utf-8 -*-
from hoch.lims.content.pharmaceuticalproduct import IPharmaceuticalProductSchema
from Products.CMFCore.utils import getToolByName
from senaite.core.exportimport.setupdata import WorksheetImporter
from senaite.core.catalog import SETUP_CATALOG
from hoch.lims import logger
from hoch.lims.api import validate_against_vocabulary
from hoch.lims.api import get_marketing_authorization_by_reg_num
from hoch.lims.api import get_pharmaceutical_product_by_code
from hoch.lims.api import get_process_by_title
from hoch.lims.api import get_process_group_by_title
from bika.lims import api
from bika.lims.interfaces import IAnalysisService
from hoch.lims import injections as inj
import plone.api as plone_api
from six import string_types


def _maybe_unicode(value):
    """Return a unicode string if *value* is text, otherwise return as-is.
    Numeric/date/None types are returned unchanged to avoid later type errors.
    """
    if isinstance(value, string_types):
        return api.safe_unicode(value)
    return value
from hoch.lims.content.marketingauthorization import IMarketingAuthorizationSchema
from hoch.lims.content.processgroup import IProcessGroupSchema
from hoch.lims.content.process import IProcessSchema
from hoch.lims.catalog import HOCHLIMS_CATALOG
from plone.dexterity.utils import createObject
from senaite.core.catalog import CLIENT_CATALOG
from senaite.core.catalog import SENAITE_CATALOG
from bika.lims.content.abstractbaseanalysis import RESULT_TYPES
from collections import OrderedDict

class BaseImporter(WorksheetImporter):
    
    def process_variables_data(self, bsc, portal_type, id_title_row_name="title", field_name="VariablesSettings", mode='matching'):
        """Process data from worksheet and return a nested dict"""
        MODE_ALL = "all"
        MODE_MATCHING = "matching"
        MODE_SKIP = "skip"
        if mode not in [MODE_ALL, MODE_MATCHING, MODE_SKIP]:
            logger.error("Invalid mode '%s' specified. Using 'matching' mode.", mode)
            mode = MODE_MATCHING
        data = []
        objects_founds = {}
        objects_not_found = set()
        
        for row in self.get_rows(3):
            title = row.get(id_title_row_name, '')
            if not title:
                logger.info("Row without title found, skipping")
                continue
            if title in objects_not_found:
                continue
            
            if title not in objects_founds:
                obj = self.get_object(bsc, portal_type,
                                      title)
                if not obj:
                    objects_not_found.add(title)
                    logger.info("'%s' '%s' not found",portal_type, title)
                    continue
                objects_founds[title] = obj
                
                if mode != MODE_ALL:
                    data_from_object = api.safe_getattr(obj, 'VariablesSettings', [])
                    for r in data_from_object:
                        r['object'] = title
                        
                    if data_from_object:
                        data = data_from_object + data
                    
            key = row.get('keyword', '')
            value = row.get('value', '')
            unit = row.get('unit', '')
                
            if not key or not value:
                continue
                
            data.append({
                'object': title,
                'keyword': key,
                'value': value,
                'unit': unit,})
            
        is_overwrite = mode == MODE_MATCHING
        variables_dict = variables_table_to_nested_dict(data, is_overwrite)
        if not variables_dict:
            logger.info("No variables data found to import")
            return
        
        field = objects_founds[list(objects_founds.keys())[0]].getField(field_name)
        
        for title, obj in objects_founds.items():
            variables = variables_dict.get(title, {})
            if not variables:
                logger.info("No variables to set for '%s' '%s'",portal_type, title)
                continue
            flatten_data = flatten_grouped(variables)
            field.set(obj, flatten_data)

            obj.reindexObject()
            logger.info("'%s' '%s' variables settings updated",portal_type, title)    
    
class Hochlims_Custom(WorksheetImporter):
    """Import Analysis Services Hidden"""
    def edit_analysis_services(self):
        bsc = getToolByName(self.context, SETUP_CATALOG)
        sheetname = 'Analysis Services'
        worksheet = self.workbook[sheetname]
        if not worksheet:
            return
        for row in self.get_rows(3, worksheet=worksheet):
            service = self.get_object(bsc, 'AnalysisService',
                                      row.get('title'))
            if not service:
                return
            
            if row.get('Hidden'):           
                service.edit(
                    Hidden=self.to_bool(row.get('Hidden'))
                )
            
            if row.get('SortKey'):           
                service.edit(
                    SortKey=row.get('SortKey')
                )
            
            result_type_keys = [rt[0] for rt in RESULT_TYPES]
            if row.get('ResultType'):
                resutltype = row.get('ResultType')
                if resutltype in result_type_keys:
                    service.setResultType(row.get('ResultType'))
                else:
                    logger.info("result type '%s' not admited. admited results: '%s'", resutltype, result_type_keys)

            if 'ReceivesInjections' in row:
                field = inj.get_field(service, inj.RECEIVES_FIELD)
                if field is not None:
                    field.set(service, self.to_bool(row.get('ReceivesInjections')))

            service.reindexObject()
    
    def edit_analysis_categories(self):
        bsc = getToolByName(self.context, SETUP_CATALOG)
        sheetname = 'Analysis Categories'
        worksheet = self.workbook[sheetname]
        if not worksheet:
            return
        for row in self.get_rows(3, worksheet=worksheet):
            category = self.get_object(bsc, 'AnalysisCategory',
                                      row.get('title'))
            if not category:
                return
            
            if row.get('SortKey'):           
                category.setSortKey(row.get('SortKey'))
            category.reindexObject()
                       
    def Import(self):
        """Import Analysis Services Hidden"""
        if "Analysis Services" in self.workbook.sheetnames:
            logger.info("Importing Analysis Services custom atributes")
            self.edit_analysis_services()
            logger.info("Importing Analysis Services custom atributes - DONE")
        else:
            logger.info("No 'Analysis Services' sheet found. Skipping.")
        
        if "Analysis Categories" in self.workbook.sheetnames:
            logger.info("Importing Analysys Categories custom")
            self.edit_analysis_categories()
            logger.info("Importing Analysys Categories custom - DONE")
        else:
            logger.info("No 'Analysis Categories' sheet found. Skipping.")

class Marketing_Authorization(WorksheetImporter):
    """Import Marketing Authorization"""
    
    def Import(self):
        """Import Marketing Authorization"""
        logger.info("Importing Marketing Authorization custom")
        container = self.context.MarketingAuthorizations
        separator = "-"
        
        for row in self.get_rows(3):
            reg_num = api.safe_unicode(row.get("registration_number"))
            if not reg_num:
                continue
            
            # check if the registration number already exists by reg_num
            if get_marketing_authorization_by_reg_num(reg_num):
                logger.error("Skipping %s: already exists" % reg_num)
                continue
            
            fields_with_vocab = [
                'dosage_form',
                'issuing_organization',
                'product_line',
                'sale_condition',
                'storage_conditions',
                'administration_route',
                'dosage_unit',
            ]
            validated = {}
            skip = False
            for field_name in fields_with_vocab:
                raw = _maybe_unicode(row.get(field_name))
                val = validate_against_vocabulary(
                    self.context,
                    IMarketingAuthorizationSchema,
                    field_name,
                    raw,
                )
                if not val:
                    logger.error(
                        "Skipping %s: invalid %s '%s'",
                        reg_num, field_name, raw
                    )
                    skip = True
                    break
                validated[field_name] = val

            if skip:
                continue
            
            raw_list_actions = _maybe_unicode(row.get("therapeutic_actions", ""))
            tokens = [api.safe_unicode(t.strip()) for t in raw_list_actions.split(separator) if t.strip()]
            validated_list_actions = []
            for token in tokens:
                val = validate_against_vocabulary(
                    self.context,
                    IMarketingAuthorizationSchema,
                    'therapeutic_actions',
                    token,
                )
                if not val:
                    logger.error(
                        "Skipping %s: invalid therapeutic_actions '%s'",
                        reg_num, token
                    )
                    skip = True
                    break
                validated_list_actions.append(val)

            if skip:
                continue
            
            api.create(container, "MarketingAuthorization",
                        issuing_organization=validated['issuing_organization'],
                        registration_number=reg_num,
                        trade_name=_maybe_unicode(row.get("trade_name")),
                        generic_name=_maybe_unicode(row.get("generic_name")),
                        concentrations=_maybe_unicode(row.get("concentrations")),
                        dosage_form=validated['dosage_form'],
                        dosage_unit=validated['dosage_unit'],
                        product_line=validated['product_line'],
                        registered_presentations=_maybe_unicode(row.get("registered_presentations")),
                        therapeutic_actions=validated_list_actions,
                        atq_code=_maybe_unicode(row.get("atq_code")),
                        medicine_code=_maybe_unicode(row.get("medicine_code")),
                        sale_condition=validated['sale_condition'],
                        storage_conditions=validated['storage_conditions'],
                        administration_route=validated['administration_route'],
                        issue_date=_maybe_unicode(row.get("issue_date")),
                        expiration_date=_maybe_unicode(row.get("expiration_date")),
                        shelf_life=_maybe_unicode(row.get("shelf_life")),
                        holder=_maybe_unicode(row.get("holder")),
                        manufacturer=_maybe_unicode(row.get("manufacturer")))
            logger.info("Marketing Authorization '%s' created" % reg_num)

class Pharmaceutical_Product(WorksheetImporter):
    """Import Pharmaceutical products"""
    
    def Import(self):
        """Import Pharmaceutical products"""
        logger.info("Importing Pharmaceutical products")
        container = self.context.PharmaceuticalProducts
        
        for row in self.get_rows(3):
            code = _maybe_unicode(row.get("code"))
            if not code:
                continue
            
            # check if the product code already exists by prod_code
            if get_pharmaceutical_product_by_code(code):
                logger.error("Skipping %s: already exists" % code)
                continue
            
            # check if the marketing authorization exists
            reg_num = api.safe_unicode(row.get("registration_number"))
            if not reg_num:
                logger.error("Skipping %s: no marketing authorization provided" % code)
                continue
            
            reg_num_obj = get_marketing_authorization_by_reg_num(reg_num)
            if not reg_num_obj:
                logger.error("Skipping %s: marketing authorization '%s' not found" % (code, reg_num))
                continue
            
            fields_with_vocab = [
                'primary_presentation',
                'secundary_presentation',
            ]
            validated = {}
            skip = False
            for field_name in fields_with_vocab:
                raw = _maybe_unicode(row.get(field_name))
                val = validate_against_vocabulary(
                    self.context,
                    IPharmaceuticalProductSchema,
                    field_name,
                    raw,
                )
                if not val:
                    logger.error(
                        "Skipping %s: invalid %s '%s'",
                        reg_num, field_name, raw
                    )
                    skip = True
                    break
                validated[field_name] = val

            if skip:
                continue

            
            # create the product
            obj = api.create(
                container, "PharmaceuticalProduct",
                code=_maybe_unicode(code),
                name=_maybe_unicode(row.get("name")),
                presentation=_maybe_unicode(row.get("presentation")),
                primary_presentation=validated['primary_presentation'],
                dosage_unit_per_primary_presentation=self.to_int(row.get("dosage_unit_per_primary_presentation"),0),
                secundary_presentation=validated['secundary_presentation'],
                dosage_unit_per_secundary_presentation=self.to_int(row.get("dosage_unit_per_secundary_presentation"),0),
            )
            # get process group
            process_group_title = _maybe_unicode(row.get("process_group"))
            if process_group_title:
                bsc = getToolByName(self.context, SETUP_CATALOG)
                process_group = self.get_object(bsc, 'ProcessGroup', process_group_title)
                if process_group:
                    obj.setProcessGroup(process_group)
            logger.info("Pharmaceutical Product created '%s'", code)
            obj.setMarketingAuthorization(reg_num_obj)
            obj.reindexObject()                       

class Batch(WorksheetImporter):
    """Import Batch"""
    
    def Import(self):
        """Import Batch"""
        logger.info("Importing Batch custom")
        client_cat = api.get_tool(CLIENT_CATALOG)
        product_cat = api.get_tool(HOCHLIMS_CATALOG)
        senaite_cat = api.get_tool(SENAITE_CATALOG)
        bsc = getToolByName(self.context, SETUP_CATALOG)
        
        for row in self.get_rows(3):
            batch_id = _maybe_unicode(row.get("BatchID"))
            if not batch_id:
                continue
            client_title = api.safe_unicode(row.get("Client_title"))
            if not client_title:
                continue
            client = client_cat(portal_type="Client",
                                getName=client_title)[0].getObject()
            if not client:
                logger.error("Skipping %s: client '%s' not found" % (batch_id, client_title))
                continue
            # check if the batch already exists
            batch = senaite_cat(portal_type="Batch",
                                getClientBatchID=batch_id)
            if batch:
                logger.error("Skipping %s: already exists" % batch_id)
                continue
            product_code = api.safe_unicode(row.get("Product_code"))
            if not product_code:
                logger.error("Skipping %s: no product code provided" % batch_id)
                continue
            product = get_pharmaceutical_product_by_code(product_code)
            if not product:
                logger.error("Skipping %s: product '%s' not found" % (batch_id, product_code))
                continue
            
            batch_labels_titles = api.safe_unicode(row.get("BatchLabels")).split(",")
            batch_labels = []
            for batch_label_title in batch_labels_titles:
                batch_label = self.get_object(bsc, 'BatchLabel',
                                      batch_label_title)
                if batch_label:
                    batch_labels.append(api.get_uid(batch_label))
            
            # create the batch
            obj = api.create(
                client, "Batch",
                Client = client,
                title = batch_id,
                BatchID = batch_id,
                ClientBatchID = batch_id,
                BatchDate = api.safe_unicode(row.get("BatchDate")),
                BatchLabels = batch_labels,
                ManufactureDate = api.safe_unicode(row.get("ManufactureDate")),
                ReleasedBatchSize = api.safe_unicode(row.get("ReleasedBatchSize")),
                SubGroups = api.to_int(row.get("SubGroups", 1),1),
                BatchSize = api.to_int(row.get("BatchSize", 1000),1000),
                Product = product,
                description = product.getName(),
                Remarks = api.safe_unicode(row.get("Remarks")),
            )
            logger.info("Batch '%s' created" % obj)
            obj.reindexObject()
            
class Instruments_Methods(WorksheetImporter):
    def Import(self):
        logger.info("Importing instrument methods worksheet")
        bsc = getToolByName(self.context, SETUP_CATALOG)
        method_instruments = {}
        for row in self.get_rows(3):
            method = self.get_object(bsc, 'Method',
                                      row.get('method_title'))
            if not method:
                continue
            
            instrument = self.get_object(bsc, 'Instrument',
                                      row.get('Instrument_title'))
            if not instrument:
                continue
            
            method_uid = api.get_uid(method)
            instrument_uid = api.get_uid(instrument)
            if method_uid not in method_instruments:
                method_instruments[method_uid] = [instrument_uid]
            else:
                method_instruments[method_uid].append(instrument_uid)
    
        for method_uid, instruments_uids in method_instruments.items():
            method = api.get_object_by_uid(method_uid)
            logger.info("setting instruments '%s' to method: '%s'", instruments_uids, method)
            method.setInstruments(instruments_uids)

class Methods_Calculations(WorksheetImporter):
    def Import(self):
        logger.info("Importing methods calculations worksheet")
        bsc = getToolByName(self.context, SETUP_CATALOG)
        method_calculations = {}
        for row in self.get_rows(3):
            method = self.get_object(bsc, 'Method',
                                      row.get('method_title'))
            if not method:
                continue
            
            calculation = self.get_object(bsc, 'Calculation',
                                      row.get('calculation_title'))
            if not calculation:
                continue
            
            method_uid = api.get_uid(method)
            calculation_uid = api.get_uid(calculation)
            if method_uid not in method_calculations:
                method_calculations[method_uid] = [calculation_uid]
            else:
                method_calculations[method_uid].append(calculation_uid)
    
        for method_uid, calculation_uids in method_calculations.items():
            method = api.get_object_by_uid(method_uid)
            logger.info("setting instruments '%s' to method: '%s'", calculation_uids, method)
            method.setCalculations(calculation_uids)
            
class AnalysisService_SubInstruments(WorksheetImporter):
    def Import(self):
        logger.info("Importing subinstruments for analysis services")
        bsc = getToolByName(self.context, SETUP_CATALOG)
        services_subinstruments = {}
        for row in self.get_rows(3):
            service = self.get_object(bsc, 'AnalysisService',
                                      row.get('service_title'))
            if not service:
                continue
            
            subinstrument = self.get_object(bsc, 'Instrument',
                                      row.get('subinstrument_title'))
            if not subinstrument:
                continue
            
            is_default_subinstrument = row.get('default') and True or False
            
            service_uid = api.get_uid(service)
            if service_uid not in services_subinstruments:
                services_subinstruments[service_uid] = {}
                services_subinstruments[service_uid]["instruments"]=[]
                services_subinstruments[service_uid]["defaults"]=[]
                services_subinstruments[service_uid]["allowed"] = self.getSubInstrumentAllowed(service)
            
            if subinstrument in services_subinstruments[service_uid]["allowed"]:
                services_subinstruments[service_uid]["instruments"].append(subinstrument)
                if is_default_subinstrument:
                    services_subinstruments[service_uid]["defaults"].append(subinstrument)
            else:
                logger.info("SubInstrument: '%s' not allowed, allowed instruments are: '%s'", row.get('subinstrument_title'), services_subinstruments[service_uid]["allowed"])

        for service_uid, subinstruments in services_subinstruments.items():
            service = api.get_object_by_uid(service_uid)
            if not IAnalysisService.providedBy(service):
                logger.warning("Expected AnalysisService for uid %s, got %r — skipping",
                               service_uid, service)
                continue
            field = service.getField("SubInstrumentsAllowed")
            if field:
                field.set(service, subinstruments["instruments"])
            if subinstruments["defaults"]:
                field = service.getField("SubInstruments")
                if field:
                    field.set(service, subinstruments["defaults"])
                
    def getSubInstrumentAllowed(self, service):
        sub_instruments = []
        instruments_asigned = service.getInstruments()
        # When methods are selected, display only instruments from the methods
        methods = service.getMethods()
        for method in methods:
            for instrument in method.getInstruments():
                if instrument in sub_instruments or instrument in instruments_asigned:
                    continue
                sub_instruments.append(instrument)

        if not methods:
            # query all available instruments when no methods are selected
            sub_instruments = self.query_available_instruments()
        
        return sub_instruments

class AnalysisService_Conditions(WorksheetImporter):
    def Import(self):
        logger.info("Importing conditions for analysis services")
        bsc = getToolByName(self.context, SETUP_CATALOG)
        services_conditions = {}
        for row in self.get_rows(3):
            service = self.get_object(bsc, 'AnalysisService',
                                      row.get('Service_title'))
            if not service:
                continue
            
            condition_title = api.safe_unicode(row.get('title'))
            if not condition_title:
                continue
            
            condition_type = api.safe_unicode(row.get('type'))
            if not condition_type or condition_type not in ['text','number','checkbox','select','file']:
                continue
            
            service_uid = api.get_uid(service)
            if service_uid not in services_conditions:
                services_conditions[service_uid] = {}
            
            services_conditions[service_uid][condition_title] = {
                "title": condition_title,
                "description": api.safe_unicode(row.get('description')),
                "type": condition_type,
                "choices": api.safe_unicode(row.get('choices')),
                "default": api.safe_unicode(row.get('default')),
                "required": row.get('required') and True or False,
                "report": row.get('report') and True or False,
                }
        
        for service_uid, condition_titles in services_conditions.items():
            conditions = []
            for condition_title, condition in condition_titles.items():
                conditions.append(condition)
            services_conditions[service_uid]["conditions"] = conditions
            
            service = api.get_object_by_uid(service_uid)
            logger.info("setting conditions '%s' to service: '%s'", conditions, service)
            actual_conditions = service.getConditions()
            conditions_to_add = []
            for actual_condition in actual_conditions:
                if actual_condition['title'] not in condition_titles:
                    conditions_to_add.append(actual_condition)
            
            conditions_to_add = conditions_to_add + conditions
            service.setConditions(conditions_to_add)
            service.reindexObject()

class Calculations_python_imports(WorksheetImporter):
    """Import Calculations python imports"""
    
    def Import(self):
        """Import Calculations python imports"""
        logger.info("Importing Calculations python imports custom")
        bsc = getToolByName(self.context, SETUP_CATALOG)
        for row in self.get_rows(3):
            calculation = self.get_object(bsc, 'Calculation',
                                      row.get('Calculation_title'))
            if not calculation:
                continue
            
            python_module = api.safe_unicode(row.get('python_module'))
            python_function = api.safe_unicode(row.get('python_function'))
            if not python_function or not python_module:
                continue
            
            python_import = {
                'module': python_module,
                'function': python_function
            }
            
            calculation.setPythonImports([python_import])
            calculation.reindexObject()
            logger.info("Calculation '%s' python imports updated", calculation.Title())

class Reference_Samples_Concentration(WorksheetImporter):
    """Importer for reference samples concentrations"""
    def Import(self):
        bsc = getToolByName(self.context, SENAITE_CATALOG)
        for row in self.get_rows(3):
            reference_sample = self.get_object(bsc, 'ReferenceSample',
                                       row.get('id', ''))
            if not reference_sample:
                continue
            
            reference_sample.edit(
                Concentration = api.safe_unicode(row.get('Concentration','')),
                ConcentrationUnit=api.safe_unicode(row.get('ConcentrationUnit','')),
                Sensitivity=api.safe_unicode(row.get('Sensitivity','')),
                SensitivityUnit=api.safe_unicode(row.get('SensitivityUnit',''))
            )
            reference_sample.reindexObject()

class Reference_Sample_Variables(BaseImporter):
    """Import Reference Sample Variables"""
    def Import(self):
        """Import Reference Sample Variables"""
        bsc = getToolByName(self.context, SENAITE_CATALOG)
        self.process_variables_data(bsc, portal_type="ReferenceSample", id_title_row_name="title", field_name="VariablesSettings")
            
class Sample_Matrices_Variables(WorksheetImporter):
    """Importador optimizado para variables de matrices de muestra"""
    sample_matrices_data = {}
    
    def process_row(self, row, bsc):
        """Procesa una fila individual del worksheet"""
        samplematrix_title = api.safe_unicode(row.get('samplematrix_title'))
        service_title = api.safe_unicode(row.get('service_title'))
        parameter = api.safe_unicode(row.get('parameter'))
        value_str = api.safe_unicode(row.get('value'))
        unit = api.safe_unicode(row.get('unit'))
        
        # Validaciones básicas
        if not all([samplematrix_title, service_title, parameter, value_str]):
            logger.warning(u"Fila omitida: datos incompletos")
            return
            
        value = (api.to_float(value_str, 0), unit)
            
        # Obtener objetos
        samplematrix = self.get_object(bsc,'SampleMatrix', samplematrix_title)
        service = self.get_object(bsc,'AnalysisService', service_title)
        
        if not samplematrix or not service:
            logger.warning(u"Objeto no encontrado: %s o %s", samplematrix_title, service_title)
            return
            
        # Almacenar datos en estructura eficiente
        samplematrix_uid = samplematrix.UID()
        service_uid = service.UID()
        
        if samplematrix_uid not in self.sample_matrices_data:
            self.sample_matrices_data[samplematrix_uid] = {
                'obj': samplematrix,
                'services': {}
            }
            
        if service_uid not in self.sample_matrices_data[samplematrix_uid]['services']:
            self.sample_matrices_data[samplematrix_uid]['services'][service_uid] = {}
            
        self.sample_matrices_data[samplematrix_uid]['services'][service_uid][parameter] = value
    
    def save_data(self):
        """Guarda los datos procesados en las matrices de muestra"""
        for sm_uid, data in self.sample_matrices_data.items():
            samplematrix = data['obj']
            variables_data = []
            
            for service_uid, parameters in data['services'].items():
                for param_name, param_value in parameters.items():
                    variables_data.append({
                        'parameter': param_name,
                        'service': service_uid,
                        'value': param_value[0],
                        'unit': param_value[1],
                    })
            
            # Actualizar la matriz de muestra
            samplematrix.variables_table = variables_data
            logger.info("Actualizada matriz de muestra: %s", samplematrix.Title())
    
    def Import(self):
        """Método principal de importación"""
        logger.info("Iniciando importación de variables de matrices de muestra")
        bsc = getToolByName(self.context, 'senaite_catalog_setup')
        # Procesar todas las filas
        for row in self.get_rows(3):  # Empezar desde la fila 3
            self.process_row(row, bsc)
        
        # Guardar todos los datos
        self.save_data()
        
        logger.info("Importación completada: %d matrices actualizadas", 
                   len(self.sample_matrices_data))
              
class Dosage_Forms(WorksheetImporter):
    """Import Dosage Forms"""
    
    def Import(self):
        """Import Dosage Forms"""
        logger.info("Importing Dosage Forms custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            
            plone_api.portal.set_registry_record(
                "hoch.lims.dosage_forms",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.dosage_forms",
                default=[]
            )
            logger.info("this is new dosage forms: %s" % actual_values)
            
class Dosage_Units(WorksheetImporter):
    """Import Dosage Units"""
    
    def Import(self):
        """Import Dosage Units"""
        logger.info("Importing Dosage Units custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            
            plone_api.portal.set_registry_record(
                "hoch.lims.dosage_units",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.dosage_units",
                default=[]
            )
            logger.info("this is new dosage units: %s" % actual_values)

class Regulatory_Authorities(WorksheetImporter):
    """Import Regulatory Authorities"""
    
    def Import(self):
        """Import Regulatory Authorities"""
        logger.info("Importing Regulatory Authorities custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            plone_api.portal.set_registry_record(
                "hoch.lims.regulatory_authorities",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.regulatory_authorities",
                default=[]
            )
            logger.info("this is new regulatory authorities: %s" % actual_values)
            
class Product_Lines(WorksheetImporter):
    """Import Product Lines"""
    
    def Import(self):
        """Import Product Lines"""
        logger.info("Importing Product Lines custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            plone_api.portal.set_registry_record(
                "hoch.lims.product_lines",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.product_lines",
                default=[]
            )
            logger.info("this is new product lines: %s" % actual_values)

class Therapeutic_Indications(WorksheetImporter):
    """Import Therapeutic Indications"""
    
    def Import(self):
        """Import Therapeutic Indications"""
        logger.info("Importing Therapeutic Indications custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            plone_api.portal.set_registry_record(
                "hoch.lims.therapeutic_indications",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.therapeutic_indications",
                default=[]
            )
            logger.info("this is new therapeutic indications: %s" % actual_values)

class Sale_Conditions(WorksheetImporter):
    """Import Sale Conditions"""
    
    def Import(self):
        """Import Sale Conditions"""
        logger.info("Importing Sale Conditions custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            plone_api.portal.set_registry_record(
                "hoch.lims.sale_conditions",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.sale_conditions",
                default=[]
            )
            logger.info("this is new sale conditions: %s" % actual_values)

class Storage_Conditions(WorksheetImporter):
    """Import Storage Conditions"""
    
    def Import(self):
        """Import Storage Conditions"""
        logger.info("Importing Storage Conditions custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            plone_api.portal.set_registry_record(
                "hoch.lims.storage_conditions",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.storage_conditions",
                default=[]
            )
            logger.info("this is new storage conditions: %s" % actual_values)

class Administration_Routes(WorksheetImporter):
    """Import Administration Routes"""
    
    def Import(self):
        """Import Administration Routes"""
        logger.info("Importing Administration Routes custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            plone_api.portal.set_registry_record(
                "hoch.lims.administration_routes",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.administration_routes",
                default=[]
            )
            logger.info("this is new administration routes: %s" % actual_values)

class Primary_Presentation(WorksheetImporter):
    """Import Primary Presentation"""
    
    def Import(self):
        """Import Primary Presentation"""
        logger.info("Importing Primary Presentation custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            plone_api.portal.set_registry_record(
                "hoch.lims.primary_presentations",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.primary_presentations",
                default=[]
            )
            logger.info("this is new primary presentations: %s" % actual_values)

class Secundary_Presentation(WorksheetImporter):
    """Import Secundary Presentation"""
    
    def Import(self):
        """Import Secundary Presentation"""
        logger.info("Importing Secundary Presentation custom")
        
        new_vocab = []
        for row in self.get_rows(3):
            key = row.get("key")
            value = row.get("value")
            if key and value:
                new_vocab.append({u'key': api.safe_unicode(key), u'value': api.safe_unicode(value)})
        
        if new_vocab:
            plone_api.portal.set_registry_record(
                "hoch.lims.secundary_presentations",
                new_vocab
            )
            
            actual_values = api.get_registry_record(
                "hoch.lims.secundary_presentations",
                default=[]
            )
            logger.info("this is new secundary presentations: %s" % actual_values)
                  
def variables_table_to_nested_dict(data, overwrite_values=True):
    """Convert variable settings field to nested dictionary"""
    grouped = OrderedDict()

    for item in data:
        obj = item["object"]
        key = item["keyword"]
        value = item.get("value", "")
        unit = item.get("unit", "")
        
        data_final_data = {"object": obj, "keyword": key, "value": value, "unit": unit}

        # Si no existe el objeto, lo creamos
        if obj not in grouped:
            grouped[obj] = OrderedDict()

        if overwrite_values or key not in grouped[obj]:
            grouped[obj][key] = data_final_data
        
    return dict(grouped)

def flatten_grouped(keywords_grouped):
    return [
        {
            "keyword": key,
            "value": str(values["value"]),
            "unit": values["unit"],
        }
        for key, values in keywords_grouped.items()
    ]

class Instruments_Variables(BaseImporter):
    """Import Instrument Sample Variables"""
    def Import(self):
        """Import Instrument Variables"""
        bsc = getToolByName(self.context, SETUP_CATALOG)
        self.process_variables_data(bsc, portal_type="Instrument", id_title_row_name="title", field_name="VariablesSettings")
        
class AnalysisService_Consumables(WorksheetImporter):
    """Import consumables for analysis services"""
    def Import(self):
        bsc = getToolByName(self.context, SETUP_CATALOG)
        consumables_per_service = {}
        keywords_per_service = {}
        for row in self.get_rows(3):
            service_title = row.get('service_title')
            reference_definition_title = row.get('reference_definition_title')
            if not service_title or not reference_definition_title:
                continue
            service = self.get_object(bsc, 'AnalysisService',
                                      service_title)
            if not service:
                continue
            
            allow_empty = row.get('allow_empty') and True or False
            ref_def = self.get_object(bsc, 'ReferenceDefinition',
                                      reference_definition_title)
            if not ref_def:
                continue
            service_uid = api.get_uid(service)
            ref_def_uid = api.get_uid(ref_def)
            
            # add consumable to dict
            if service_uid not in consumables_per_service:
                consumables_per_service[service_uid] = []
                keywords_per_service[service_uid] = set()

            if ref_def_uid not in keywords_per_service[service_uid]:
                consumables_per_service[service_uid].append({
                    'keyword': ref_def_uid,
                    'value': '',
                    'allow_empty': allow_empty
                })
                keywords_per_service[service_uid].add(ref_def_uid)
                
        for service_uid, consumables in consumables_per_service.items():
            service = api.get_object_by_uid(service_uid)
            if not IAnalysisService.providedBy(service):
                logger.warning("Expected AnalysisService for uid %s, got %r — skipping",
                               service_uid, service)
                continue
            logger.info("setting consumables '%s' to service: '%s'", consumables, service)
            field = service.getField("ConsumablesFields")
            if field:
                field.set(service, consumables)
class Calculation_HPLC_Model(WorksheetImporter):
    """Loads the HPLC calculation model onto Calculations.

    Sheet "Calculation HPLC Model": one row per calculation, columns
    Calculation_title, standard, amount, result, injections_per_unit,
    standard_injections_per_prep, standard_from_instrument, standard_factor,
    standard_tolerance, aggregate (mean/uniformity/dissolution), T, k, Q.
    Sheet "Calculation HPLC Derived": Calculation_title, name, expression;
    one derived variable per row (e.g. F_PM = si(usa_PM, ...)).
    """

    NUMERIC = {
        "hplc_injections_per_unit": int,
        "hplc_standard_injections_per_prep": int,
        "hplc_standard_factor": float,
        "hplc_standard_tolerance": float,
        "hplc_T": float, "hplc_k": float, "hplc_Q": float,
    }

    def _derived(self):
        name = "Calculation HPLC Derived"
        derived = {}
        if name not in self.workbook.sheetnames:
            return derived
        for row in self.get_rows(3, worksheet=self.workbook[name]):
            title = _maybe_unicode(row.get("Calculation_title"))
            var = _maybe_unicode(row.get("name"))
            expr = _maybe_unicode(row.get("expression"))
            if not (title and var and expr):
                continue
            derived.setdefault(title, []).append(u"{} = {}".format(var, expr))
        return derived

    def Import(self):
        sheetname = "Calculation HPLC Model"
        if sheetname not in self.workbook.sheetnames:
            return
        bsc = getToolByName(self.context, SETUP_CATALOG)
        derived = self._derived()
        for row in self.get_rows(3, worksheet=self.workbook[sheetname]):
            title = _maybe_unicode(row.get("Calculation_title"))
            if not title or not row.get("standard"):
                continue
            calc = self.get_object(bsc, "Calculation", title)
            if not calc:
                logger.warning("HPLC model: calculation '%s' not found", title)
                continue
            setattr(calc, "hplc_standard", _maybe_unicode(row.get("standard")))
            setattr(calc, "hplc_amount", _maybe_unicode(row.get("amount", "")))
            setattr(calc, "hplc_result", _maybe_unicode(row.get("result", "")))
            setattr(calc, "hplc_aggregate",
                    _maybe_unicode(row.get("aggregate") or "mean"))
            setattr(calc, "hplc_standard_from_instrument",
                    self.to_bool(row.get("standard_from_instrument")))
            for attr, cast in self.NUMERIC.items():
                value = row.get(attr[len("hplc_"):])
                if value in (None, ""):
                    continue
                try:
                    setattr(calc, attr, cast(value))
                except (TypeError, ValueError):
                    logger.warning("HPLC model: bad %s for '%s': %r",
                                   attr, title, value)
            lines = derived.get(title) or []
            setattr(calc, "hplc_derived", u"\n".join(lines))
            calc.reindexObject()
            logger.info("HPLC model set on calculation '%s'", title)


class Sample_Matrix_HPLC_Parameters(WorksheetImporter):
    """Loads the product HPLC parameters onto SampleMatrix.hplc_parameters.

    Sheet "Sample Matrix HPLC Parameters": samplematrix_title, service_title
    (empty = every service), name, value, unit. One variable per row.
    """

    def Import(self):
        sheetname = "Sample Matrix HPLC Parameters"
        if sheetname not in self.workbook.sheetnames:
            return
        bsc = getToolByName(self.context, SETUP_CATALOG)
        by_matrix = OrderedDict()
        for row in self.get_rows(3, worksheet=self.workbook[sheetname]):
            matrix_title = _maybe_unicode(row.get("samplematrix_title"))
            name = _maybe_unicode(row.get("name"))
            value = row.get("value")
            if not matrix_title or not name or value in (None, ""):
                continue
            matrix = self.get_object(bsc, "SampleMatrix", matrix_title)
            if not matrix:
                logger.warning("HPLC parameters: matrix '%s' not found",
                               matrix_title)
                continue
            service_uid = None
            service_title = _maybe_unicode(row.get("service_title"))
            if service_title:
                service = self.get_object(bsc, "AnalysisService",
                                          service_title)
                if not service:
                    logger.warning("HPLC parameters: service '%s' not found",
                                   service_title)
                    continue
                service_uid = api.get_uid(service)
            by_matrix.setdefault(api.get_uid(matrix), [matrix, []])
            by_matrix[api.get_uid(matrix)][1].append({
                "service": service_uid,
                "name": name,
                "value": api.to_float(value, 0),
                "unit": _maybe_unicode(row.get("unit", "")),
            })
        for matrix, rows in by_matrix.values():
            setattr(matrix, "hplc_parameters", rows)
            matrix.reindexObject()
            logger.info("HPLC parameters set on matrix '%s' (%s rows)",
                        matrix.Title(), len(rows))


class Process(WorksheetImporter):
    """Import Processes"""

    def Import(self):
        """Import Processes"""
        logger.info("Importing Processes")
        container = self.context.Processes
        
        for row in self.get_rows(3):
            title = row.get("title")
            if not title:
                continue
            
            # check if the process already exists
            if get_process_by_title(title):
                logger.error("Skipping %s: already exists" % title)
                continue
            
            # create the process
            obj = api.create(
                container, "Process",
                title=api.safe_unicode(title),
                description=api.safe_unicode(row.get("description", "")),
                result_product=api.safe_unicode(row.get("result_product", "")),
                result_unit=api.safe_unicode(row.get("result_unit", "")),
            )
            logger.info("Process '%s' created", title)
            obj.reindexObject()

class Process_Group(WorksheetImporter):
    """Import Process Groups"""
    process_group_processes = {}

    def Import(self):
        """Import Process Groups"""
        logger.info("Importing Process Groups")
        container = self.context.ProcessGroups
        process_group_processes = self.load_processes_by_process_group()

        for row in self.get_rows(3):
            title = row.get("title")
            if not title:
                continue
            
            # check if the process group already exists
            if get_process_group_by_title(title):
                logger.error("Skipping %s: already exists" % title)
                continue
            
            # Resolve processes
            process_uids = list(process_group_processes.get(title, []))

            # create the process group
            obj = api.create(
                container, "ProcessGroup",
                title=api.safe_unicode(title),
                description=api.safe_unicode(row.get("description", "")),
                processes=process_uids
            )
            # Use the schema field 'processes' (UIDReferenceFieldDx)

            #if process_uids:
            #    obj.setProcesses(process_uids)

            logger.info("Process Group '%s' created", title)
            obj.reindexObject()

    def load_processes_by_process_group(self):
        logger.info("Importing processes by process group worksheet")
        sheetname = 'Process Group Processes'
        worksheet = self.workbook[sheetname]
        if not worksheet:
            return
        bsc = getToolByName(self.context, HOCHLIMS_CATALOG)
        process_group_processes = {}
        processes_container = self.context.Processes
        for row in self.get_rows(3, worksheet=worksheet):
            process_group = row.get('process_group_title')
            if not process_group:
                continue
            
            process_title = api.safe_unicode(row.get('process_title'))
            process = None
            for p in processes_container.values():
                if p.Title() == process_title:
                    process = p
                    break
            
            if not process:
                continue

            process_uid = api.get_uid(process)

            if process_group not in process_group_processes:
                process_group_processes[process_group] = []
            
            process_group_processes[process_group].append(process_uid)
        
        return process_group_processes
