"""Hide unreleased CABAL production in generated Reloaded scenarios."""

from randomizer.config.game_profile import ENABLE_CABAL
from randomizer.content.inventory import (
    TYPE_SECTIONS, deferred_cabal_type_ids, read_rules_sections,
)
from randomizer.core.collections import comma_items
from randomizer.maps._shared import LOCKED_TECH_LEVEL
from randomizer.maps.ini import ini_value_text


_GENERAL_LAB_FIELDS = ('SecretInfantry', 'SecretUnits', 'SecretBuildings')
_BUILDING_LAB_FIELDS = (
    'SecretInfantry', 'SecretUnit', 'SecretBuilding', 'SecretLab.PossibleBoons',
)


def deferred_cabal_production_rules(installed_sections, *scenario_layers):
    """Close native build, crate and lab paths while retaining authored types."""
    if ENABLE_CABAL:
        return {}
    if not installed_sections:
        installed_sections, _ = read_rules_sections()

    effective = {}
    section_names = {}
    for layer in (installed_sections, *scenario_layers):
        for section, values in layer.items():
            section_id = section.upper()
            section_names.setdefault(section_id, section)
            effective.setdefault(section_id, {}).update({
                key.casefold(): ini_value_text(value) for key, value in values.items()
            })

    deferred = deferred_cabal_type_ids(installed_sections) | deferred_cabal_type_ids(effective)
    if not deferred:
        return {}
    types = {
        type_id.upper()
        for registry in TYPE_SECTIONS.values()
        for type_id in effective.get(registry.upper(), {}).values()
    }
    rules = {}
    for type_id in sorted(types & deferred):
        row = effective.get(type_id, {})
        changes = {}
        level = row.get('techlevel', '')
        if level.isdecimal() and int(level) < int(LOCKED_TECH_LEVEL):
            changes['TechLevel'] = LOCKED_TECH_LEVEL
        if row.get('prerequisiteoverride', '').casefold() not in {'', 'none', '<none>'}:
            changes['PrerequisiteOverride'] = 'none'
        if row.get('crategoodie', '').casefold() in {'yes', 'true', '1'}:
            changes['CrateGoodie'] = 'no'
        if changes:
            rules[section_names[type_id]] = changes

    for section, fields in (
        ('GENERAL', _GENERAL_LAB_FIELDS),
        *((type_id.upper(), _BUILDING_LAB_FIELDS)
          for type_id in effective.get('BUILDINGTYPES', {}).values()),
    ):
        row = effective.get(section, {})
        for field in fields:
            pool = comma_items(row.get(field.casefold(), ''))
            allowed = [type_id for type_id in pool if type_id.upper() not in deferred]
            if len(allowed) != len(pool):
                rules.setdefault(section_names[section], {})[field] = ','.join(allowed) or 'none'

    debug_power = 'NOWYOUARECABALSPECIAL'
    if debug_power in effective:
        rules[section_names[debug_power]] = {
            'SW.AlwaysGranted': 'no', 'SW.ShowCameo': 'no',
            'SW.AllowPlayer': 'no', 'SW.AllowAI': 'no', 'SW.AutoFire': 'no',
        }
    return rules
