"""Apply Shop run modifiers to isolated player clone sections."""

from randomizer.config.tuning import stacking_multiplier
from randomizer.maps.houses import (
    map_house_records, player_controlled_houses, resolve_configured_helper_houses,
)
from randomizer.maps.ini import section_value_map_preserve
from randomizer.maps.ownership import unsafe_country_houses
from randomizer.rewards.catalogue import (
    BUFF_TARGETS,
    ENGINEER_UNIT_IDS,
    NAVAL_UNIT_IDS,
)


_COMBAT_CATEGORIES = frozenset({'infantry', 'units', 'aircraft'})


def is_shop_combat_unit(unit_id):
    target = BUFF_TARGETS.get(unit_id, {})
    return (
        target.get('category') in _COMBAT_CATEGORIES
        and unit_id not in ENGINEER_UNIT_IDS
        and any(
            (weapon.get('damage') or 0) > 0
            for weapon in (target.get('weapons') or {}).values()
        )
    )


def _key(values, requested):
    requested = requested.casefold()
    return next(
        (key for key in values if str(key).casefold() == requested),
        None,
    )


def _number(values, requested, fallback):
    key = _key(values, requested)
    try:
        return float(values[key]) if key is not None else float(fallback)
    except (TypeError, ValueError):
        return float(fallback)


def _set_number(values, requested, value, *, integer=False):
    key = _key(values, requested) or requested
    if integer:
        values[key] = str(max(1, int(round(value))))
    else:
        rendered = f'{float(value):.6f}'.rstrip('0').rstrip('.')
        values[key] = rendered or '0'


def apply_shop_clone_restrictions(
    rule_sections, handled_by_unit, installed_sections, settings,
):
    """Block only human production clones; preserve native AI/script types."""
    blocked = set(settings.get('shop_production_restrictions') or ())
    if not blocked:
        return ()
    touched = []
    for source_id, details in handled_by_unit.items():
        source_id = str(source_id).upper()
        source_values = installed_sections.get(source_id, {})
        clone_id = str((details or {}).get('clone_id') or '')
        clone_values = rule_sections.get(clone_id, {})
        values = dict(source_values)
        values.update(clone_values)
        get = lambda key: str(values.get(_key(values, key), '')).strip().lower()
        category = str(BUFF_TARGETS.get(source_id, {}).get('category') or '')
        naval = (
            source_id in NAVAL_UNIT_IDS
            or get('Naval') == 'yes'
            or get('WaterBound') == 'yes'
            or get('SpeedType') == 'hover'
            or get('MovementZone') in {'amphibious', 'amphibiousdestroyer'}
        )
        factory = get('Factory')
        denied = (
            naval and 'naval' in blocked
            or category == 'infantry' and 'infantry' in blocked
            or category == 'aircraft' and 'aircraft' in blocked
            or category == 'units' and (
                'naval' in blocked if naval else 'vehicles' in blocked
            )
            or factory == 'infantrytype' and 'infantry' in blocked
            or factory == 'aircrafttype' and 'aircraft' in blocked
            or factory in {'unittype', 'vesseltype'} and (
                'naval' in blocked if naval else 'vehicles' in blocked
            )
        )
        if not denied:
            continue
        for candidate in dict.fromkeys(
            (details or {}).get('clone_ids') or (clone_id,)
        ):
            candidate = str(candidate)
            if candidate in rule_sections:
                rule_sections[candidate]['TechLevel'] = '-1'
                touched.append(candidate)
    return tuple(touched)


def shop_building_production_rules(
    lines, installed_sections, settings, configured_helper_houses=(),
    excluded_player_houses=(),
):
    factor = float(settings.get('shop_production_time_percent', 1.0))
    if factor == 1.0:
        return {}
    records = map_house_records(lines)
    excluded = {str(house).casefold() for house in excluded_player_houses}
    houses = [
        house for house in player_controlled_houses(lines, records=records)
        if house.casefold() not in excluded
    ]
    helpers, _ = resolve_configured_helper_houses(
        records, configured_helper_houses, houses,
    )
    houses = list(dict.fromkeys([*houses, *helpers]))
    countries = list(dict.fromkeys(
        records[house].get('country') or house.removesuffix(' House')
        for house in houses
    ))
    if any(unsafe_country_houses(
        lines, country, houses, records=records,
    ) for country in countries):
        return {}
    rules = {}
    for country in countries:
        installed_values = next((
            values for name, values in installed_sections.items()
            if name.casefold() == country.casefold()
        ), {})
        values = {
            key.casefold(): value for key, value in installed_values.items()
        }
        values.update({
            key.casefold(): value for key, value
            in section_value_map_preserve(lines, country).items()
        })
        current = _number(values, 'BuildTimeBuildingsMult', 1.0)
        rules[country] = {}
        _set_number(rules[country], 'BuildTimeBuildingsMult', current * factor)
    return rules


def apply_shop_clone_modifiers(
    rule_sections, handled_by_unit, settings,
    building_production_in_country=False,
):
    """Compose run modifiers after normal Shop buff clone calculation."""
    damage_factor = float(settings.get('shop_player_damage_percent', 1.0))
    armor_factor = float(settings.get('shop_player_armor_percent', 1.0))
    production_factor = float(
        settings.get('shop_production_time_percent', 1.0)
    )
    combat_production_factor = float(
        settings.get('shop_combat_production_time_percent', 1.0)
    )
    cost_factor = float(settings.get('shop_player_cost_percent', 1.0))
    armor_seed_stacks = {
        str(key).upper(): max(0, int(value))
        for key, value in dict(settings.get(
            'shop_modifier_armor_seed_stacks', {}
        )).items()
    }
    damage_seed_stacks = {
        str(key).upper(): max(0, int(value))
        for key, value in dict(settings.get(
            'shop_modifier_damage_seed_stacks', {}
        )).items()
    }
    counts = {
        'damage_weapons': 0,
        'armor_clones': 0,
        'production_clones': 0,
        'cost_clones': 0,
    }
    for source_id, details in handled_by_unit.items():
        clone_id = str((details or {}).get('clone_id') or '')
        clone_values = rule_sections.get(clone_id)
        if not clone_id or clone_values is None:
            continue
        target = BUFF_TARGETS.get(str(source_id).upper(), {})
        category = str(target.get('category') or '')

        if armor_factor != 1.0:
            base_strength = target.get('strength', 1)
            current = _number(clone_values, 'Strength', base_strength)
            existing_stacks = armor_seed_stacks.get(str(source_id).upper())
            correction = armor_factor
            if existing_stacks is not None:
                correction *= (
                    stacking_multiplier('armor', existing_stacks + 1)
                    / stacking_multiplier('armor', existing_stacks)
                )
            _set_number(
                clone_values, 'Strength', current * correction, integer=True
            )
            counts['armor_clones'] += 1

        combined_production = production_factor
        if (
            building_production_in_country
            and category in {'defenses', 'special_buildings'}
            and str(clone_values.get(
                _key(clone_values, 'BuildCat'), ''
            )).casefold() != 'combat'
        ):
            combined_production = 1.0
        if (
            combat_production_factor != 1.0
            and is_shop_combat_unit(str(source_id).upper())
        ):
            combined_production *= combat_production_factor
        if combined_production != 1.0:
            current = _number(clone_values, 'BuildTimeMultiplier', 1.0)
            _set_number(
                clone_values,
                'BuildTimeMultiplier',
                current * combined_production,
            )
            counts['production_clones'] += 1

        if cost_factor != 1.0 and category in _COMBAT_CATEGORIES:
            current = _number(clone_values, 'Cost', target.get('cost', 1))
            _set_number(clone_values, 'Cost', current * cost_factor, integer=True)
            counts['cost_clones'] += 1

        if damage_factor != 1.0:
            existing_stacks = damage_seed_stacks.get(str(source_id).upper())
            correction = damage_factor
            if existing_stacks is not None:
                correction *= (
                    stacking_multiplier('damage', existing_stacks)
                    / stacking_multiplier('damage', existing_stacks + 1)
                )
            for weapon_clone_id in dict(
                (details or {}).get('weapon_clone_ids') or {}
            ).values():
                weapon_values = rule_sections.get(str(weapon_clone_id), {})
                damage_key = _key(weapon_values, 'Damage')
                if damage_key is None:
                    continue
                try:
                    current = float(weapon_values[damage_key])
                except (TypeError, ValueError):
                    continue
                # Negative damage heals/repairs. Preserve its sign while
                # scaling the magnitude, including clone-seed correction.
                # Zero-damage utility weapons must stay at zero.
                if current == 0:
                    continue
                sign = -1 if current < 0 else 1
                weapon_values[damage_key] = str(
                    sign * max(1, int(round(abs(current) * correction)))
                )
                counts['damage_weapons'] += 1
    return counts
