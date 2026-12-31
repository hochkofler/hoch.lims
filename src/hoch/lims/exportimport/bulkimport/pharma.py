# -*- coding: utf-8 -*-

from bika.lims import api
from hoch.lims.exportimport.bulkimport.types import BulkImportType


class MarketingAuthorizations(BulkImportType):
    portal_type = "MarketingAuthorization"
    code_field = "registration_number"
    title_field = "trade_name"
    unique_fields = ("registration_number", )

    def get_container(self):
        return api.get_portal().MarketingAuthorizations


class PharmaceuticalProducts(BulkImportType):
    portal_type = "PharmaceuticalProduct"
    code_field = "code"
    title_field = "name"
    unique_fields = ("code", )

    def get_container(self):
        return api.get_portal().PharmaceuticalProducts
