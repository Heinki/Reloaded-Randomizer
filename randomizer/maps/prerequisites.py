"""Preserve production requirements across native and private building types."""

import hashlib
from itertools import product

from randomizer.core.collections import comma_items, unique_in_order
from randomizer.maps.ini import all_section_value_maps


NATIVE_SIDEBAR_LOCK_PREREQUISITE = 'RLRNativeSidebarLock'


def active_prerequisite_paths(values):
    """Return the effective base prerequisite and enabled alternative lists."""
    primary = 'prerequisite.list0' if 'prerequisite.list0' in values else 'prerequisite'
    count = int(values.get('prerequisite.lists', '0'))
    fields = [primary] + [f'prerequisite.list{index}' for index in range(1, count + 1)]
    return {field: comma_items(values.get(field, '')) for field in fields}


def prerequisite_index_safety_rules(lines, installed_sections):
    """Keep Reloaded's AI from interpreting TechnoType indices as buildings.

    Reloaded's Phobos reads each explicit prerequisite with the TechnoType
    registry, then checks it against the BuildingType registry. Map-added
    buildings can have indices beyond that registry. Use singleton generic
    groups, whose members Phobos resolves as BuildingType indices. Ares
    still sees the same exact building requirement, including for each term
    of an alternate prerequisite list.

    Ares already ignores non-building negative prerequisites, such as
    vehicle self-references. Remove those as well. Run after building clones
    and their prerequisite paths are finalized.
    """
    effective = {}
    for source in (installed_sections, all_section_value_maps(lines)):
        for name, values in source.items():
            effective.setdefault(str(name).upper(), {}).update({
                str(key).lower(): value for key, value in values.items()
            })
    buildings = {
        str(identifier).upper()
        for identifier in effective.get('BUILDINGTYPES', {}).values()
    }
    installed_buildings = {
        str(identifier).upper()
        for name, values in installed_sections.items()
        if str(name).casefold() == 'buildingtypes'
        for identifier in values.values()
    }
    generic_values = effective.get('GENERICPREREQUISITES', {})
    generics = set(generic_values)
    generics.update(('power', 'factory', 'barracks', 'radar', 'tech', 'proc'))
    techno_ids = {
        str(identifier)
        for registry in ('INFANTRYTYPES', 'VEHICLETYPES', 'AIRCRAFTTYPES', 'BUILDINGTYPES')
        for identifier in effective.get(registry, {}).values()
    }
    map_buildings = buildings - installed_buildings
    techno_names = {name.upper() for name in techno_ids}
    rules, repaired = {}, {}
    for identifier in sorted(techno_ids):
        values = effective.get(identifier.upper(), {})
        for field, value in values.items():
            negative = field == 'prerequisite.negative'
            alternate = field.removeprefix('prerequisite.list')
            if field != 'prerequisite' and not negative and not (
                field.startswith('prerequisite.list') and alternate.isdecimal()
            ):
                continue
            prerequisites = comma_items(value)
            safe, changes = [], []
            for item in prerequisites:
                building_id = item.upper()
                if building_id in map_buildings:
                    digest = hashlib.sha256(building_id.encode('utf-8')).hexdigest()[:16]
                    group = 'RLRREQ' + digest
                    existing = generic_values.get(group.lower())
                    if group.upper() in techno_names or (
                        existing is not None and str(existing).upper() != building_id
                    ):
                        raise ValueError(f'Prerequisite safety group collision: {group}')
                    rules.setdefault('GenericPrerequisites', {})[group] = item
                    safe.append(group)
                    changes.append(f'{item} via {group}')
                elif not negative or building_id in buildings or (
                    item.lower() in generics or item.lower() in {'none', '<none>'}
                ):
                    safe.append(item)
                else:
                    changes.append(f'{item} (removed)')
            if changes:
                rules.setdefault(identifier, {})[field] = ','.join(safe)
                repaired.setdefault(identifier, []).extend(
                    f'{field} {change}' for change in changes
                )
    return rules, repaired


def prerequisite_override_rules(lines, installed_sections):
    """Retain shortcut paths without bypassing house and unlock restrictions.

    Ares evaluates PrerequisiteOverride before Required/ForbiddenHouses and
    TechLevel. Equivalent alternate lists still enforce those restrictions.
    """
    effective = {}
    for source in (installed_sections, all_section_value_maps(lines)):
        for name, values in source.items():
            effective.setdefault(str(name).upper(), {}).update({
                str(key).lower(): value for key, value in values.items()
            })
    identifiers = {
        str(identifier)
        for registry in ('INFANTRYTYPES', 'VEHICLETYPES', 'AIRCRAFTTYPES', 'BUILDINGTYPES')
        for identifier in effective.get(registry, {}).values()
    }
    rules = {}
    for identifier in sorted(identifiers):
        values = effective.get(identifier.upper(), {})
        shortcuts = [
            item for item in comma_items(values.get('prerequisiteoverride', ''))
            if item.lower() not in {'none', '<none>'}
        ]
        if not shortcuts:
            continue
        count = int(values.get('prerequisite.lists', '0'))
        changes = {'PrerequisiteOverride': 'none'}
        for shortcut in shortcuts:
            count += 1
            changes[f'Prerequisite.List{count}'] = shortcut
        changes['Prerequisite.Lists'] = str(count)
        rules[identifier] = changes
    return rules


def expand_prerequisite_paths(values, replacements):
    """Add full AND paths, retaining every factory/support requirement."""
    paths = active_prerequisite_paths(values).values()
    # An empty active path already permits production. Do not replace it with
    # a restrictive List0 or activate an authored but disabled extra list.
    if any(not path for path in paths):
        return {}
    seen = {tuple(item.upper() for item in path) for path in paths}
    rules = {}
    next_index = len(paths)
    for path in paths:
        choices = [(item, *replacements.get(item.upper(), ())) for item in path]
        for alternate in product(*choices):
            identity = tuple(item.upper() for item in alternate)
            if identity in seen:
                continue
            seen.add(identity)
            # Keep authored list indices and their exact type references.
            rules[f'Prerequisite.List{next_index}'] = ','.join(alternate)
            next_index += 1
    if rules:
        rules['Prerequisite.Lists'] = str(next_index - 1)
    return rules


def player_building_prerequisite_rules(lines, installed_sections, clone_handled):
    """Let private buildings satisfy their native production gates.

    Ordinary campaign structures retain native identities and therefore are
    absent from the player clone list. Include every registered TechnoType,
    reading final map overrides after refinery and mission-access preparation.
    """
    sections = all_section_value_maps(lines)
    # Power plants, tech centers and defense/support buildings are also exact
    # prerequisite identities. Restricting this to yards and refineries leaves
    # an upgraded NODAPWR unable to satisfy POWER, blocking the whole tech tree.
    building_sources = {
        str(identifier).upper()
        for source_sections in (installed_sections, sections)
        for name, values in source_sections.items()
        if str(name).casefold() == 'buildingtypes'
        for identifier in values.values()
    }

    replacements = {
        source: unique_in_order(
            str(details[key])
            for key in ('clone_id', 'reference_clone_id')
            if details.get(key) and str(details[key]).upper() != source
        )
        for source in building_sources
        if (details := clone_handled.get(source))
    }
    replacements = {source: clones for source, clones in replacements.items() if clones}
    if not replacements:
        return {}

    effective = {}
    for source_sections in (installed_sections, sections):
        for name, values in source_sections.items():
            effective.setdefault(str(name).upper(), {}).update({
                str(key).lower(): (key, value) for key, value in values.items()
            })

    def expand_members(value):
        originals = comma_items(value)
        return unique_in_order([
            *originals,
            *(clone for item in originals for clone in replacements.get(item.upper(), ())),
        ])

    rules = {}
    for key, value in effective.get('GENERICPREREQUISITES', {}).values():
        expanded = expand_members(value)
        if expanded != comma_items(value):
            rules.setdefault('GenericPrerequisites', {})[key] = ','.join(expanded)
    for field in ('Power', 'Factory', 'Barracks', 'Radar', 'Tech', 'Proc'):
        key = 'Prerequisite' + field
        value = effective.get('GENERAL', {}).get(key.lower(), (key, ''))[1]
        expanded = expand_members(value)
        if expanded != comma_items(value):
            rules.setdefault('General', {})[key] = ','.join(expanded)

    techno_ids = {
        str(identifier)
        for registry in ('INFANTRYTYPES', 'VEHICLETYPES', 'AIRCRAFTTYPES', 'BUILDINGTYPES')
        for _key, identifier in effective.get(registry, {}).values()
    }
    for identifier in sorted(techno_ids):
        values = {
            key: value for key, (_spelling, value) in effective.get(identifier.upper(), {}).items()
        }
        additions = expand_prerequisite_paths(values, replacements)
        override = values.get('prerequisiteoverride', '')
        expanded_override = expand_members(override)
        if expanded_override != comma_items(override):
            additions['PrerequisiteOverride'] = ','.join(expanded_override)
        if additions:
            rules[identifier] = additions
    return rules
