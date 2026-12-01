"""Shared module catalog for all company workspaces.

Modules are application capabilities, not copies of company-specific code.  The
company type only selects the initial profile; later steps can persist per-company
enablement and configuration without changing the module contracts.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class ModuleDefinition:
    key: str
    name_ar: str
    name_en: str
    description_ar: str
    company_types: frozenset[str]
    dependencies: tuple[str, ...] = ()
    status: str = "planned"


ALL_COMPANY_TYPES = frozenset({"industrial", "trading", "contracting"})

MODULES = (
    ModuleDefinition("accounting", "المحاسبة", "Accounting", "دليل الحسابات والقيود ودفتر الأستاذ وميزان المراجعة.", ALL_COMPANY_TYPES, status="foundation"),
    ModuleDefinition("sales", "المبيعات", "Sales", "العملاء وعروض الأسعار والفواتير والتحصيل.", ALL_COMPANY_TYPES, ("accounting",), status="active"),
    ModuleDefinition("purchases", "المشتريات", "Purchases", "الموردون وأوامر الشراء وفواتير المشتريات.", ALL_COMPANY_TYPES, ("accounting",), status="planned"),
    ModuleDefinition("inventory", "المخازن", "Inventory", "الأصناف والمستودعات وحركات المخزون والتكلفة.", frozenset({"industrial", "trading"}), ("accounting",), status="planned"),
    ModuleDefinition("production", "الإنتاج", "Manufacturing", "المواد الخام وأوامر الإنتاج وتكلفة التصنيع.", frozenset({"industrial"}), ("inventory", "accounting"), status="planned"),
    ModuleDefinition("projects", "المشروعات", "Projects", "المشروعات والمستخلصات وتكاليف التنفيذ.", frozenset({"contracting"}), ("accounting",), status="planned"),
    ModuleDefinition("human_resources", "الموارد البشرية", "Human Resources", "الموظفون والحضور والرواتب.", ALL_COMPANY_TYPES, ("accounting",), status="planned"),
)

_BY_KEY = {module.key: module for module in MODULES}


def modules_for_company_type(company_type):
    """Return the ordered module profile for a company type."""
    return [module for module in MODULES if company_type in module.company_types]


def module_payload(module):
    return {
        "key": module.key,
        "name_ar": module.name_ar,
        "name_en": module.name_en,
        "description_ar": module.description_ar,
        "dependencies": list(module.dependencies),
        "status": module.status,
    }


def modules_payload(company_type):
    return [module_payload(module) for module in modules_for_company_type(company_type)]


def get_module(key):
    return _BY_KEY.get(key)


__all__ = ["ModuleDefinition", "MODULES", "get_module", "modules_for_company_type", "modules_payload"]
