"""Runtime reward catalogue built only from reviewed C&C Reloaded facts.

This profile enables approved unit/defense access rewards, safe build-only
clones, conservative clone-local buffs, and reviewed player-facing Reloaded
powers. Internal upgrade, converter, debug, AI-only, and CABAL powers are not
part of the runtime catalogue.
"""

import re

from randomizer.config.static import load_static_config
from randomizer.config.game_profile import CONTENT_FACTIONS, SHARED_TECH_GROUP
from randomizer.config.tuning import (
    BUFF_EFFECTS, PSI_WAVE_WEAPON_IDS, REWARD_PLANNING,
    REVIEWED_WEAPON_BUFF_ALLOWLISTS, stacking_multiplier,
)
from randomizer.content.ammo import UNLIMITED_AMMO_THRESHOLD, has_upgradeable_ammo
from randomizer.content.healing import self_healing_metadata
from randomizer.content.inventory import (
    FACTION_HOUSE_VARIANTS, read_rules_sections, deferred_cabal_type_ids,
)
from randomizer.content.transforms import (
    linked_transform_families,
    techno_type_categories,
)
from randomizer.content.variants import (
    CONSOLIDATED_UNIT_FACTIONS, REDUNDANT_UNIT_VARIANTS,
)
from randomizer.rewards.enemy_scaling import build_enemy_reward_pool
from randomizer.rewards.power_buff_definitions import build_power_buff_rewards
from randomizer.rewards.on_kill import (
    ON_KILL_VARIANTS, eligible_on_kill_warhead, on_kill_buff_definitions,
)


_CONTENT = load_static_config('rewards/reloaded_content_catalogue.json')['content']
_BALANCE = load_static_config('rewards/reloaded_balance_catalogue.json')
_FACTIONS = load_static_config('factions.json')
_RULES, _RULES_SOURCE = read_rules_sections()
_RULE_NAMES = {str(name).upper(): name for name in _RULES}
DEFERRED_TECH_IDS = deferred_cabal_type_ids(_RULES)

ENGINEER_UNIT_IDS = frozenset(
    str(value).upper() for value in _FACTIONS['engineer_by_family'].values()
)

# Vertical bombs fall where they are released. Longer range can make a
# Kirov drop on the approach instead of closing over its target.
MANDATORY_EXCLUDED_BUFF_TYPE_IDS = {
    'range': frozenset({'ZEP'}),
    # DefuseKit has a cooldown for disarming bombs.
    'reload': ENGINEER_UNIT_IDS,
}

# These buildings only expose powers already granted directly by Randomizer,
# or support another redundant provider in this set. Keep them out of access
# and buff catalogues so one effect cannot appear as two rewards.
REDUNDANT_POWER_PROVIDERS = {
    'GACSPH': ('Allied Chrono Sphere', 'Allies', 'Chrono Sphere Power'),
    'GAWEAT': ('Allied Weather Controller', 'Allies', 'Weather Storm Power'),
    'GAPULS': ('GDI EMP Cannon', 'GDI', 'EM Pulse Power'),
    'NAIRON': ('Soviet Iron Curtain Device', 'Soviets', 'Iron Curtain Power'),
    'NAMISL': ('Soviet Nuclear Missile Silo', 'Soviets', 'Nuclear Missile Power'),
    'NAPULS': ('Nod EMP Cannon', 'Nod', 'EM Pulse Power'),
    'TSGAPLUG2': ('Seeker Control', 'GDI', 'Hunter Seeker Power'),
    'TSGAPLUG4': ('Drop Pod Node', 'GDI', 'Drop Pods Power'),
    'TSNAMISL': ('Nod Missile Silo', 'Nod', 'Multi-Missile Power'),
    'TSNAWAST': ('Tiberium Waste Facility', 'Nod', 'Chemical Bomb Power'),
    'YAGNTC': ('Yuri Genetic Mutator Device', 'Yuri', 'Genetic Converter Power'),
    'YAPPET': ('Yuri Puppet Master', 'Yuri', 'Psychic Dominator Power'),
}
REDUNDANT_POWER_PROVIDER_IDS = frozenset(REDUNDANT_POWER_PROVIDERS)

DEFAULT_UNLOCK_BUILD_HOUSES = _FACTIONS['default_unlock_build_houses']
DEFAULT_REWARDS_PER_CHECK = int(REWARD_PLANNING['default_rewards_per_check'])
MAX_REWARDS_PER_CHECK = int(REWARD_PLANNING['maximum_rewards_per_check'])


def _approved_factions(record):
    return tuple(
        faction
        for faction, review in record['reviews'].items()
        if faction in CONTENT_FACTIONS and review['status'] == 'approved'
    )


def _source_records():
    for category, records in _CONTENT['units'].items():
        for record in records:
            yield category, record
    for record in _CONTENT['defenses']:
        yield 'defenses', record


_RUNTIME_RECORDS = tuple(
    (category, record)
    for category, record in _source_records()
    if _approved_factions(record)
    and not str(record['id']).upper().endswith('_AI')
    and str(record['id']).upper() not in DEFERRED_TECH_IDS
    and str(record['id']).upper() not in REDUNDANT_POWER_PROVIDER_IDS
)


def _records():
    yield from _RUNTIME_RECORDS


def _raw_label(record):
    if record.get('reward_label'):
        return str(record['reward_label'])
    if str(record['id']).upper() == 'LUNR':
        return 'Cosmonaut'
    label = str(record.get('name') or record.get('ui_name') or record['id'])
    # Adding a lab variant must not rename an existing access reward stored
    # in Shop profiles, runs, or Archipelago catalogues.
    if record.get('secret_lab') and any(
        not other.get('secret_lab')
        and not other.get('reward_label')
        and str(other.get('name') or other.get('ui_name') or other['id']) == label
        for _category, other in _RUNTIME_RECORDS
    ):
        return f'Secret Lab {label}'
    return label


_LABEL_COUNTS = {}
for _label_category, _label_record in _RUNTIME_RECORDS:
    _label_key = _raw_label(_label_record)
    _LABEL_COUNTS[_label_key] = _LABEL_COUNTS.get(_label_key, 0) + 1


def _label(record):
    label = _raw_label(record)
    factions = _approved_factions(record)
    if _LABEL_COUNTS.get(label, 0) > 1 and len(factions) == 1:
        return f'{factions[0]} {label}'
    return label


def _plural(label):
    return label if label.endswith('s') else label + 's'


def _display_label(record):
    """Identify lab variants without renaming persisted rewards or AP items."""
    if str(record['id']).upper() == 'NODSTLH_MP':
        return 'Stealth Generator'
    if record.get('secret_lab'):
        label = str(record.get('name') or record['id'])
        return f'Secret Lab {label}'
    return _label(record)


def _number(values, key, default=None):
    try:
        value = next(
            value for name, value in values.items()
            if str(name).lower() == key.lower()
        )
        number = float(str(value).strip())
        return int(number) if number.is_integer() else number
    except (StopIteration, TypeError, ValueError):
        return default


def _installed_section(name):
    return _RULES.get(_RULE_NAMES.get(str(name).strip().upper()), {})


def native_psionic_immunity(values, category):
    """Read the authored flag or use the engine's default for this type."""
    for key, value in values.items():
        if key.casefold() == 'immunetopsionics':
            return str(value).strip().casefold() in {'yes', 'true', '1'}
    return category in {'defenses', 'special_buildings'}


PROTECTION_BUFF_TYPES = frozenset({
    'psychic_firewall', 'cybernetic_shielding', 'radiation_shielding', 'tiberium_infusion',
})


def native_emp_immunity(values, category):
    """Match Ares' TechnoType defaults when ImmuneToEMP is absent."""
    flags = {key.casefold(): str(value).strip().casefold() for key, value in values.items()}
    enabled = {'yes', 'true', '1'}
    explicit = flags.get('immunetoemp')
    if explicit in enabled | {'no', 'false', '0'}:
        return explicit in enabled
    if category == 'infantry':
        return flags.get('cyborg') not in enabled
    if category in {'units', 'aircraft'}:
        return flags.get('organic') in enabled
    if flags.get('invisibleingame') in enabled:
        return True
    drains_power = flags.get('powered') in enabled and _number(flags, 'Power', 0) < 0
    special_function = any(
        flags.get(key) in enabled
        for key in ('radar', 'gapgenerator', 'sensors', 'laserfencepost')
    ) or any(
        flags.get(key, '') not in {'', 'none', '<none>', '-1'}
        for key in ('superweapon', 'superweapon2', 'undeploysinto', 'powersunit')
    )
    return not (drains_power or special_function)


def _has_on_kill_weapon(unit_id):
    if unit_id in ENGINEER_UNIT_IDS:
        return False
    return any(
        eligible_on_kill_warhead(_installed_section(weapon), _installed_section)
        for key, weapon in _installed_section(unit_id).items()
        if key.casefold() in {'primary', 'secondary', 'eliteprimary', 'elitesecondary'}
        or re.fullmatch(r'(?:elite)?weapon\d+', key.casefold())
    )


INTERCEPTOR_BUFF_TYPES = frozenset({'point_defense', 'extended_interception'})


def interceptor_buff_metadata(native_values, resolve_section, weapons=None):
    """Resolve the native interceptor slot and verify its projectile bands."""
    yes = {'yes', 'true', '1'}
    native_values = {key.casefold(): value for key, value in native_values.items()}
    enabled = str(native_values.get('interceptor', 'no')).strip().casefold() in yes
    native_index = _number(native_values, 'Interceptor.Weapon', None)

    def inspect(index, *, stock=False):
        slot = 'primary' if index == 0 else 'secondary' if index == 1 else ''
        weapon_id = str(native_values.get(slot, '') if slot else '').strip().upper()
        weapon_values = {
            key.casefold(): value
            for key, value in resolve_section(weapon_id).items()
        }
        projectile_values = {
            key.casefold(): value for key, value in
            resolve_section(weapon_values.get('projectile', '')).items()
        }
        supports_aa = str(projectile_values.get('aa', 'no')).strip().casefold() in yes
        supports_ag = str(projectile_values.get('ag', 'no')).strip().casefold() in yes
        stats = weapons.get(weapon_id, {}) if weapons is not None else {
            'range': _number(weapon_values, 'Range', 0),
            'damage': _number(weapon_values, 'Damage', 0),
        }
        weapon_range = float(stats.get('range') or 0)
        eligible = bool(weapon_id and weapon_range > 0 and (supports_aa or supports_ag))
        if eligible and not stock:
            warhead = {
                key.casefold(): value for key, value in
                resolve_section(weapon_values.get('warhead', '')).items()
            }
            eligible = bool(warhead and float(stats.get('damage') or 0) > 0)
            eligible = eligible and not any(
                str(values.get(flag.casefold(), 'no')).strip().casefold() in yes
                for values, flags in (
                    (weapon_values, ('Spawner', 'AreaFire', 'Suicide', 'ElectricAssault')),
                    (warhead, ('MindControl', 'Temporal', 'Airstrike', 'IsLocomotor')),
                )
                for flag in flags
            )
        return {
            'index': index,
            'weapon_range': weapon_range,
            'supported': eligible,
        }

    if enabled:
        # An authored interceptor owns its slot. Never silently change that
        # native targeting behavior when applying the range reward.
        index = int(native_index) if native_index is not None else 0
        selected = inspect(index, stock=True)
    else:
        primary, secondary = inspect(0), inspect(1)
        selected = max(
            (primary, secondary),
            key=lambda slot: (
                slot['supported'], slot['weapon_range'],
                slot['index'] == native_index,
            ),
        )
    guard_range = _number(native_values, 'Interceptor.GuardRange', 7)
    return {
        'interceptor': enabled,
        'interceptor_weapon': selected['index'],
        'interceptor_weapon_range': selected['weapon_range'],
        'interceptor_projectile_supported': selected['supported'],
        'interceptor_guard_range': guard_range,
        'interceptor_guard_ranges': [
            guard_range,
            _number(native_values, 'Interceptor.VeteranGuardRange', guard_range),
            _number(native_values, 'Interceptor.EliteGuardRange', guard_range),
        ],
    }


def interceptor_buff_ranges(target, buff_type):
    """Return rank ranges when this form can use the interception upgrade."""
    weapon_range = target.get('interceptor_weapon_range', 0)
    if not target.get('interceptor_projectile_supported') or weapon_range < 7:
        return ()
    native_ranges = target['interceptor_guard_ranges']
    if buff_type == 'point_defense':
        if target['interceptor']:
            return ()
        return tuple(max(7, native_range) for native_range in native_ranges)
    rank_ranges = tuple(
        max(native_range, min(weapon_range, 15, max(10, native_range + 3)))
        for native_range in native_ranges
    )
    if weapon_range <= 7 or not any(
        min(upgraded, weapon_range) > min(native, weapon_range)
        for native, upgraded in zip(native_ranges, rank_ranges)
    ):
        return ()
    return rank_ranges


def chrono_movement_stats(values, general_values=None):
    """Resolve self-teleport phase-in timing for units that only teleport."""
    unit = {key.casefold(): value for key, value in values.items()}
    if str(unit.get('locomotor', '')).casefold() not in {
        '{4a582747-9839-11d1-b709-00a024ddafd1}', 'teleport',
    } or str(unit.get('harvester', '')).casefold() in {'yes', 'true', '1'}:
        return {}
    timing = {
        key.casefold(): value
        for layer in (_RULES.get('General', {}), general_values or {}, values)
        for key, value in layer.items()
    }
    stats = {
        'ChronoMinimumDelay': max(0, int(_number(timing, 'ChronoMinimumDelay', 0))),
    }
    if str(timing.get('chronotrigger', 'yes')).casefold() in {'yes', 'true', '1'}:
        stats['ChronoDistanceFactor'] = max(
            1, int(_number(timing, 'ChronoDistanceFactor', 32))
        )
    return stats


def upgraded_chrono_movement(stats, count):
    multiplier = stacking_multiplier('speed', count)
    delay = stats['ChronoMinimumDelay']
    adjusted = {'ChronoMinimumDelay': min(delay, max(1, round(delay / multiplier)))}
    if 'ChronoDistanceFactor' in stats:
        adjusted['ChronoDistanceFactor'] = min(
            2_147_483_647, round(stats['ChronoDistanceFactor'] * multiplier)
        )
    return adjusted


_BALANCE_BY_ID = {
    str(target['id']).upper(): target
    for target in _BALANCE['buff_targets']
}


def _survivor_roll_rosters():
    """Build faction-local, reviewed land-unit pools for four death draws."""
    rosters = {
        faction: {'tier_1': [], 'tier_2': [], 'tier_3': [], 'hero': []}
        for faction in CONTENT_FACTIONS
    }
    for category, record in _RUNTIME_RECORDS:
        if (
            category not in {'infantry', 'vehicles'}
            or record.get('naval')
            or record.get('trainable') is False
        ):
            continue
        unit_id = str(record['id']).upper()
        native_name = _RULE_NAMES.get(unit_id)
        native = _RULES.get(native_name, {}) if native_name else {}
        balance = _BALANCE_BY_ID.get(unit_id, {})
        if not native or not any(
            weapon.get('source_present') and float(weapon.get('damage') or 0) > 0
            for weapon in balance.get('weapons', ())
        ):
            continue
        tech_level = _number(native, 'TechLevel', 1)
        if tech_level < 0:
            continue
        if tech_level <= 2:
            tier = 'tier_1'
        elif tech_level <= 6:
            tier = 'tier_2'
        else:
            tier = 'tier_3'
        build_limit = _number(native, 'BuildLimit', record.get('build_limit'))
        pool = 'hero' if build_limit is not None and build_limit > 0 else tier
        for faction in _approved_factions(record):
            rosters[faction][pool].append(unit_id)
    return {
        faction: {tier: tuple(sorted(ids))[:4] for tier, ids in pools.items()}
        for faction, pools in rosters.items()
        if all(pools[tier] for tier in ('tier_1', 'tier_2', 'tier_3', 'hero'))
    }


SURVIVOR_ROLL_ROSTERS = _survivor_roll_rosters()
_CATEGORY_MAP = {
    'infantry': 'infantry',
    'vehicles': 'units',
    'aircraft': 'aircraft',
    'defenses': 'defenses',
}

FACTION_UNIT_ROSTERS = {
    faction: {'infantry': {}, 'units': {}, 'aircraft': {}}
    for faction in FACTION_HOUSE_VARIANTS
    if faction in CONTENT_FACTIONS
}
FACTION_DEFENSE_ROSTERS = {
    faction: {} for faction in FACTION_UNIT_ROSTERS
}
BUFF_TARGETS = {}
NAVAL_UNIT_IDS = set()
NONTRAINABLE_UNIT_IDS = set()

for _category, _record in _records():
    _factions_for_record = _approved_factions(_record)
    if not _factions_for_record:
        continue
    _unit_id = str(_record['id']).upper()
    _runtime_category = _CATEGORY_MAP[_category]
    _unit_label = _label(_record)
    if _runtime_category == 'defenses':
        for _faction in _factions_for_record:
            FACTION_DEFENSE_ROSTERS[_faction][_unit_id] = _unit_label
    else:
        for _faction in _factions_for_record:
            FACTION_UNIT_ROSTERS[_faction][_runtime_category][
                _unit_id
            ] = _unit_label
    if _record.get('naval'):
        NAVAL_UNIT_IDS.add(_unit_id)
    if _record.get('trainable') is False:
        NONTRAINABLE_UNIT_IDS.add(_unit_id)

    _balance = _BALANCE_BY_ID.get(_unit_id, {})
    _stats = _balance.get('stats', {})
    _native = _RULES.get(_unit_id, _RULES.get(_RULE_NAMES.get(_unit_id), {}))
    _weapons = {}
    for _weapon in _balance.get('weapons', ()):
        if not _weapon.get('source_present'):
            continue
        _weapon_stats = {
            field: _weapon.get(field)
            for field in ('damage', 'rof', 'range', 'burst')
            if _weapon.get(field) is not None
        }
        if _weapon_stats:
            _weapon_id = str(_weapon['id']).upper()
            if _weapon_id in PSI_WAVE_WEAPON_IDS:
                _weapon_values = _RULES.get(_RULE_NAMES.get(_weapon_id), {})
                _warhead_id = str(_weapon_values.get('Warhead', '')).upper()
                _warhead = _RULES.get(_RULE_NAMES.get(_warhead_id), {})
                _radius = _number(_warhead, 'CellSpread')
                if _radius is not None:
                    _weapon_stats['psi_wave_radius'] = _radius
            _weapons[_weapon_id] = _weapon_stats
    _interceptor_metadata = interceptor_buff_metadata(
        _native, _installed_section, _weapons,
    )
    _target = {
        'category': _runtime_category,
        'naval': bool(_record.get('naval')),
        'label': _unit_label,
        'display_label': _display_label(_record),
        'plural': _plural(_unit_label),
        'factions': list(_factions_for_record),
        'special_reward': False,
        'strength': _stats.get('strength') or _number(_native, 'Strength', 1),
        'cost': _stats.get('cost') or _number(_native, 'Cost', 1),
        'sight': _stats.get('sight') or _number(_native, 'Sight', 1),
        'sensor_sight': _number(_native, 'SensorsSight', 0),
        'guard_range': _number(
            _native, 'GuardRange', _stats.get('sight') or 1
        ),
        **_interceptor_metadata,
        'trainable': bool(_stats.get('trainable', True)),
        'weapons': _weapons,
        'allowed_buff_types': [],
    }
    if 'display_faction' in _record:
        _target['display_faction'] = _record['display_faction']
    _target.update(self_healing_metadata(
        _native, _runtime_category, _number(_RULES.get('General', {}), 'RepairRate')
    ))
    _target['chrono_movement'] = chrono_movement_stats(_native)
    for _key in ('speed', 'ammo', 'passengers'):
        _value = _stats.get(_key)
        if _value is not None:
            _target[_key] = _value
    _build_limit = _record.get('build_limit')
    if _build_limit is not None:
        _target['build_limit'] = _build_limit
    _review = _balance.get('review') or {}
    _approved_types = (
        set(_review.get('approved_buff_types') or ())
        if _review.get('status') == 'approved'
        else set()
    )
    if not has_upgradeable_ammo(_target.get('ammo')):
        _approved_types.discard('ammo')
    _approved_types = {
        buff_type for buff_type in _approved_types
        if _unit_id not in MANDATORY_EXCLUDED_BUFF_TYPE_IDS.get(buff_type, ())
    }
    _weapon_ids = {str(weapon).upper() for weapon in _weapons}
    for _buff_id in (
        'cryogenic_ammunition', 'cryogenic_ammunition_ii', 'target_painter',
    ):
        if any(
            weapon_id in REVIEWED_WEAPON_BUFF_ALLOWLISTS[_buff_id]
            and float(stats.get('damage') or 0) > 0
            for weapon_id, stats in _weapons.items()
        ):
            _approved_types.add(_buff_id)
    _approved_types.update(
        buff_type for buff_type in INTERCEPTOR_BUFF_TYPES
        if interceptor_buff_ranges(_target, buff_type)
    )
    if any(float(stats.get('burst') or 0) > 1 for stats in _weapons.values()):
        _approved_types.add('enhanced_burst')
    _survivor_build_limit = _number(
        _native, 'BuildLimit', _record.get('build_limit')
    )
    _survivor_factions = _target['factions']
    _has_existing_destroy_anim = any(
        str(key).casefold() == 'destroyanim' and str(value).strip()
        for key, value in _native.items()
    )
    _has_deploy_form = any(
        str(key).casefold() in {'convert.deploy', 'deploysinto', 'undeploysinto'}
        and str(value).strip()
        for key, value in _native.items()
    )
    if (
        _runtime_category == 'units'
        and not _record.get('naval')
        and _target['trainable']
        and not (_survivor_build_limit and _survivor_build_limit > 0)
        and len(_survivor_factions) == 1
        and _survivor_factions[0] in SURVIVOR_ROLL_ROSTERS
        and not _has_existing_destroy_anim
        and not _has_deploy_form
    ):
        _target['survivor_roll_faction'] = _survivor_factions[0]
        _approved_types.update({
            'emergency_ejection', 'double_crew', 'emergency_reserves',
        })
    _target['allowed_buff_types'] = sorted(_approved_types)
    BUFF_TARGETS[_unit_id] = _target


# Mode/deploy targets are implementation identities, not separate rewards.
# Give them their own stats and registry category while sharing the root's
# earned upgrades. This also lets the clone builder close links both ways.
LINKED_BUFF_VARIANTS = linked_transform_families(_RULES, BUFF_TARGETS)
_TRANSFORM_CATEGORIES = techno_type_categories(_RULES)
for _root_id, _family in LINKED_BUFF_VARIANTS.items():
    for _variant_id in sorted(_family - {_root_id}):
        if _variant_id in BUFF_TARGETS:
            continue
        _native = _RULES[_RULE_NAMES[_variant_id]]
        _target = dict(BUFF_TARGETS[_root_id])
        _target.update({
            'category': _TRANSFORM_CATEGORIES[_variant_id],
            'linked_buff_source': _root_id,
            'runtime_transform': True,
            'trainable': str(_native.get('Trainable', 'yes')).lower() == 'yes',
        })
        for _stat, _field in (
            ('strength', 'Strength'), ('cost', 'Cost'), ('sight', 'Sight'),
            ('guard_range', 'GuardRange'), ('speed', 'Speed'), ('ammo', 'Ammo'),
            ('sensor_sight', 'SensorsSight'),
            ('passengers', 'Passengers'),
        ):
            _value = _number(_native, _field)
            if _value is None:
                _target.pop(_stat, None)
            else:
                _target[_stat] = _value
        _target.update(self_healing_metadata(
            _native, _target['category'],
            _number(_RULES.get('General', {}), 'RepairRate'),
        ))
        _target['chrono_movement'] = chrono_movement_stats(_native)
        _target['weapons'] = {}
        for _key, _weapon_id in _native.items():
            if str(_key).lower() not in {
                'primary', 'secondary', 'eliteprimary', 'elitesecondary',
            }:
                continue
            _weapon_values = _RULES.get(_RULE_NAMES.get(str(_weapon_id).upper()), {})
            if _weapon_values:
                _target['weapons'][str(_weapon_id).upper()] = {
                    _stat: _number(_weapon_values, _field, 0)
                    for _stat, _field in (
                        ('damage', 'Damage'), ('rof', 'ROF'), ('range', 'Range'),
                        ('burst', 'Burst'),
                    )
                }
        _target.update(interceptor_buff_metadata(_native, _installed_section))
        BUFF_TARGETS[_variant_id] = _target


AMPHIBIOUS_TRANSPORT_UNIT_IDS = frozenset(
    str(values[0]).upper()
    for values in _FACTIONS['amphibious_transports'].values()
)
_INFRASTRUCTURE_IDS = {
    str(value).upper()
    for family in _FACTIONS['production_buildings'].values()
    for values in family.values()
    for value in values
}
_INFRASTRUCTURE_IDS.update(
    str(value).upper() for value in _FACTIONS['conyard_by_mcv']
)
_INFRASTRUCTURE_IDS.update(
    str(value).upper() for value in _FACTIONS['conyard_by_mcv'].values()
)
for _family_values in _FACTIONS['miners'].values():
    _INFRASTRUCTURE_IDS.update(str(value).upper() for value in _family_values)

ALWAYS_AVAILABLE_UNIT_IDS = set(
    ENGINEER_UNIT_IDS | AMPHIBIOUS_TRANSPORT_UNIT_IDS
)
ALWAYS_AVAILABLE_TECH_IDS = ALWAYS_AVAILABLE_UNIT_IDS | _INFRASTRUCTURE_IDS


def _reward_rules(record, factions):
    houses = ','.join(
        house
        for faction in factions
        for house in FACTION_HOUSE_VARIANTS[faction]
    )
    prerequisites = ','.join(record.get('prerequisite') or ())
    values = {
        'TechLevel': '1',
        'Owner': houses,
        'RequiredHouses': houses,
        'ForbiddenHouses': 'none',
    }
    if prerequisites:
        values['Prerequisite'] = prerequisites
    return {str(record['id']).upper(): values}


UNIT_UNLOCK_REWARDS = []
DEFENSE_UNLOCK_REWARDS = []
for _category, _record in _records():
    _approved = _approved_factions(_record)
    _unit_id = str(_record['id']).upper()
    if not _approved or _unit_id in ALWAYS_AVAILABLE_TECH_IDS:
        continue
    _reward = {
        'name': f'{_label(_record)} Access',
        'display_name': f'{_display_label(_record)} Access',
        'description': (
            f'Allows {_display_label(_record)} production. '
            f'Factions: {", ".join(_approved)}.'
            + (
                ' Secret Lab variant; faction access and production '
                'prerequisites differ from the native faction unit.'
                if _record.get('secret_lab') else ''
            )
        ),
        'kind': 'access',
        'access_category': _CATEGORY_MAP[_category],
        'rules': _reward_rules(_record, _approved),
        'factions': list(_approved),
    }
    if _category == 'defenses':
        DEFENSE_UNLOCK_REWARDS.append(_reward)
    else:
        UNIT_UNLOCK_REWARDS.append(_reward)

EXTRA_UNIT_UNLOCK_REWARDS = []
ROSTER_UNIT_UNLOCK_REWARDS = []
SPECIAL_BUILDING_UNLOCK_REWARDS = []
_POWER_RECORD_BY_ID = {
    str(record['id']).upper(): record
    for record in _BALANCE['powers']
    if record['review']['status'] == 'candidate'
}

# Only genuine player-facing controls are listed. The source review also sees
# campaign internals such as LimboUpgrade_SW*, tower converters, and paired
# implementation helpers; provider visibility alone does not make those safe
# randomizer rewards.
_POWER_DEFINITIONS = (
    ('NukeSpecial', 'Nuclear Missile', 'offensive', ('Soviets',)),
    ('LightningStormSpecial', 'Weather Storm', 'offensive', ('Allies',)),
    ('PsychicDominatorSpecial', 'Psychic Dominator', 'offensive', ('Yuri',)),
    ('TSIonCannonSpecial', 'Ion Cannon', 'offensive', ('GDI',)),
    ('TSMultiSpecial', 'Multi-Missile', 'offensive', ('Nod',)),
    ('IronCurtainSpecial', 'Iron Curtain', 'secondary', ('Soviets',)),
    ('ChronoSphereSpecial', 'Chrono Sphere', 'secondary', ('Allies',)),
    ('ForceShieldSpecial', 'Force Shield', 'secondary', (
        'Allies', 'Soviets', 'Yuri', 'GDI', 'Nod',
    )),
    ('EMPulseSpecial', 'EM Pulse', 'secondary', ('GDI', 'Nod')),
    ('ParaDropSpecial', 'Paratrooper Drop', 'aid', ('Allies',)),
    ('SpyPlaneSpecial', 'Spy Plane', 'aid', ('Soviets',)),
    ('GeneticConverterSpecial', 'Genetic Converter', 'aid', ('Yuri',)),
    ('PsychicRevealSpecial', 'Psychic Reveal', 'aid', ('Yuri',)),
    ('SonarPulseSpecial', 'Sonar Pulse', 'aid', (
        'Allies', 'Soviets', 'Yuri', 'GDI', 'Nod',
    )),
    ('TiberiumShowerSpecial', 'Chemical Bomb', 'offensive', ('Nod',)),
    ('DropPodSpecial', 'Drop Pods', 'aid', ('GDI',)),
    ('HuntSeekSpecial', 'Hunter Seeker', 'aid', ('GDI', 'Nod')),
    ('SpawnCarryallFromAirSW', 'Carryall', 'aid', ('GDI',)),
)


# Information-only native controls. These do not enter reward pools or grants.
NATIVE_POWER_INFORMATION = (
    {
        'id': 'EMPulseSpecial', 'label': 'E.M.Pulse (structure-based)',
        'factions': ('GDI', 'Nod'),
        'condition': 'Native tech tree: build an EMP Cannon; mission restrictions apply.',
        'description': (
            'Fires through a powered GDI or Nod EMP Cannon within 7–30 cells. '
            'Native recharge: 7 minutes. Randomizer power buffs affect only '
            'the separate building-free version.'
        ),
    },
    {
        'id': 'TSSuperIonCannonSpecial', 'label': 'Ion Cannon (structure-based)',
        'factions': ('GDI',),
        'condition': 'Native tech tree: build the Upgrade Center and Ion Cannon Uplink; mission restrictions apply.',
        'description': (
            'Uses Reloaded\'s enhanced missile/payload Ion Cannon, with a wider '
            'blast than the building-free classic strike. Native recharge: '
            '9.5 minutes. Randomizer power buffs affect only the building-free version.'
        ),
    },
)


def _power_reward(power_id, label, category, factions):
    if power_id.upper() in DEFERRED_TECH_IDS:
        raise ValueError(f'CABAL powers are unavailable: {power_id}')
    if power_id.upper() not in _POWER_RECORD_BY_ID:
        raise ValueError(f'Reviewed Reloaded power is missing: {power_id}')
    reward = {
        'name': f'{label} Power',
        'description': (
            f'Grants an isolated {label} power in future launched missions.'
        ),
        'rules': {},
        'factions': list(factions),
        'kind': 'superweapon',
        'power_category': category,
        'superweapon': power_id,
        'special_reward': False,
    }
    if power_id == 'TiberiumShowerSpecial':
        reward['description'] = (
            'Calls a bomber to drop a chemical bomb, causing a chemical '
            'explosion and scattering damaging Tiberium crystals.'
        )
        reward['cameo_superweapon'] = 'TSSuperChemicalSpecial'
        reward['superweapon_rules'] = {
            'SidebarPCX': 'chemicon.pcx',
            'SidebarImage': '',
        }
    if power_id == 'ParaDropSpecial':
        # Reloaded's normal Allied paradrop payload lives in hardcoded
        # [General] defaults. Materialize it on the private power clone so the
        # MO delivery resolver can replace E1 with its current buffed clone.
        reward['superweapon_rules'] = {
            'ParaDrop.Types': 'E1',
            'ParaDrop.Num': '7',
        }
        reward['superweapon_delivery_player_clone_ids'] = ['E1']
    if power_id == 'DropPodSpecial':
        reward['superweapon_delivery_player_clone_ids'] = ['TSE1', 'TSE2']
    if power_id == 'TSMultiSpecial':
        # Action 34 grants the power without its native physical silo.
        reward['superweapon_rules'] = {
            'AuxBuilding': 'none',
            'Nuke.SiloLaunch': 'no',
        }
    if power_id == 'TiberiumShowerSpecial':
        reward['superweapon_techno_clones'] = {
            'TIBBOMB': {
                'source': 'TIBBOMB',
                'clone': 'RLRPTIBBOMB',
                'list': 'InfantryTypes',
                'reference_keys': ('ParaDrop.Types',),
                # Native TIBBOMB emits 185-205 bouncing, damaging crystal
                # animations per payload. Keep the chemical explosion and
                # crystal mix, but bound this cost on the private player copy,
                # including when Reinforced Payload delivers multiple bombs.
                'values': {'MinDebris': '8', 'MaxDebris': '12'},
            },
        }
    if power_id == 'HuntSeekSpecial':
        # HunterSeeker requires an owned launch building. Use actual deployed
        # yards instead of placing a hidden GAPLUG with its footprint and art.
        launch_yards = ','.join(_FACTIONS['conyard_by_mcv'].values())
        reward['description'] = 'Launches a Hunter Seeker from an owned Construction Yard.'
        reward['superweapon_rules'] = {
            'HunterSeeker.Buildings': launch_yards,
            'SW.AuxBuildings': launch_yards,
        }
        reward['superweapon_techno_clones'] = {
            'GHUNTER': {
                'source': 'GHUNTER',
                'clone': 'RLRPGHUNTER',
                'list': 'VehicleTypes',
                'reference_keys': ('HunterSeeker.Type',),
                'values': {},
            },
        }
    if power_id == 'EMPulseSpecial':
        # Reloaded's native EM Pulse only fires through a built GAPULS/NAPULS
        # cannon, within 7-30 cells, and is blocked by several inhibitors.
        # Detonate the private EMP warhead directly at the selected cell.
        # The EMPulse engine path requires a physical cannon even when its
        # building body is hidden, and its turret can still appear on the map.
        # GenericWarhead preserves the EMP effects without a placed provider.
        reward['superweapon_ignore_foreign_tech_gate'] = True
        reward['superweapon_rules'] = {
            'Type': 'GenericWarhead',
            'SW.Damage': '1',
            'IsPowered': 'false',
            'SW.FireIntoShroud': 'yes',
            'SW.AutoFire': 'no',
            'SW.ManualFire': 'yes',
            'SW.ShowCameo': 'yes',
            'SW.UseAITargeting': 'no',
            'SW.AITargeting': 'None',
            'SW.RequiredHouses': '',
            'SW.ForbiddenHouses': '',
            'SW.AuxBuildings': '',
            'SW.NegBuildings': '',
            'SW.Designators': '',
            'SW.Inhibitors': '',
            'SW.AnyInhibitor': 'no',
            'SW.RangeMaximum': '-1',
            'SW.RangeMinimum': '-1',
            'EMPulse.Cannons': '',
        }
        reward['superweapon_auxiliary_clones'] = {
            'EMPuls': {
                'clone': 'RLRPEMPULS',
                'list': 'Warheads',
                'reference_keys': ('SW.Warhead',),
                'values': {},
            },
        }
    if power_id == 'SpawnCarryallFromAirSW':
        reward['superweapon_rules'] = {
            'SW.AuxBuildings': '',
            'SW.Inhibitors': '',
            'SW.AnyInhibitor': 'no',
        }
    # Native debug names are not reliable display identities (the Psychic
    # Dominator section is named "Lightning Storm"). Keep the private clone
    # aligned with its reviewed reward label without changing native CSF keys.
    reward.setdefault('superweapon_rules', {})['Name'] = label
    requirement = 'requires Construction Yard' if power_id == 'HuntSeekSpecial' else 'building-free'
    reward['superweapon_rules']['UIName'] = f'NOSTR:{label} ({requirement})'
    return reward


_PLAYER_POWER_REWARDS = [
    _power_reward(*definition) for definition in _POWER_DEFINITIONS
]
SUPERWEAPON_UNLOCK_REWARDS = [
    reward for reward in _PLAYER_POWER_REWARDS
    if reward['power_category'] == 'offensive'
]
SECONDARY_SUPERWEAPON_UNLOCK_REWARDS = [
    reward for reward in _PLAYER_POWER_REWARDS
    if reward['power_category'] == 'secondary'
]
AID_POWER_UNLOCK_REWARDS = [
    reward for reward in _PLAYER_POWER_REWARDS
    if reward['power_category'] == 'aid'
]
POWER_BUFF_REWARDS = build_power_buff_rewards(_PLAYER_POWER_REWARDS)
GLOBAL_BUFF_REWARDS = [{
    'name': 'Starting Credits +1,000',
    'description': (
        'Adds 1,000 credits at the start of every future launched mission, '
        'up to a 20,000-credit bonus.'
    ),
    'rules': {},
    'factions': [],
    'kind': 'buff',
    'buff_type': 'starting_credits',
    'global_buff': True,
    'credits_per_stack': 1000,
    'maximum_credits': 20000,
}, {
    'name': 'Power Plant Output I',
    'description': (
        'All owned power plants and power-producing upgrades generate '
        f'+{int(BUFF_EFFECTS["power_output"]["amount_per_stack"])} power each '
        'per stack, across every faction.'
    ),
    'rules': {},
    'factions': [],
    'kind': 'buff',
    'unit': 'POWERPLANTS',
    'target_label': 'Power Plants (all factions)',
    'buff_type': 'power_output',
    'global_buff': True,
    'shop_available': True,
}]
ENEMY_REWARD_POOL = build_enemy_reward_pool(_PLAYER_POWER_REWARDS)
BUFF_TYPES = (
    {
        'id': 'enhanced_burst',
        'name': 'Enhanced Burst',
        'setting_label': 'Weapon burst size',
        'description': (
            '{plural} fire one additional shot per burst for each applicable '
            'weapon, using isolated weapon clones.'
        ),
        'requires_weapons': True,
        'requires_weapon_stat': 'burst',
        'requires_weapon_min': 1,
        'requires_clone': True,
    },
    {
        'id': 'cryogenic_ammunition',
        'name': 'Cryogenic Ammunition',
        'setting_label': 'Cryogenic Ammunition',
        'description': (
            '{plural} apply a 20% movement slow for 21 frames on '
            'each hit with their reviewed M1 Carbine or M60 weapon. The '
            'effect does not stack, and those rifles use a 45-frame fire '
            'interval to leave a gap between slow applications.'
        ),
        'requires_weapons': True,
        'requires_clone': True,
    },
    {
        'id': 'cryogenic_ammunition_ii',
        'name': 'Cryogenic Ammunition II',
        'setting_label': 'Cryogenic Ammunition II',
        'description': (
            '{plural} apply a 40% movement slow for 21 frames on each hit '
            'with their reviewed M1 Carbine or M60 weapon. This upgrade is '
            'one stack, does not stack on itself, and uses a 45-frame fire '
            'interval to leave a gap between slow applications.'
        ),
        'requires_weapons': True,
        'requires_clone': True,
    },
    {
        'id': 'target_painter',
        'name': 'Target Painter',
        'setting_label': 'Target Painter',
        'description': (
            '{plural} paint targets hit by their reviewed M1 Carbine or M60 '
            'weapon, making them take double damage for 20 frames.'
        ),
        'requires_weapons': True,
        'requires_clone': True,
    },
    {
        'id': 'emergency_ejection',
        'name': 'Emergency Ejection',
        'setting_label': 'Emergency Ejection',
        'description': (
            'When destroyed, {plural} release four friendly units from the '
            'same faction. Each is independently selected from the faction\'s '
            'Tier 1, Tier 2, Tier 3, or Hero pool; at most one Hero can appear.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'double_crew',
        'name': 'Double Crew',
        'setting_label': 'Double Crew',
        'description': (
            'When destroyed, {plural} release four friendly units from the '
            'same faction. Each is independently selected from the faction\'s '
            'Tier 1, Tier 2, Tier 3, or Hero pool; at most one Hero can appear.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'emergency_reserves',
        'name': 'Emergency Reserves',
        'setting_label': 'Emergency Reserves',
        'description': (
            'When destroyed, {plural} release four friendly units from the '
            'same faction. Each is independently selected from the faction\'s '
            'Tier 1, Tier 2, Tier 3, or Hero pool; at most one Hero can appear.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'point_defense',
        'name': 'Point Defense',
        'setting_label': 'Projectile interception',
        'description': (
            '{plural} intercept eligible incoming projectiles with a native '
            'weapon whose projectile supports its configured flight band. '
            'Interceptor uses the unit\'s primary weapon (or secondary when '
            'it has no primary) within a 7-cell guard radius, limited by '
            'weapon range.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'extended_interception',
        'name': 'Extended Interception',
        'setting_label': 'Interception radius',
        'description': (
            '{plural} intercept eligible projectiles within up to a 10-cell '
            'guard radius using the installed Phobos Interceptor mechanic. '
            'The selected weapon range can reduce the effective radius.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'tiberium_infusion',
        'name': 'Tiberium Infusion',
        'setting_label': 'Tiberium field regeneration',
        'description': (
            '{plural} slowly heal while standing in a Tiberium field, '
            'using the installed native TiberiumHeal mechanic.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'radiation_shielding',
        'name': 'Radiation Shielding',
        'setting_label': 'Radiation immunity',
        'description': '{plural} become immune to radiation damage.',
        'requires_clone': True,
    },
    {
        'id': 'cybernetic_shielding',
        'name': 'Cybernetic Shielding',
        'setting_label': 'EMP immunity',
        'description': '{plural} become immune to EMP disabling effects.',
        'requires_clone': True,
    },
    {
        'id': 'psychic_firewall',
        'name': 'Psychic Firewall',
        'setting_label': 'Psionic immunity',
        'description': '{plural} become immune to psionic control.',
        'requires_clone': True,
    },
    {
        'id': 'power_output',
        'name': 'Power Output',
        'setting_label': 'Power plant output (all factions)',
        'description': '{plural} generate additional power.',
    },
    {
        'id': 'production',
        'name': 'Drill',
        'setting_label': 'Production / construction time',
        'description': '{plural} have 15% shorter build/train times in future launched missions.',
    },
    {
        'id': 'cost',
        'name': 'Logistics',
        'setting_label': 'Cost reduction',
        'description': (
            '{plural} cost 20% less than the previous stack in future launched '
            'missions. Reductions multiply; full upgrades reduce production to 1 credit.'
        ),
    },
    {
        'id': 'speed',
        'name': 'Mobility',
        'setting_label': 'Movement speed',
        'description': '{plural} move faster in future launched missions.',
    },
    {
        'id': 'armor',
        'name': 'Armor Plating',
        'setting_label': 'Armor',
        'description': '{plural} take less incoming damage in future launched missions.',
    },
    {
        'id': 'health',
        'name': 'Reinforced Frames',
        'setting_label': 'Health',
        'description': '{plural} gain more health in future launched missions.',
        'requires_stat': 'strength',
    },
    {
        'id': 'sight',
        'name': 'Recon Package',
        'setting_label': 'Vision',
        'description': '{plural} gain more vision in future launched missions.',
        'requires_stat': 'sight',
    },
    {
        'id': 'damage',
        'name': 'Firepower',
        'setting_label': 'Damage',
        'description': '{plural} deal more weapon damage in future launched missions.',
        'requires_weapons': True,
        'requires_weapon_stat': 'damage',
        'requires_clone': True,
    },
    {
        'id': 'reload',
        'name': 'Weapon Tuning',
        'setting_label': 'Unit fire rate',
        'description': '{plural} fire their weapons faster in future launched missions.',
        'requires_weapons': True,
        'requires_weapon_stat': 'rof',
        'requires_weapon_min': 1,
        'requires_clone': True,
    },
    {
        'id': 'range',
        'name': 'Optics',
        'setting_label': 'Attack range',
        'description': '{plural} gain more weapon range in future launched missions.',
        'requires_weapons': True,
        'requires_weapon_stat': 'range',
        'requires_clone': True,
    },
    {
        'id': 'ammo',
        'name': 'Ammo Reserves',
        'setting_label': 'Ammo',
        'description': '{plural} gain +1 ammo capacity per stack in future launched missions.',
        'requires_stat': 'ammo',
        'requires_clone': True,
    },
    {
        'id': 'passenger_capacity',
        'name': 'Expanded Transport',
        'setting_label': 'Passenger capacity +1',
        'description': '{plural} gain +1 passenger capacity per stack in future launched missions.',
        'requires_stat': 'passengers',
        'requires_clone': True,
    },
    {
        'id': 'self_healing',
        'name': 'Regeneration',
        'setting_label': 'Self-healing access',
        'description': (
            '{plural} unlock self-healing earlier: Veteran rank, then Rookie '
            'rank. Nontrainable units and buildings gain immediate access.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'self_healing_cap',
        'name': 'Regeneration Capacity',
        'setting_label': 'Self-healing cap',
        'description': (
            '{plural} can self-heal to full health at every rank when healing '
            'is enabled. This upgrade does not unlock self-healing.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'self_healing_rate',
        'name': 'Rapid Regeneration',
        'setting_label': 'Self-healing rate',
        'description': (
            '{plural} self-heal more frequently when healing is enabled. '
            'This upgrade does not unlock self-healing or remove rank requirements.'
        ),
        'requires_clone': True,
    },
    {
        'id': 'cloak',
        'name': 'Stealth Systems',
        'setting_label': 'Cloaking',
        'description': '{plural} gain cloaking in future launched missions.',
        'requires_clone': True,
    },
    {
        'id': 'sensors',
        'name': 'Sensor Suite',
        'setting_label': 'Sensors',
        'description': '{plural} gain sensors in future launched missions.',
        'requires_clone': True,
    },
    {
        'id': 'veteran',
        'name': 'Veteran Training',
        'setting_label': 'Veteran start',
        'description': '{plural} start as veterans for the player house in future launched missions.',
    },
)
BUFF_TYPES += on_kill_buff_definitions()
SPECIAL_BUILDING_DEFINITIONS = ()
SPECIAL_REWARD_UNIT_IDS = frozenset()
UNIT_SIDEBAR_IMAGES = {
    # Pin the TS Jumpjet cameo explicitly because its inline-commented
    # projectile section can corrupt catalogue-derived art inference.
    'TSJUMPJET': {'source_pcx': 'TSJJETICON.PCX'},
}
STANDALONE_WEAPON_TEMPLATES = {}
STANDALONE_UNIT_RULE_TEMPLATES = {}
LINKED_ACCESS_VARIANTS = {}
# Core utility units share upgrades across factions, independently of Chaos role
# sharing. Keep their native identities and stats separate from linked forms.
SHARED_UNIT_BUFF_GROUPS = {
    'AMCV': ('MCVs', tuple(str(unit).upper() for unit in _FACTIONS['conyard_by_mcv'])),
    'HARV': (
        'Harvesters',
        (*tuple(str(values[0]).upper() for values in _FACTIONS['miners'].values()), 'SHARV'),
    ),
    'SAPC': (
        'Transporters',
        tuple(str(values[0]).upper() for values in _FACTIONS['amphibious_transports'].values()),
    ),
    'ENGINEER': (
        'Engineers',
        tuple(str(unit).upper() for unit in _FACTIONS['engineer_by_family'].values()),
    ),
}
_SHARED_UNIT_BUFF_ROOTS = {
    unit_id: root_id
    for root_id, (_label, unit_ids) in SHARED_UNIT_BUFF_GROUPS.items()
    for unit_id in unit_ids
}


def shared_unit_buff_target_id(unit_id):
    unit_id = str(unit_id or '').upper()
    return _SHARED_UNIT_BUFF_ROOTS.get(unit_id, unit_id)


def shared_unit_buff_ids(unit_id, buff_type=None):
    unit_id = str(unit_id or '').upper()
    group = SHARED_UNIT_BUFF_GROUPS.get(shared_unit_buff_target_id(unit_id))
    unit_ids = group[1] if group else (unit_id,) if unit_id else ()
    return frozenset(
        peer for peer in unit_ids
        if not group or buff_type is None
        or buff_type in BUFF_TARGETS.get(peer, {}).get('allowed_buff_types', ())
    )


def unit_buff_target_label(unit_id):
    group = SHARED_UNIT_BUFF_GROUPS.get(shared_unit_buff_target_id(unit_id))
    return group[0] + ' (shared buffs)' if group else unit_display_label(unit_id)

# Only reviewed, trainable mobile units with a positive simultaneous-unit cap
# qualify. Script-only units, mobile factories, and capped structures keep
# their native limits. Player clones use this list for the Unlimited option.
LIMITED_HERO_BUILD_LIMITS = {
    unit_id: target['build_limit']
    for unit_id, target in BUFF_TARGETS.items()
    if target.get('category') in {'infantry', 'units', 'aircraft'}
    and not target.get('linked_buff_source')
    and target.get('trainable')
    and isinstance(target.get('build_limit'), int)
    and target['build_limit'] > 0
}
LIMITED_HERO_UNIT_IDS = frozenset(LIMITED_HERO_BUILD_LIMITS)
EXISTING_OPEN_TOPPED_IDS = frozenset()
TRANSPORT_GUNNER_IDS = frozenset()
TRANSPORT_OPEN_TOPPED_BLOCKED_IDS = frozenset()
SUICIDE_RANGE_EXCLUDED_UNIT_IDS = frozenset()
_UNIT_POLICY_CONFIG = {'ammo_display_labels': {}}


def build_buff_rewards():
    rewards = []
    for unit_id, target in BUFF_TARGETS.items():
        if target.get('linked_buff_source'):
            continue
        allowed_types = set(target.get('allowed_buff_types') or ())
        for buff_type in BUFF_TYPES:
            buff_type_id = buff_type['id']
            if buff_type_id not in allowed_types:
                continue
            if buff_type_id == 'ammo' and not has_upgradeable_ammo(target.get('ammo')):
                continue
            if buff_type_id == 'veteran' and not target.get('trainable', True):
                continue
            if (
                buff_type_id == 'speed'
                and movement_speed_ceiling(target) is not None
                and int(target.get('speed', 0)) >= movement_speed_ceiling(target)
            ):
                continue
            required_stat = buff_type.get('requires_stat')
            if required_stat and required_stat not in target:
                continue
            if buff_type.get('requires_weapons') and not target.get('weapons'):
                continue
            required_weapon_stat = buff_type.get('requires_weapon_stat')
            if required_weapon_stat and not any(
                stats.get(required_weapon_stat, 0)
                > buff_type.get('requires_weapon_min', 0)
                for stats in target.get('weapons', {}).values()
            ):
                continue
            description = buff_type['description'].format(plural=target['plural'])
            if buff_type_id == 'speed' and target.get('chrono_movement'):
                description = f'{target["plural"]} become ready sooner after teleporting.'
            if unit_id == 'NODSTLH_MP' and buff_type_id in {
                'self_healing', 'self_healing_cap', 'self_healing_rate',
            }:
                description = {
                    'self_healing': (
                        'The Stealth Generator repairs its own health. '
                        'This upgrade works in campaign missions and '
                        'does not heal nearby units.'
                    ),
                    'self_healing_cap': (
                        'The Stealth Generator can repair its own health to '
                        '100% when self-healing is enabled.'
                    ),
                    'self_healing_rate': (
                        'The Stealth Generator repairs its own health more '
                        'frequently when self-healing is enabled.'
                    ),
                }[buff_type_id]
            rewards.append({
                'name': (
                    f'{target["label"]} {buff_type["name"]}'
                    if buff_type['name'].endswith(' II')
                    else f'{target["label"]} {buff_type["name"]} I'
                ),
                'description': description,
                'rules': {},
                'factions': list(target['factions']),
                'kind': 'buff',
                'unit': unit_id,
                'buff_type': buff_type_id,
                'global_buff': False,
                'special_reward': False,
            })
    return rewards


RETIRED_REWARD_BY_NAME = {
    name: {
        'name': f'{name} (retired: requires Firestorm Generator)',
        'description': (
            'Disabled because Firestorm Defense only controls an existing '
            'Firestorm Generator network and has no standalone effect.'
        ),
        'rules': {},
        'factions': ['GDI'],
        'kind': 'retired',
        'retired_reward': True,
    }
    for name in (
        'Firestorm Defense Power',
        'Firestorm Defense Power Accelerated Recharge I',
    )
}
for _provider_label, _provider_faction, _replacement_power in (
    REDUNDANT_POWER_PROVIDERS.values()
):
    for _retired_name in (
        f'{_provider_label} Access',
        *(f'{_provider_label} {buff_type["name"]} I'
          for buff_type in BUFF_TYPES),
    ):
        RETIRED_REWARD_BY_NAME[_retired_name] = {
            'name': (
                f'{_retired_name} '
                f'(retired: duplicates {_replacement_power})'
            ),
            'description': (
                'Disabled because this building only provides or supports '
                f'the separately available {_replacement_power} reward.'
            ),
            'rules': {},
            'factions': [_provider_faction],
            'kind': 'retired',
            'retired_reward': True,
        }
REWARD_ALIASES = {'Lunar Infantry Access': 'Cosmonaut Access'}

for _target in BUFF_TARGETS.values():
    if _target.get('linked_buff_source') or _target.get('ammo', 0) < UNLIMITED_AMMO_THRESHOLD:
        continue
    _retired_name = f'{_target["label"]} Ammo Reserves I'
    RETIRED_REWARD_BY_NAME[_retired_name] = {
        'name': f'{_retired_name} (retired: effectively unlimited ammo)',
        'description': 'Disabled because this unit already has effectively unlimited ammo.',
        'rules': {},
        'factions': list(_target['factions']),
        'kind': 'retired',
        'retired_reward': True,
    }


def linked_buff_variant_ids(unit_id):
    unit_id = str(unit_id or '').upper()
    root_id = str(BUFF_TARGETS.get(unit_id, {}).get('linked_buff_source') or unit_id)
    return LINKED_BUFF_VARIANTS.get(
        root_id, frozenset((unit_id,)) if unit_id else frozenset()
    )


def unit_role_equivalents(unit_id):
    unit_id = str(unit_id or '').upper()
    return frozenset((unit_id,)) if unit_id else frozenset()


def unit_display_label(unit_id):
    for reward in GLOBAL_BUFF_REWARDS:
        if reward.get('unit') == str(unit_id or '').upper():
            return reward.get('target_label', str(unit_id))
    target = BUFF_TARGETS.get(str(unit_id or '').upper(), {})
    return target.get('display_label') or target.get('label', str(unit_id or 'Unknown unit'))


def unit_display_faction(unit_id):
    """Return the unit's roster group without changing its reward eligibility."""
    target = BUFF_TARGETS.get(str(unit_id or '').upper(), {})
    if target.get('display_faction'):
        return target['display_faction']
    factions = target.get('factions') or ()
    if len(factions) == 1:
        return factions[0]
    return SHARED_TECH_GROUP if factions else 'Other'


MOVEMENT_SPEED_SAFE_CEILINGS = {
    str(category): int(value)
    for category, value in BUFF_EFFECTS['movement_speed']['safe_ceilings'].items()
}


def movement_speed_ceiling(target):
    category = target.get('category') if isinstance(target, dict) else target
    return MOVEMENT_SPEED_SAFE_CEILINGS.get(str(category or ''))


def capped_movement_speed(target, count):
    base_speed = max(1, int(round(float(target.get('speed', 1)))))
    ceiling = movement_speed_ceiling(target)
    if ceiling is None:
        return base_speed
    factor = float(BUFF_EFFECTS['speed']['factor_per_stack'])
    return min(
        max(base_speed, ceiling),
        max(
            base_speed,
            base_speed + max(0, int(count)),
            int(round(base_speed * factor ** max(0, int(count)))),
        ),
    )


for _unit_id, _target in BUFF_TARGETS.items():
    _category = _target.get('category')
    if _category not in {'infantry', 'units', 'aircraft', 'defenses', 'special_buildings'}:
        continue
    _native = _installed_section(_unit_id)
    _target['on_kill_eligible'] = _has_on_kill_weapon(_unit_id)
    _target['native_psionic_immunity'] = native_psionic_immunity(_native, _category)
    _target['psychic_firewall_eligible'] = not _target['native_psionic_immunity']
    _native_flags = {key.casefold(): str(value).strip().casefold()
                     for key, value in _native.items()}
    _yes = {'yes', 'true', '1'}
    _protected = {
        buff_type for buff_type, built_in in (
            ('psychic_firewall', _target['native_psionic_immunity']),
            ('cybernetic_shielding', native_emp_immunity(_native, _category)),
            ('radiation_shielding', _native_flags.get('immunetoradiation') in _yes),
            ('tiberium_infusion', _native_flags.get('tiberiumheal') in _yes),
        )
        if built_in
    }
    _compatible = PROTECTION_BUFF_TYPES
    if (
        _category not in {'infantry', 'units'}
        or _native_flags.get('naval', str(_target.get('naval')).casefold()) in _yes
        or str(_RULES.get('General', {}).get('TiberiumHealEnabled', '')).strip().casefold()
        not in _yes
    ):
        _compatible = _compatible - {'tiberium_infusion'}
    _target['native_protection_buffs'] = frozenset(_protected)
    _target['eligible_protection_buffs'] = _compatible - _protected

for _unit_id, _target in BUFF_TARGETS.items():
    _forms = [BUFF_TARGETS[form] for form in linked_buff_variant_ids(_unit_id)]
    if _target.get('linked_buff_source'):
        _forms = [_target]
    _allowed = set(_target.get('allowed_buff_types', ())) - PROTECTION_BUFF_TYPES
    if any(form.get('on_kill_eligible') for form in _forms):
        _allowed.update(
            buff_id for buff_id, variant in ON_KILL_VARIANTS.items() if variant['enabled']
        )
    for _form in _forms:
        _allowed.update(_form.get('eligible_protection_buffs', ()))
    _target['allowed_buff_types'] = sorted(_allowed)

UNIT_BUFF_REWARDS = build_buff_rewards()

REWARD_POOL = (
    UNIT_UNLOCK_REWARDS
    + DEFENSE_UNLOCK_REWARDS
    + SUPERWEAPON_UNLOCK_REWARDS
    + SECONDARY_SUPERWEAPON_UNLOCK_REWARDS
    + AID_POWER_UNLOCK_REWARDS
    + GLOBAL_BUFF_REWARDS
    + UNIT_BUFF_REWARDS
    + POWER_BUFF_REWARDS
    + ENEMY_REWARD_POOL
)
REWARD_BY_NAME = {reward['name']: reward for reward in REWARD_POOL}
# Existing saves and Archipelago rooms may still grant this published item.
REWARD_BY_NAME['Kirov Airship Optics I'] = {
    'name': 'Kirov Airship Optics I',
    'description': 'Retired so the Kirov closes over its target before bombing.',
    'rules': {},
    'factions': ['Soviets'],
    'kind': 'retired',
    'retired_reward': True,
}
for _engineer_id in sorted(ENGINEER_UNIT_IDS):
    _target = BUFF_TARGETS[_engineer_id]
    _retired_name = f'{_target["label"]} Weapon Tuning I'
    REWARD_BY_NAME[_retired_name] = {
        'name': _retired_name,
        'description': 'Retired because Engineers have no attack.',
        'rules': {},
        'factions': list(_target['factions']),
        'kind': 'retired',
        'retired_reward': True,
    }

# Old profiles and received items can contain names without their old rules.
# Retire deferred identities by their source/review labels so saved unlocks
# cannot restore CABAL access after it has left the current catalogue.
_DEFERRED_LABELS = {
    str(_RULES[_RULE_NAMES[type_id]].get('Name') or type_id)
    for type_id in DEFERRED_TECH_IDS if type_id in _RULE_NAMES
}
_DEFERRED_LABELS.update(
    _raw_label(record) for _category, record in _source_records()
    if str(record['id']).upper() in DEFERRED_TECH_IDS
)
for _deferred_label in _DEFERRED_LABELS:
    for _deferred_name in (
        f'{_deferred_label} Access',
        *(f'{_deferred_label} {buff_type["name"]} I' for buff_type in BUFF_TYPES),
    ):
        if _deferred_name not in REWARD_BY_NAME:
            RETIRED_REWARD_BY_NAME[_deferred_name] = {
                'name': f'{_deferred_name} (retired: CABAL unavailable)',
                'description': 'Disabled until the CABAL faction is officially available.',
                'rules': {}, 'factions': [], 'kind': 'retired',
                'retired_reward': True,
            }
REWARD_BY_BUFF_KEY = {
    (reward['unit'], reward['buff_type']): reward
    for reward in UNIT_BUFF_REWARDS
}

# Preserve published reward names in REWARD_POOL for AP item IDs. Canonicalize
# old per-faction rewards to one stack account per shared effect instead.
for _reward in UNIT_BUFF_REWARDS:
    _root_id = shared_unit_buff_target_id(_reward['unit'])
    if _root_id not in SHARED_UNIT_BUFF_GROUPS:
        continue
    _shared_reward = REWARD_BY_BUFF_KEY.get((_root_id, _reward['buff_type']))
    if _shared_reward is None:
        continue
    _shared_reward['shared_buff_label'] = SHARED_UNIT_BUFF_GROUPS[_root_id][0]
    _shared_reward['shared_buff_units'] = sorted(shared_unit_buff_ids(
        _root_id, _reward['buff_type'],
    ))
    _shared_reward['factions'] = sorted({
        faction for peer in _shared_reward['shared_buff_units']
        for faction in BUFF_TARGETS[peer]['factions']
    })
    _shared_reward['description'] = (
        f'{_shared_reward["shared_buff_label"]} share this upgrade across factions. '
        'Each compatible variant uses its own base stats.'
    )
    if _reward['name'] != _shared_reward['name']:
        REWARD_ALIASES[_reward['name']] = _shared_reward['name']


def _consolidate_unit_variants():
    """Keep one player identity and migrate published access/buff names."""
    access_by_unit = {
        unit_id: reward for reward in UNIT_UNLOCK_REWARDS
        for unit_id in reward['rules']
    }
    records = {record['id'].upper(): record for _category, record in _records()}
    legacy = []
    display_labels = {'DESO': 'Desolator', 'CHITZ': 'Chitzkoi', 'MDISK': 'Repair Disk'}
    for variant, root in REDUNDANT_UNIT_VARIANTS.items():
        native_access = access_by_unit[root]
        variant_access = access_by_unit[variant]
        target = BUFF_TARGETS[root]
        target.setdefault('display_faction', unit_display_faction(root))
        factions = set(CONSOLIDATED_UNIT_FACTIONS.get(
            root, set(target['factions']) | set(BUFF_TARGETS[variant]['factions'])
        ))
        target['factions'] = [faction for faction in CONTENT_FACTIONS if faction in factions]
        target['display_label'] = display_labels.get(root, target['label'])
        native_access.update({
            'display_name': f'{target["display_label"]} Access',
            'description': f'Allows {target["display_label"]} production. '
                           f'Factions: {", ".join(target["factions"])}.',
            'factions': list(target['factions']),
            'rules': _reward_rules(records[root], target['factions']),
        })
        legacy.append(variant_access)
        REWARD_ALIASES[variant_access['name']] = native_access['name']
        for reward in UNIT_BUFF_REWARDS:
            if reward['unit'] == root:
                reward['factions'] = list(target['factions'])
            elif reward['unit'] == variant:
                replacement = REWARD_BY_BUFF_KEY[(root, reward['buff_type'])]
                REWARD_ALIASES[reward['name']] = replacement['name']
                REWARD_BY_BUFF_KEY[(variant, reward['buff_type'])] = replacement
                legacy.append(reward)
        for roster in FACTION_UNIT_ROSTERS.values():
            for units in roster.values():
                units.pop(variant, None)
        for faction in target['factions']:
            FACTION_UNIT_ROSTERS[faction][target['category']][root] = target['display_label']
        BUFF_TARGETS.pop(variant)
        NAVAL_UNIT_IDS.discard(variant)
        NONTRAINABLE_UNIT_IDS.discard(variant)
        LIMITED_HERO_BUILD_LIMITS.pop(variant, None)
    legacy_names = {reward['name'] for reward in legacy}
    UNIT_UNLOCK_REWARDS[:] = [r for r in UNIT_UNLOCK_REWARDS if r['name'] not in legacy_names]
    UNIT_BUFF_REWARDS[:] = [r for r in UNIT_BUFF_REWARDS if r['name'] not in legacy_names]
    REWARD_POOL[:] = [r for r in REWARD_POOL if r['name'] not in legacy_names]
    return tuple(legacy)


# Compatibility-only item names stay available to old AP rooms, never to new
# reward draws, Shop stock, upgrade selectors or player clone construction.
LEGACY_UNIT_VARIANT_REWARDS = _consolidate_unit_variants()
LEGACY_UNIT_VARIANT_REWARD_NAMES = frozenset(r['name'] for r in LEGACY_UNIT_VARIANT_REWARDS)
LIMITED_HERO_UNIT_IDS = frozenset(LIMITED_HERO_BUILD_LIMITS)
